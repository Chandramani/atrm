"""OAuth sign-in for remote MCP servers, with tokens kept in the system keychain."""

import asyncio
import hashlib
import json
import sys
import time
import webbrowser
from contextlib import suppress
from urllib.parse import parse_qs, urlsplit

from mcp.client.auth import OAuthClientProvider
from mcp.shared.auth import (
    AuthorizationCodeResult,
    OAuthClientInformationFull,
    OAuthClientMetadata,
    OAuthToken,
)

from .paths import state_dir

SERVICE = "son-of-anton"  # Stable keychain namespace; preserve existing sign-ins.
DEFAULT_PORT = 8976
DONE_PAGE = ("<html><body style='font-family:sans-serif;margin:3em'><h2>{}</h2>"
             "<p>You can close this tab and return to the terminal.</p></body></html>")


class LoginRequired(Exception):
    """The server needs a sign-in that only a person at a browser can complete."""


class Keychain:
    """Secrets in the operating system's keychain (macOS Keychain, Windows Credential Manager,
    or the Secret Service on Linux), through the keyring library."""

    def __init__(self):
        import keyring
        from keyring.errors import KeyringError

        self.keyring, self.error = keyring, KeyringError

    def get(self, key):
        try:
            return self.keyring.get_password(SERVICE, key)
        except self.error as exc:
            raise LoginRequired(f"the system keychain is not available ({exc}). Set "
                                'token_store = "file" in atrm.toml to use a private file.') from None

    def set(self, key, value):
        try:
            self.keyring.set_password(SERVICE, key, value)
        except self.error as exc:
            raise LoginRequired(f"the system keychain is not available ({exc}). Set "
                                'token_store = "file" in atrm.toml to use a private file.') from None

    def delete(self, key):
        with suppress(self.error):
            self.keyring.delete_password(SERVICE, key)


class PrivateFile:
    """Secrets in one owner-only file, for machines with no keychain."""

    def __init__(self, base):
        self.path = state_dir(base) / "tokens.json"

    def _read(self):
        return json.loads(self.path.read_text()) if self.path.exists() else {}

    def _write(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data))
        temporary.chmod(0o600)
        temporary.replace(self.path)

    def get(self, key):
        return self._read().get(key)

    def set(self, key, value):
        self._write({**self._read(), key: value})

    def delete(self, key):
        data = self._read()
        if data.pop(key, None) is not None:
            self._write(data)


def secret_store(kind, base):
    if kind == "file":
        return PrivateFile(base)
    if kind != "keychain":
        raise ValueError('token_store must be "keychain" or "file"')
    return Keychain()


class TokenStore:
    """What the OAuth client keeps between runs for one server: its tokens and its registration.

    Entries are keyed by server name and address, so pointing a name at a different address
    never reuses another server's tokens.
    """

    def __init__(self, secrets, name, url, clock=time.time):
        digest = hashlib.sha256(url.encode()).hexdigest()[:12]
        self.secrets, self.key, self.clock = secrets, f"{name}:{digest}", clock

    async def get_tokens(self):
        raw = self.secrets.get(self.key + ":tokens")
        if not raw:
            return None
        saved = json.loads(raw)
        token = OAuthToken.model_validate(saved["token"])
        if token.expires_in is not None:
            # expires_in counts from when the token was issued. Hand back what is left of it,
            # so an expired token is refreshed instead of being sent and rejected.
            token.expires_in = max(int(saved["saved_at"] + token.expires_in - self.clock()), 0)
        return token

    async def set_tokens(self, tokens):
        self.secrets.set(self.key + ":tokens", json.dumps(
            {"saved_at": self.clock(), "token": tokens.model_dump(mode="json", exclude_none=True)}))

    async def get_client_info(self):
        raw = self.secrets.get(self.key + ":client")
        return OAuthClientInformationFull.model_validate_json(raw) if raw else None

    async def set_client_info(self, client_info):
        self.secrets.set(self.key + ":client", client_info.model_dump_json(exclude_none=True))

    def signed_in(self):
        return bool(self.secrets.get(self.key + ":tokens"))

    def forget(self):
        self.secrets.delete(self.key + ":tokens")
        self.secrets.delete(self.key + ":client")


class Provider(OAuthClientProvider):
    async def _initialize(self):
        await super()._initialize()
        if self.context.current_tokens:
            # The SDK only sets the expiry when it receives a token, not when it loads one.
            self.context.update_token_expiry(self.context.current_tokens)


async def wait_for_callback(port, timeout=300):
    """Listen on localhost for the browser's redirect and return the code it carries."""
    result = asyncio.get_running_loop().create_future()

    async def handle(reader, writer):
        try:
            request = (await reader.readline()).decode(errors="replace").split()
            query = parse_qs(urlsplit(request[1]).query) if len(request) > 1 else {}
            first = lambda name: (query.get(name) or [None])[0]  # noqa: E731
            if first("code") or first("error"):
                page = DONE_PAGE.format("Sign-in failed" if first("error") else "Signed in to ATRM")
                if not result.done():
                    if first("error"):
                        detail = first("error_description") or first("error")
                        result.set_exception(LoginRequired(f"the sign-in was refused: {detail}"))
                    else:
                        result.set_result(AuthorizationCodeResult(
                            code=first("code"), state=first("state"), iss=first("iss")))
            else:
                page = DONE_PAGE.format("Nothing to do here")
            body = page.encode()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
                         b"Connection: close\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
            await writer.drain()
        finally:
            writer.close()

    try:
        server = await asyncio.start_server(handle, "127.0.0.1", port)
    except OSError as exc:
        raise LoginRequired(f"port {port} is in use, so the sign-in redirect cannot be received "
                            f"({exc.strerror}). Set oauth_port on the server to another port.") from None
    async with server:
        try:
            return await asyncio.wait_for(result, timeout)
        except TimeoutError:
            raise LoginRequired("no sign-in was completed in the browser in time") from None


def oauth_provider(name, config, base, interactive=False, token_store="keychain",
                   open_browser=None, say=None):
    """The httpx auth object for one server. Refreshing tokens needs nobody; a first sign-in
    needs a browser, which only `atrm login` provides."""
    say = say or (lambda text: print(text, file=sys.stderr))
    port = int(config.get("oauth_port", DEFAULT_PORT))
    store = TokenStore(secret_store(token_store, base), name, config["url"])
    metadata = OAuthClientMetadata(
        client_name="ATRM",
        redirect_uris=[f"http://127.0.0.1:{port}/callback"],
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        token_endpoint_auth_method="none",
        scope=config.get("scope"),
    )
    listener = {}

    async def redirect(url):
        if not interactive:
            raise LoginRequired(f"not signed in. Run `atrm login {name}` once in a terminal.")
        # Start listening before the browser opens, so a fast redirect is never missed.
        listener["task"] = asyncio.create_task(wait_for_callback(port))
        await asyncio.sleep(0)
        say(f"Opening your browser to sign in to {name}. If it does not open, visit:\n  {url}")
        (open_browser or webbrowser.open)(url)

    async def callback():
        return await listener.pop("task")

    return Provider(config["url"], metadata, store, redirect, callback), store
