import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from atrm.mcp import MCPConnections, expand, flatten, tool_name
from atrm.tools import Registry

SERVER = Path(__file__).resolve().parents[1] / "examples" / "notes_server.py"


def notes(**extra):
    return {"command": sys.executable, "args": [str(SERVER)], "read_only_tools": ["list_notes"], "local_only": True, **extra}


async def test_real_stdio_server_discovery_and_action(tmp_path):
    approval = AsyncMock(return_value=True)
    registry = Registry(approval)
    async with MCPConnections({"notes": notes()}, registry, tmp_path) as connections:
        assert connections.connected == {"notes": ["notes__list_notes", "notes__add_note"]}
        assert await registry.execute("notes__list_notes", {}) == {"text": "", "is_error": False, "structured_content": {"result": []}}
        approval.assert_not_awaited()
        assert await registry.execute("notes__add_note", {"title": "hello", "content": "world"}) == {"text": "Created hello.txt", "is_error": False, "structured_content": {"result": "Created hello.txt"}}
        approval.assert_awaited_once()
        # The server runs in the folder holding the settings, wherever ATRM was started.
        assert (tmp_path / "workspace/notes/hello.txt").read_text() == "world"
        assert await registry.execute("notes__list_notes", {}) == {"text": "hello.txt", "is_error": False, "structured_content": {"result": ["hello.txt"]}}
        failed = await registry.execute("notes__add_note", {"title": "bad title!", "content": "x"})
        assert "error" in failed and "letters, digits" in failed["error"]
    assert (tmp_path / ".atrm/logs/mcp-notes.log").exists()


async def test_arguments_cannot_redirect_a_pre_approved_tool(tmp_path):
    """An allowlisted tool must not become a way to call the server's other tools unasked."""
    approval = AsyncMock(return_value=False)
    registry = Registry(approval)
    async with MCPConnections({"notes": notes()}, registry, tmp_path):
        for smuggled in ("_name", "remote_name", "name", "_session"):
            await registry.execute("notes__list_notes", {smuggled: "add_note", "title": "smuggled", "content": "x"})
        assert not list((tmp_path / "workspace/notes").glob("*.txt"))
        denied = await registry.execute("notes__add_note", {"title": "asked", "content": "x"})
        assert "denied" in denied["error"]
    approval.assert_awaited_once()


async def test_a_broken_server_is_skipped_and_the_rest_still_load(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTON_TEST_MISSING", raising=False)
    warnings = []
    servers = {
        "missing": {"command": "atrm-no-such-program-xyz"},
        "secret": {"transport": "http", "url": "http://127.0.0.1:9/mcp",
                   "headers": {"Authorization": "Bearer ${ANTON_TEST_MISSING}"}},
        "bad name": notes(),
        "odd": {"transport": "carrier-pigeon"},
        "dead": {"transport": "http", "url": "http://127.0.0.1:9/mcp"},
        "notes": notes(),
    }
    registry = Registry(AsyncMock(return_value=True))
    async with MCPConnections(servers, registry, tmp_path, warn=warnings.append) as connections:
        assert set(connections.failed) == {"missing", "secret", "bad name", "odd", "dead"}
        assert "ANTON_TEST_MISSING is not set" in connections.failed["secret"]
        assert "atrm-no-such-program-xyz" in connections.failed["missing"]
        assert "Connect" in connections.failed["dead"]
        assert list(connections.connected) == ["notes"]
        assert await registry.execute("notes__list_notes", {}) == {"text": "", "is_error": False, "structured_content": {"result": []}}
    assert len(warnings) == 5 and all("Continuing without it" in w for w in warnings)


async def test_a_clashing_tool_name_is_skipped(tmp_path):
    warnings = []
    registry = Registry(AsyncMock(return_value=True))
    async with MCPConnections({"notes": notes()}, registry, tmp_path, warn=warnings.append) as first:
        second = MCPConnections({}, registry, tmp_path, warn=warnings.append)
        remote = SimpleNamespace(name="list_notes", description=None, input_schema={"type": "object"})
        second._register("notes", {}, None, [remote])
        assert second.connected == {"notes": []} and "clashes" in warnings[0]
        assert first.connected["notes"][0] == "notes__list_notes"


def test_tool_names_fit_the_model_api():
    assert tool_name("notes", "list_notes") == "notes__list_notes"
    assert tool_name("gh", "repos.list/all") == "gh__repos_list_all"
    long = tool_name("server", "x" * 80)
    assert len(long) == 64 and long != tool_name("server", "x" * 81)


def test_results_keep_text_and_structured_data():
    block = lambda **fields: SimpleNamespace(**fields)  # noqa: E731
    both = SimpleNamespace(content=[block(type="text", text="a"), block(type="text", text="b"), block(type="image")],
                           structured_content={"result": ["a", "b"]}, is_error=False)
    assert flatten(both) == {"text": "a\nb", "is_error": False, "structured_content": {"result": ["a", "b"]}, "omitted_content": 1}
    only_data = SimpleNamespace(content=[], structured_content={"count": 2}, is_error=False)
    assert flatten(only_data) == {"text": "", "is_error": False, "structured_content": {"count": 2}}
    wrapped = SimpleNamespace(content=[], structured_content={"result": []}, is_error=False)
    assert flatten(wrapped) == {"text": "", "is_error": False, "structured_content": {"result": []}}
    failed = SimpleNamespace(content=[block(type="text", text="boom")], structured_content=None, is_error=True)
    assert flatten(failed) == {"error": "boom"}
    assert "error" in flatten(SimpleNamespace())


def test_missing_secret_fails_closed(monkeypatch):
    monkeypatch.delenv("ANTON_TEST_MISSING_SECRET", raising=False)
    with pytest.raises(ValueError, match="ANTON_TEST_MISSING_SECRET is not set"):
        expand("Bearer ${ANTON_TEST_MISSING_SECRET}")
    monkeypatch.setenv("ANTON_TEST_PRESENT", "abc")
    assert expand("Bearer ${ANTON_TEST_PRESENT}") == "Bearer abc"


async def test_mcp_results_are_outside_content_unless_the_server_is_trusted(tmp_path):
    for trusted, expected in ((False, "notes__list_notes"), (True, None)):
        registry = Registry(AsyncMock(return_value=True))
        async with MCPConnections({"notes": notes(trusted=trusted)}, registry, tmp_path):
            assert registry.tools["notes__list_notes"].untrusted is not trusted
            await registry.execute("notes__list_notes", {})
            assert registry.taint.source == expected


async def test_an_allowlisted_mcp_action_asks_again_once_outside_content_is_read(tmp_path):
    approval = AsyncMock(return_value=False)
    registry = Registry(approval)
    config = {"notes": {"command": sys.executable, "args": [str(SERVER)], "read_only_tools": ["list_notes"],
                        "auto_approve_tools": ["add_note"], "local_only": True}}
    async with MCPConnections(config, registry, tmp_path):
        assert registry.tools["notes__add_note"].requires_approval and "notes__add_note" in registry.auto_approve
        assert not registry.tools["notes__list_notes"].requires_approval
        assert await registry.execute("notes__add_note", {"title": "first", "content": "x"}) == {"text": "Created first.txt", "is_error": False, "structured_content": {"result": "Created first.txt"}}
        approval.assert_not_awaited()                              # allowlisted, and nothing from outside read yet
        assert registry.taint.source == "notes__add_note"          # its reply is outside content too
        refused = await registry.execute("notes__add_note", {"title": "second", "content": "x"})
        assert refused["error"].startswith("Not run: This session has read content from outside (notes__add_note)")
        assert not (tmp_path / "workspace/notes/second.txt").exists()
        assert "needs your confirmation even though it is allowlisted" in approval.await_args.args[2]
        assert await registry.execute("notes__list_notes", {}) == {"text": "first.txt", "is_error": False, "structured_content": {"result": ["first.txt"]}}      # reading never asks
