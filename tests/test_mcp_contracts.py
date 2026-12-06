"""Offline contracts for restricting MCP tools and retaining structured observations."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from conftest import call, fake_client, response, text
from mcp.types import CallToolResult
from test_mcp import notes

from atrm import settings
from atrm.agent import Agent
from atrm.mcp import MCPConnections, flatten
from atrm.tools import Registry


def remote(name):
    return SimpleNamespace(name=name, description=name, input_schema={"type": "object"},
                           annotations={"readOnlyHint": True})


def reply(*, data=None, meta=None, failed=False, message="Readable summary"):
    return CallToolResult.model_validate({
        "content": [{"type": "text", "text": message}],
        "structuredContent": data, "_meta": meta, "isError": failed,
    })


async def test_only_exact_allowed_tools_are_registered_or_callable(tmp_path):
    approve = AsyncMock(return_value=True)
    registry = Registry(approve, auto_approve=["jobs__send_message"])
    session = SimpleNamespace(call_tool=AsyncMock(return_value=reply()))
    config = {"allowed_tools": ["search_jobs"], "read_only_tools": ["search_jobs", "send_message"],
              "auto_approve_tools": ["send_message"], "local_only": True}
    connection = MCPConnections({}, registry, tmp_path)
    connection._register("jobs", config, session,
                         [remote("search.jobs"), remote("search_jobs"), remote("send_message"), remote("new_tool")])
    assert connection.connected == {"jobs": ["jobs__search_jobs"]}
    assert set(registry.tools) == {"jobs__search_jobs"}
    for name in ("send_message", "new_tool", "search.jobs"):
        assert "Unknown tool" in (await registry.execute(f"jobs__{name}", {}))["error"]
    # Arguments cannot change the name sent over MCP, even with permissive remote schemas.
    await registry.execute("jobs__search_jobs", {"remote_name": "send_message"})
    session.call_tool.assert_awaited_once_with("search_jobs", {"remote_name": "send_message"})
    approve.assert_not_awaited()


async def test_explicit_empty_list_exposes_no_tools_even_with_approval(tmp_path):
    registry = Registry(AsyncMock(return_value=True))
    async with MCPConnections({"notes": notes(allowed_tools=[], auto_approve_tools=["add_note"])},
                              registry, tmp_path) as connection:
        assert connection.connected == {"notes": []}
        assert registry.tools == {}
        assert "Unknown tool" in (await registry.execute("notes__add_note", {"title": "x", "content": "x"}))["error"]
    assert not (tmp_path / "workspace/notes/x.txt").exists()


async def test_allowed_tool_works_over_local_stdio_and_blocked_action_does_not(tmp_path):
    registry = Registry(AsyncMock(return_value=True))
    async with MCPConnections({"notes": notes(allowed_tools=["list_notes"])}, registry, tmp_path):
        assert set(registry.tools) == {"notes__list_notes"}
        await registry.execute("notes__list_notes", {})
        assert "Unknown tool" in (await registry.execute("notes__add_note", {}))["error"]
    assert not list((tmp_path / "workspace/notes").glob("*.txt"))


@pytest.mark.parametrize("value", [None, False, "search_jobs", {}, [None], [1], [""]])
async def test_invalid_allowlist_is_rejected_before_any_server_starts(value, tmp_path):
    connection = MCPConnections({"jobs": {"command": "must-not-run", "allowed_tools": value}},
                                Registry(None), tmp_path, warn=lambda _: None)
    connection._open = AsyncMock()
    async with connection:
        assert "allowed_tools must be" in connection.failed["jobs"]
    connection._open.assert_not_awaited()


async def test_missing_allowlisted_name_fails_server_without_partial_registration(tmp_path):
    registry = Registry(None)
    async with MCPConnections({"typo": notes(allowed_tools=["list_notes", "not_offered"]),
                               "working": notes(allowed_tools=["list_notes"])},
                              registry, tmp_path, warn=lambda _: None) as connection:
        assert "not_offered" in connection.failed["typo"]
        assert connection.connected == {"working": ["working__list_notes"]}
        assert set(registry.tools) == {"working__list_notes"}


def test_settings_preserve_missing_versus_empty_allowlist_through_edit(tmp_path):
    import tomllib

    base = {"transport": "stdio", "command": "synthetic"}
    assert "allowed_tools" not in settings.clean("jobs", base)[0]
    assert settings.describe("jobs", base)["allowed_tools"] is None
    path = tmp_path / "atrm.toml"
    path.write_text('model = "synthetic"\n')
    for names in ([], ["search_jobs", "get_job_details"]):
        cleaned, _ = settings.clean("jobs", {**base, "allowed_tools": names})
        settings.save_server(path, "jobs", cleaned)
        saved = tomllib.loads(path.read_text())["mcp_servers"]["jobs"]
        shown = settings.describe("jobs", saved)
        assert shown["allowed_tools"] == names
        assert settings.clean("jobs", shown)[0]["allowed_tools"] == names
    for invalid in (None, "*", False, [""]):
        with pytest.raises(settings.SettingsError, match="allowed_tools"):
            settings.clean("jobs", {**base, "allowed_tools": invalid})


def test_structured_result_keeps_text_data_and_partial_failure_without_unwrapping():
    data = {"result": {"job_ids": ["123"], "pagination": {"reason": "time_budget", "next_offset": 25},
                       "section_errors": {"filters": {"error_type": "filters_dropped", "fields": ["location"]}}}}
    result = flatten(reply(data=data))
    assert result == {"text": "Readable summary", "structured_content": data, "is_error": False}
    assert json.loads(json.dumps(result))["structured_content"] == data
    assert flatten(reply(data={}, message=""))["structured_content"] == {}
    # A server's data called error is not the protocol error signal.
    assert "error" not in flatten(reply(data={"error": "domain data"}))


def test_error_metadata_and_structured_data_survive_with_or_without_text():
    meta = {"linkedin.dev/error": {"v": 1, "code": "rate_limited", "retry_after": 30}}
    for message in ("Too many requests", ""):
        result = flatten(reply(data={"partial_job_ids": ["123"]}, meta=meta, failed=True, message=message))
        assert result["is_error"] is True and result["error"]
        assert result["_meta"] == meta
        assert result["structured_content"] == {"partial_job_ids": ["123"]}
    metadata_only = flatten(reply(meta=meta, failed=True))
    assert metadata_only["_meta"] == meta and "structured_content" not in metadata_only


async def test_structured_error_is_an_error_in_agent_history_and_keeps_recovery_code(tmp_path):
    registry = Registry(None)
    session = SimpleNamespace(call_tool=AsyncMock(return_value=reply(
        meta={"provider/error": {"code": "session_expired"}}, failed=True, message="Sign in again")))
    MCPConnections({}, registry, tmp_path)._register(
        "jobs", {"allowed_tools": ["search_jobs"], "read_only_tools": ["search_jobs"],
                 "local_only": True}, session, [remote("search_jobs")])
    client = fake_client(response([call("jobs__search_jobs", {})], stop="tool_use"),
                         response([text("LinkedIn requires sign-in.")]))
    run = await Agent(client, "synthetic", registry, {}).run("Find jobs")
    observations = [block for m in run.messages if m["role"] == "user" and isinstance(m["content"], list)
                    for block in m["content"] if block.get("type") == "tool_result"]
    assert observations[0]["is_error"] is True
    assert "session_expired" in observations[0]["content"]
    assert "<untrusted" in observations[0]["content"]
    session.call_tool.assert_awaited_once()


def test_plain_text_replies_keep_their_existing_shape():
    result = reply(message="A plain reply")
    assert flatten(result) == "A plain reply"
    assert flatten(reply(failed=True, message="A plain failure")) == {"error": "A plain failure"}


def test_allowlist_does_not_grant_approval_and_does_not_expand_wildcards(tmp_path):
    registry = Registry(None)
    connection = MCPConnections({}, registry, tmp_path)
    connection._register("jobs", {"allowed_tools": ["search_jobs"]}, None, [remote("search_jobs")])
    assert registry.tools["jobs__search_jobs"].requires_approval
    assert registry.tools["jobs__search_jobs"].network
    assert registry.tools["jobs__search_jobs"].untrusted
    with pytest.raises(ValueError, match="not offered"):
        connection._register("wildcard", {"allowed_tools": ["search_*"]}, None, [remote("search_jobs")])
    assert not any(name.startswith("wildcard__") for name in registry.tools)
