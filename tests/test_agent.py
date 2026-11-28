from datetime import date
from unittest.mock import AsyncMock

import pytest
from conftest import call, fake_client, response, text

from son_of_anton.agent import Agent, Usage, compact, repair, transcript
from son_of_anton.tools import Registry, local_tools


def registry_for(folder, approve=True, **options):
    registry = Registry(AsyncMock(return_value=approve), **options)
    local_tools(registry, folder)
    return registry


async def test_model_action_result_and_final_answer(tmp_path):
    registry = registry_for(tmp_path)
    client = fake_client(
        response([call("write_file", {"path": "brief.md", "content": "Today's priorities"})], "tool_use"),
        response([text("Saved brief.md")]),
    )
    run = await Agent(client, "test-model", registry, {}).run("Write a brief")
    assert (run.answer, run.status, run.steps) == ("Saved brief.md", "done", 2)
    assert (tmp_path / "brief.md").read_text() == "Today's priorities"
    result = run.messages[2]["content"][0]
    assert result["tool_use_id"] == "t1" and not result["is_error"]
    assert run.messages[-1]["role"] == "assistant"
    registry.approve.assert_awaited_once()


async def test_request_carries_the_date_caching_and_every_tool(tmp_path):
    client = fake_client(response([text("ok")]))
    agent = Agent(client, "m", registry_for(tmp_path), {"brief": {"description": "d", "instructions": "Do X."}},
                  context="Workspace note.", today=lambda: date(2026, 11, 28))
    await agent.run("hi", skill="brief")
    sent = client.messages.create.await_args.kwargs
    assert "Today is Saturday, 28 November 2026." in sent["system"]
    assert "Workspace note." in sent["system"] and "Do X." in sent["system"]
    assert sent["cache_control"] == {"type": "ephemeral"}
    assert {t["name"] for t in sent["tools"]} >= {"list_files", "read_file", "search_files", "write_file",
                                                  "append_file", "edit_file"}


async def test_denied_write_has_no_side_effect_and_is_recorded(tmp_path):
    registry = registry_for(tmp_path, approve=False)
    result = await registry.execute("write_file", {"path": "x", "content": "secret"})
    assert "denied" in result["error"]
    assert not (tmp_path / "x").exists()
    assert registry.denied == ["write_file"]


async def test_allowlist_and_always_skip_the_question(tmp_path):
    registry = registry_for(tmp_path, approve=False, auto_approve=["write_file"])
    assert await registry.execute("write_file", {"path": "a", "content": "1"}) == {"written": "a"}
    registry.approve.assert_not_awaited()
    always = Registry(AsyncMock(return_value="always"))
    local_tools(always, tmp_path)
    await always.execute("append_file", {"path": "a", "content": "2"})
    await always.execute("append_file", {"path": "a", "content": "3"})
    always.approve.assert_awaited_once()
    assert (tmp_path / "a").read_text() == "123"


async def test_validation_precedes_approval(tmp_path):
    registry = registry_for(tmp_path)
    assert "error" in await registry.execute("write_file", {"path": "x"})
    assert "error" in await registry.execute("write_file", {"path": "x", "content": "c", "extra": 1})
    registry.approve.assert_not_awaited()
    assert (await registry.execute("nonexistent", {}))["error"] == "Unknown tool: nonexistent"


async def test_step_limit(tmp_path):
    client = fake_client(repeat=response([call("list_files", {})], "tool_use"))
    run = await Agent(client, "test", registry_for(tmp_path), {}, max_steps=2).run("Loop")
    assert run.status == "step_limit" and "step limit" in run.answer
    assert client.messages.create.await_count == 2
    assert run.messages[-2]["content"][0]["type"] == "tool_result"
    assert run.messages[-1]["role"] == "assistant"


@pytest.mark.parametrize("stop, expected", [
    ("max_tokens", "cut off at the output limit"),
    ("refusal", "declined"),
    ("model_context_window_exceeded", "no longer fits"),
    ("something_new", "stopped early (something_new)"),
])
async def test_early_stops_are_reported_not_raised(stop, expected):
    blocks = [] if stop == "refusal" else [text("Partial")]
    run = await Agent(fake_client(response(blocks, stop)), "test", Registry(None), {}).run("Task")
    assert run.status == "stopped" and expected in run.answer
    assert run.messages[-1]["role"] == "assistant" and run.messages[-1]["content"]


async def test_a_paused_turn_is_resumed():
    client = fake_client(response([text("Working")], "pause_turn"), response([text("Done")]))
    run = await Agent(client, "test", Registry(None), {}).run("Task")
    assert (run.answer, run.status, run.steps) == ("Done", "done", 2)
    assert [m["role"] for m in run.messages] == ["user", "assistant", "assistant"]


async def test_progress_is_handed_over_after_every_step_and_events_are_reported(tmp_path):
    saved, events = [], []
    client = fake_client(
        response([call("list_files", {})], "tool_use", tokens=(50, 5)),
        response([call("read_file", {"path": "missing.md"}, "t2")], "tool_use", tokens=(10, 5), cache_read=60),
        response([text("Nothing there")], tokens=(10, 5), cache_read=80, cache_write=7),
    )
    agent = Agent(client, "test", registry_for(tmp_path), {}, on_event=lambda *event: events.append(event))
    run = await agent.run("Look", on_step=lambda messages, usage: saved.append(len(messages)))
    assert saved == [2, 3, 4, 5]                              # before each step's tools run, and after
    assert [e[:2] for e in events] == [("call", "list_files"), ("result", "list_files"),
                                       ("call", "read_file"), ("result", "read_file")]
    assert "error" in events[3][2] and run.messages[4]["content"][0]["is_error"]
    usage = run.usage
    assert (usage.input_tokens, usage.cache_read_tokens, usage.cache_write_tokens, usage.output_tokens) == (70, 140, 7, 15)
    assert usage.context_tokens == 10 + 80 + 7 + 5


def test_cost_uses_configured_prices():
    usage = Usage(input_tokens=1_000_000, cache_read_tokens=1_000_000, cache_write_tokens=1_000_000,
                  output_tokens=1_000_000)
    assert usage.cost({"input": 2.0, "output": 10.0, "cache_read": 0.1}) == pytest.approx(2 + 0.1 + 2.5 + 10)
    assert usage.cost(None) is None and usage.cost({"input": 2.0}) is None


def test_an_interrupted_history_is_repaired_by_appending():
    history = [{"role": "user", "content": "go"},
               {"role": "assistant", "content": [text("ok"), call("write_file", {}, "a"), call("list_files", {}, "b")]}]
    fixed = repair(list(history))
    assert fixed[:2] == history
    assert [(r["tool_use_id"], r["is_error"]) for r in fixed[2]["content"]] == [("a", True), ("b", True)]
    complete = [{"role": "user", "content": "go"}, {"role": "assistant", "content": [text("done")]}]
    assert repair(list(complete)) == complete and repair([]) == []


async def test_a_run_resumes_from_an_interrupted_history(tmp_path):
    history = [{"role": "user", "content": "go"}, {"role": "assistant", "content": [call("list_files", {}, "z")]}]
    client = fake_client(response([text("Carrying on")]))
    run = await Agent(client, "test", registry_for(tmp_path), {}).run("continue", history)
    roles = [m["role"] for m in client.messages.create.await_args.kwargs["messages"]]
    assert roles[:4] == ["user", "assistant", "user", "user"] and run.answer == "Carrying on"
    assert len(history) == 2


async def test_compaction_replaces_history_with_a_summary():
    history = [{"role": "user", "content": "Plan my week"},
               {"role": "assistant", "content": [{"type": "thinking", "thinking": "secret", "signature": "s"},
                                                 text("Reading"), call("read_file", {"path": "a.md"})]},
               {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "Call on Thursday"}]}]
    rendered = transcript(history)
    assert "USER: Plan my week" in rendered and "TOOL CALL read_file" in rendered and "Call on Thursday" in rendered
    assert "secret" not in rendered
    client = fake_client(response([text("The user planned a week; a call is on Thursday.")]))
    short = await compact(client, "m", history)
    assert [m["role"] for m in short] == ["user", "assistant"]
    assert "a call is on Thursday" in short[0]["content"]
    with pytest.raises(RuntimeError):
        await compact(fake_client(response([])), "m", history)


async def test_a_tool_can_have_its_own_time_limit():
    import asyncio

    from son_of_anton.tools import Tool

    async def slow(arguments):
        await asyncio.sleep(0.2)
        return "done"

    registry = Registry(None, timeout=0.05)
    registry.add(Tool("quick_limit", "x", {"type": "object"}, slow, False))
    registry.add(Tool("own_limit", "x", {"type": "object"}, slow, False, timeout=2))
    assert await registry.execute("quick_limit", {}) == {"error": "quick_limit did not finish within 0 seconds and was stopped."}
    assert await registry.execute("own_limit", {}) == "done"
