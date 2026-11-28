import sys
from unittest.mock import AsyncMock

import pytest

from son_of_anton.mcp import MCPConnections, expand
from son_of_anton.tools import Registry


@pytest.mark.asyncio
async def test_real_stdio_server_discovery_and_action(tmp_path, monkeypatch):
    from pathlib import Path

    server = Path(__file__).resolve().parents[1] / "examples" / "notes_server.py"
    monkeypatch.chdir(tmp_path)
    approval = AsyncMock(return_value=True)
    registry = Registry(approval)
    config = {
        "notes": {
            "command": sys.executable,
            "args": [str(server)],
            "auto_approve_tools": ["list_notes"],
        }
    }
    async with MCPConnections(config, registry):
        result = await registry.execute("notes__list_notes", {})
        assert not result.get("isError")
        approval.assert_not_awaited()
        result = await registry.execute("notes__add_note", {"title": "hello", "content": "world"})
        assert not result.get("isError")
        assert (tmp_path / "workspace/notes/hello.txt").read_text() == "world"
        approval.assert_awaited_once()


def test_missing_secret_fails_closed(monkeypatch):
    monkeypatch.delenv("ANTON_TEST_MISSING_SECRET", raising=False)
    with pytest.raises(KeyError):
        expand("Bearer ${ANTON_TEST_MISSING_SECRET}")
