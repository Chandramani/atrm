import os
import re
from contextlib import AsyncExitStack

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamablehttp_client

from .tools import Tool


def expand(value):
    def replace(match):
        return os.environ[match[1]]

    return re.sub(r"\$\{([A-Z_][A-Z0-9_]*)\}", replace, value)


class MCPConnections:
    def __init__(self, servers, registry):
        self.servers = servers
        self.registry = registry
        self.stack = AsyncExitStack()

    async def __aenter__(self):
        try:
            for name, config in self.servers.items():
                if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
                    raise ValueError(f"Invalid server name: {name}")
                if config.get("transport", "stdio") == "stdio":
                    env = {
                        k: os.environ[k] for k in ("PATH", "HOME", "SYSTEMROOT") if k in os.environ
                    }
                    env.update({k: expand(v) for k, v in config.get("env", {}).items()})
                    transport = stdio_client(
                        StdioServerParameters(
                            command=config["command"], args=config.get("args", []), env=env
                        )
                    )
                elif config["transport"] == "http":
                    transport = streamablehttp_client(
                        config["url"],
                        headers={k: expand(v) for k, v in config.get("headers", {}).items()},
                    )
                else:
                    raise ValueError("MCP transport must be stdio or http")
                streams = await self.stack.enter_async_context(transport)
                session = await self.stack.enter_async_context(
                    ClientSession(streams[0], streams[1])
                )
                await session.initialize()
                cursor = None
                while True:
                    page = await session.list_tools(cursor=cursor)
                    for remote in page.tools:
                        tool_name = f"{name}__{remote.name}"
                        if len(tool_name) > 64 or not re.fullmatch(r"[a-zA-Z0-9_-]+", tool_name):
                            raise ValueError(f"Unsupported tool name: {tool_name}")

                        async def call(_session=session, _name=remote.name, **kwargs):
                            result = await _session.call_tool(_name, kwargs)
                            return result.model_dump(mode="json", exclude_none=True)

                        # Server annotations are hints, never authorization.
                        trusted = remote.name in config.get("auto_approve_tools", [])
                        self.registry.add(
                            Tool(
                                tool_name,
                                remote.description or remote.name,
                                remote.inputSchema,
                                call,
                                not trusted,
                            )
                        )
                    cursor = page.nextCursor
                    if not cursor:
                        break
            return self
        except BaseException:
            await self.stack.aclose()
            raise

    async def __aexit__(self, *args):
        return await self.stack.__aexit__(*args)
