"""A credential-free MCP source and action for local experimentation.

Notes live in workspace/notes under the folder Son of Anton starts this server in (the folder holding
anton.toml), or in ANTON_NOTES_DIR when that is set.
"""

import os
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

mcp = MCPServer("anton-notes")
ROOT = Path(os.environ.get("ANTON_NOTES_DIR", "workspace/notes")).resolve()


@mcp.tool()
def list_notes() -> list[str]:
    """List text notes."""
    ROOT.mkdir(parents=True, exist_ok=True)
    return sorted(p.name for p in ROOT.glob("*.txt") if not p.is_symlink())


@mcp.tool()
def add_note(title: str, content: str) -> str:
    """Create a note. Requires action approval in Son of Anton."""
    if not title or not all(c.isalnum() or c in "-_" for c in title):
        raise ToolError("Use letters, digits, dashes or underscores for the title")
    ROOT.mkdir(parents=True, exist_ok=True)
    try:
        with (ROOT / f"{title}.txt").open("x") as file:
            file.write(content)
    except FileExistsError:
        raise ToolError(f"A note called {title} already exists. Choose another title.") from None
    return f"Created {title}.txt"


if __name__ == "__main__":
    mcp.run("stdio")
