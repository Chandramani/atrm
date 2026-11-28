"""A credential-free MCP source and action for local experimentation."""

from pathlib import Path

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("anton-notes")
ROOT = Path("workspace/notes").resolve()


@mcp.tool()
def list_notes() -> list[str]:
    """List text notes."""
    ROOT.mkdir(parents=True, exist_ok=True)
    return [p.name for p in ROOT.glob("*.txt") if not p.is_symlink()]


@mcp.tool()
def add_note(title: str, content: str) -> str:
    """Create a note. Requires action approval in Anton."""
    if not title or not all(c.isalnum() or c in "-_" for c in title):
        raise ValueError("Use letters, digits, dashes or underscores for the title")
    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT / f"{title}.txt").open("x") as file:
        file.write(content)
    return f"Created {title}.txt"


if __name__ == "__main__":
    mcp.run()
