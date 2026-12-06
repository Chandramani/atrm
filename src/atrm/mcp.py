import asyncio
import hashlib
import json
import os
import re
import shutil
import sys
from contextlib import AsyncExitStack
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
from mcp.types import PaginatedRequestParams

from .paths import state_dir
from .tools import Tool


def expand(value):
    def replace(match):
        if match[1] not in os.environ:
            raise ValueError(f"environment variable {match[1]} is not set")
        return os.environ[match[1]]

    return re.sub(r"\$\{([A-Z_][A-Z0-9_]*)\}", replace, value)


def tool_name(server, tool):
    """A name the model API accepts: letters, digits, _ and -, at most 64 characters."""
    full = f"{server}__{tool}"
    name = re.sub(r"[^a-zA-Z0-9_-]", "_", full)
    if len(name) > 64:
        name = name[:57] + "_" + hashlib.sha256(full.encode()).hexdigest()[:6]
    return name


def flatten(result):
    """What the model reads from a tool result: its text, not the protocol envelope."""
    content = getattr(result, "content", None)
    if content is None:
        return {"error": "The server asked for something ATRM does not support (for example, input)."}
    texts = [block.text for block in content if getattr(block, "type", "") == "text"]
    text = "\n".join(texts)
    structured = getattr(result, "structured_content", None)
    if not text and structured is not None:
        if isinstance(structured, dict) and list(structured) == ["result"]:
            structured = structured["result"]  # the SDK's wrapper around a plain return value
        text = json.dumps(structured, ensure_ascii=False, default=str)
    other = len(content) - len(texts)
    if other:
        text += f"\n[{other} non-text item(s) omitted]"
    if getattr(result, "is_error", False):
        return {"error": text or "The tool reported an error"}
    return text


class MCPConnections:
    """Connects to each configured MCP server and registers its tools.

    A server that fails to start is reported and skipped; the others still load.
    """

    def __init__(self, servers, registry, base=".", connect_timeout=30, warn=None,
                 interactive=False, token_store="keychain"):
        self.servers = servers
        self.registry = registry
        self.base = Path(base)
        self.connect_timeout = connect_timeout
        self.interactive, self.token_store = interactive, token_store  # for OAuth sign-in
        self.warn = warn or (lambda message: print(message, file=sys.stderr))
        self.connected = {}  # server name -> names of the tools registered from it
        self.failed = {}  # server name -> why it could not be used

    async def _open(self, stack, name, config):
        if config.get("transport", "stdio") == "stdio":
            env = {k: os.environ[k] for k in ("PATH", "HOME", "SYSTEMROOT") if k in os.environ}
            env.update({k: expand(v) for k, v in config.get("env", {}).items()})
            command = config["command"]
            if command in ("python", "python3") and not shutil.which(command):
                command = sys.executable  # a stock Mac has no "python" outside a virtual environment
            logs = state_dir(self.base) / "logs"
            logs.mkdir(parents=True, exist_ok=True, mode=0o700)
            errlog = stack.enter_context((logs / f"mcp-{name}.log").open("a"))
            transport = stdio_client(
                StdioServerParameters(
                    command=command, args=config.get("args", []), env=env, cwd=str(self.base)
                ),
                errlog=errlog,
            )
        elif config["transport"] == "http":
            headers = {k: expand(v) for k, v in config.get("headers", {}).items()}
            auth = None
            if config.get("auth") == "oauth":
                from .auth import oauth_provider

                auth, _ = oauth_provider(name, config, self.base, self.interactive, self.token_store)
            elif config.get("auth"):
                raise ValueError('auth must be "oauth" when set')
            http = await stack.enter_async_context(create_mcp_http_client(headers=headers, auth=auth))
            transport = streamable_http_client(config["url"], http_client=http)
        else:
            raise ValueError("MCP transport must be stdio or http")
        streams = await stack.enter_async_context(transport)
        session = await stack.enter_async_context(ClientSession(streams[0], streams[1]))
        await session.initialize()
        tools, cursor = [], None
        while True:
            page = await session.list_tools(
                params=PaginatedRequestParams(cursor=cursor) if cursor else None
            )
            tools.extend(page.tools)
            cursor = page.next_cursor
            if not cursor:
                return session, tools

    def _register(self, name, config, session, tools):
        allowed = set(config.get("auto_approve_tools", []))
        read_only = set(config.get("read_only_tools", []))  # the user vouches these only read
        outside = not config.get("trusted", False)  # results come from outside unless declared trusted
        # Any MCP tool is assumed able to send what it is given somewhere else, unless the user
        # says the server works only on this machine. A server's own hints are not believed.
        network = not config.get("local_only", False)
        hosts = tuple(h.lower() for h in config["allowed_hosts"]) if "allowed_hosts" in config else None
        registered = []
        for remote in tools:
            local = tool_name(name, remote.name)
            if local in self.registry.tools:
                self.warn(f"MCP {name}: skipped tool {remote.name!r}, its name clashes with another tool")
                continue

            # The remote name is bound here and never taken from the model's arguments.
            def handler(remote_name=remote.name):
                async def call(arguments):
                    return flatten(await session.call_tool(remote_name, arguments))

                return call

            # Server annotations are hints, never authorization.
            self.registry.add(Tool(
                local,
                remote.description or remote.name,
                remote.input_schema,
                handler(),
                remote.name not in read_only,
                outside,
                private=config.get("private", True),  # its results are the user's data unless said otherwise
                network=network,
                allowed_hosts=hosts,
                quarantine=outside,
            ))
            if remote.name in allowed:
                # Allowlisted, not read-only: runs unasked until the session reads outside content.
                self.registry.auto_approve.add(local)
            registered.append(local)
        self.connected[name] = registered

    async def _serve(self, name, config, ready, closing):
        """Hold one server's connection open for the life of the run.

        The connection is opened and closed inside this one task, which the MCP transports
        require, and any failure stays in here instead of cancelling the caller.
        """
        try:
            async with AsyncExitStack() as stack:
                opened = await self._open(stack, name, config)
                ready.set_result(opened)
                await closing.wait()
        except BaseException as exc:  # noqa: BLE001 - includes the transports' own cancellations
            if not ready.done():
                ready.set_exception(ConnectionError(reason_for(exc)))

    async def __aenter__(self):
        self.closing, self.tasks = asyncio.Event(), []
        for name, config in self.servers.items():
            ready = asyncio.get_running_loop().create_future()
            try:
                if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
                    raise ValueError("server names may use letters, digits, _ and - only")
                task = asyncio.create_task(self._serve(name, config, ready, self.closing))
                self.tasks.append(task)
                try:
                    session, tools = await asyncio.wait_for(asyncio.shield(ready), self.connect_timeout)
                except TimeoutError:
                    task.cancel()
                    raise ConnectionError(f"no answer within {self.connect_timeout} seconds") from None
            except Exception as exc:  # noqa: BLE001 - one bad server must not stop the rest
                ready.cancel()
                self.failed[name] = str(exc) or type(exc).__name__
                self.warn(f"MCP {name}: not connected ({self.failed[name]}). Continuing without it.")
                continue
            self._register(name, config, session, tools)
        return self

    async def __aexit__(self, *args):
        self.closing.set()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        return False


def reason_for(exc):
    """The underlying cause of a connection failure, in one line."""
    if isinstance(exc, BaseExceptionGroup):
        causes = [reason_for(inner) for inner in exc.exceptions if not isinstance(inner, GeneratorExit)]
        return next((c for c in causes if c and "Cancelled" not in c), causes[0] if causes else "failed")
    if isinstance(exc, KeyError):
        return f"the configuration is missing {exc}"
    if isinstance(exc, FileNotFoundError):
        return f"program not found: {exc.filename or exc}"
    if type(exc).__name__ in ("LoginRequired", "OAuthFlowError", "OAuthTokenError", "OAuthRegistrationError"):
        return str(exc)
    if isinstance(exc, asyncio.CancelledError):
        return "the connection was cancelled (the server may be unreachable or have exited)"
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
