"""Private stdio MCP transport for Claude Code. All execution stays in the ATRM host."""
import asyncio
import json
import sys

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server


async def exchange(socket, payload):
    reader, writer = await asyncio.open_unix_connection(socket, limit=8_000_000)
    try:
        writer.write(json.dumps(payload).encode() + b'\n')
        await writer.drain()
        value = json.loads(await reader.readline())
        if 'error' in value:
            raise ValueError(value['error'])
        return value
    finally:
        writer.close()
        await writer.wait_closed()


async def main(socket):
    async def list_tools(ctx, params):
        value = await exchange(socket, {'method': 'list'})
        return types.ListToolsResult(tools=[types.Tool(name=t['name'], description=t['description'],
                                                      inputSchema=t['input_schema']) for t in value['tools']])

    async def call_tool(ctx, params):
        value = await exchange(socket, {'method': 'call', 'name': params.name, 'arguments': params.arguments or {}})
        return types.CallToolResult(content=[types.TextContent(type='text', text=c['text'])
                                             for c in value['contentItems']], isError=not value['success'])

    server = Server('atrm', on_list_tools=list_tools, on_call_tool=call_tool)
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == '__main__':
    asyncio.run(main(sys.argv[1]))
