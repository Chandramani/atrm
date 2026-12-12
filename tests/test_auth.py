import asyncio
import json
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from atrm import auth, cli
from atrm.mcp import MCPConnections
from atrm.tools import Registry


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def oauth_server():
    port = free_port()
    process = subprocess.Popen([sys.executable, str(Path(__file__).with_name("oauth_server.py")), str(port)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    yield f"http://127.0.0.1:{port}/mcp"
    process.terminate()
    process.wait(5)


@pytest.fixture
def browser(monkeypatch):
    """Stands in for the person's browser: visits the sign-in page, which redirects to ATRM."""
    visited = []

    def open_url(url):
        visited.append(url)
        threading.Thread(target=lambda: urllib.request.urlopen(url, timeout=10).read(), daemon=True).start()

    monkeypatch.setattr(auth.webbrowser, "open", open_url)
    return visited


def server_config(url):
    return {"hosted": {"transport": "http", "url": url, "auth": "oauth", "oauth_port": free_port(),
                       "auto_approve_tools": ["whoami"]}}


async def connect(config, base, interactive=False):
    registry = Registry(AsyncMock(return_value=True))
    async with MCPConnections(config, registry, base, connect_timeout=20, warn=lambda m: None,
                              interactive=interactive, token_store="file") as connections:
        result = await registry.execute("hosted__whoami", {}) if "hosted" in connections.connected else None
        return connections, result


async def test_sign_in_then_reuse_refresh_and_sign_out(oauth_server, browser, tmp_path, capsys):
    config = server_config(oauth_server)
    tokens = tmp_path / ".atrm" / "tokens.json"

    # Without a sign-in, an unattended run skips the server and says what to do.
    connections, result = await connect(config, tmp_path)
    assert result is None and "Run `atrm login hosted` once" in connections.failed["hosted"]
    assert browser == []

    # Signing in opens the browser once and stores tokens and the client registration.
    connections, result = await connect(config, tmp_path, interactive=True)
    assert connections.failed == {} and result == {"text": "signed in", "is_error": False, "structured_content": {"result": "signed in"}}
    assert len(browser) == 1 and "code_challenge_method=S256" in browser[0]
    assert "Opening your browser to sign in to hosted" in capsys.readouterr().err
    assert tokens.stat().st_mode & 0o777 == 0o600
    stored = json.loads(tokens.read_text())
    first = json.loads(next(v for k, v in stored.items() if k.endswith(":tokens")))
    assert first["token"]["access_token"].startswith("access-") and len(stored) == 2

    # Later runs reuse the stored token: no browser.
    connections, result = await connect(config, tmp_path)
    assert result == {"text": "signed in", "is_error": False, "structured_content": {"result": "signed in"}} and len(browser) == 1

    # An expired token is renewed with the refresh token, still with no browser.
    key = next(k for k in stored if k.endswith(":tokens"))
    first["saved_at"] -= 7200
    tokens.write_text(json.dumps({**stored, key: json.dumps(first)}))
    connections, result = await connect(config, tmp_path)
    assert result == {"text": "signed in", "is_error": False, "structured_content": {"result": "signed in"}} and len(browser) == 1
    renewed = json.loads(json.loads(tokens.read_text())[key])["token"]["access_token"]
    assert renewed != first["token"]["access_token"]

    # Signing out removes everything, and the next unattended run is refused again.
    store = auth.TokenStore(auth.PrivateFile(tmp_path), "hosted", oauth_server)
    assert store.signed_in()
    store.forget()
    assert json.loads(tokens.read_text()) == {}
    connections, result = await connect(config, tmp_path)
    assert result is None and "atrm login hosted" in connections.failed["hosted"]


async def test_login_and_logout_commands(oauth_server, browser, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    port = free_port()
    (tmp_path / "atrm.toml").write_text(
        f'model = "m"\ntoken_store = "file"\n[mcp_servers.hosted]\ntransport = "http"\nurl = "{oauth_server}"\n'
        f'auth = "oauth"\noauth_port = {port}\n[mcp_servers.plain]\ntransport = "http"\nurl = "{oauth_server}"\n')
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")

    def atrm(*argv):
        with pytest.raises(SystemExit) as done:
            cli.main(list(argv))
        return done.value.code

    assert await asyncio.to_thread(atrm, "doctor") == 1
    out = capsys.readouterr().out
    assert "FAIL mcp hosted not connected: not signed in. Run `atrm login hosted` once" in out
    assert await asyncio.to_thread(atrm, "login", "hosted") == 0
    assert "Signed in to hosted: 1 tools available." in capsys.readouterr().out
    assert await asyncio.to_thread(atrm, "doctor") == 1          # "plain" has no sign-in configured
    assert "ok   mcp hosted 1 tools" in capsys.readouterr().out
    assert await asyncio.to_thread(atrm, "logout", "hosted") == 0
    assert json.loads((tmp_path / ".atrm/tokens.json").read_text()) == {}
    assert await asyncio.to_thread(atrm, "login", "plain") == 1
    assert 'plain does not use OAuth. Add auth = "oauth"' in capsys.readouterr().err
    assert await asyncio.to_thread(atrm, "login", "nope") == 1
    assert "No MCP server called 'nope'" in capsys.readouterr().err


async def test_tokens_report_the_time_they_have_left():
    now = [1000.0]
    secrets = SimpleNamespace(data={})
    secrets.get, secrets.set, secrets.delete = secrets.data.get, secrets.data.__setitem__, secrets.data.pop
    store = auth.TokenStore(secrets, "hosted", "https://a.example/mcp", clock=lambda: now[0])
    assert await store.get_tokens() is None and not store.signed_in()
    await store.set_tokens(auth.OAuthToken(access_token="a", token_type="Bearer", expires_in=3600, refresh_token="r"))
    now[0] += 600
    assert (await store.get_tokens()).expires_in == 3000
    now[0] += 9000
    assert (await store.get_tokens()).expires_in == 0
    other = auth.TokenStore(secrets, "hosted", "https://b.example/mcp")
    assert await other.get_tokens() is None      # same name, different address: nothing shared


def test_keychain_store_uses_the_system_keyring(monkeypatch):
    import keyring
    from keyring.errors import NoKeyringError

    saved = {}
    monkeypatch.setattr(keyring, "get_password", lambda service, key: saved.get((service, key)))
    monkeypatch.setattr(keyring, "set_password", lambda service, key, value: saved.__setitem__((service, key), value))
    monkeypatch.setattr(keyring, "delete_password", lambda service, key: saved.pop((service, key)))
    store = auth.secret_store("keychain", ".")
    store.set("hosted:abc:tokens", "secret")
    assert saved == {("son-of-anton", "hosted:abc:tokens"): "secret"} and store.get("hosted:abc:tokens") == "secret"
    store.delete("hosted:abc:tokens")
    assert saved == {}

    def unavailable(*args):
        raise NoKeyringError("no backend")

    monkeypatch.setattr(keyring, "get_password", unavailable)
    with pytest.raises(auth.LoginRequired, match='token_store = "file"'):
        store.get("x")
    with pytest.raises(ValueError):
        auth.secret_store("cloud", ".")


async def test_callback_listener_reports_refusals_and_busy_ports():
    port = free_port()
    waiting = asyncio.create_task(auth.wait_for_callback(port, timeout=5))
    await asyncio.sleep(0.1)
    with pytest.raises(auth.LoginRequired, match="in use"):
        await auth.wait_for_callback(port, timeout=1)
    fetch = lambda path: urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5).read().decode()  # noqa: E731
    assert "Nothing to do here" in await asyncio.to_thread(fetch, "/favicon.ico")
    assert "Sign-in failed" in await asyncio.to_thread(fetch, "/callback?error=access_denied&error_description=No+thanks")
    with pytest.raises(auth.LoginRequired, match="No thanks"):
        await waiting
    with pytest.raises(auth.LoginRequired, match="in time"):
        await auth.wait_for_callback(free_port(), timeout=0.05)
