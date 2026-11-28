import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from conftest import call, response, text

from son_of_anton.agent import SUB_SYSTEM, Agent, compact, split_recent
from son_of_anton.context import Scratchpad, scratch_tools
from son_of_anton.memory import MemoryStore, memory_tools
from son_of_anton.tools import Registry, local_tools


def scripted(answer):
    """A model that is asked by both the main agent and its sub-agents; `answer` decides per request."""
    async def create(**kwargs):
        return answer(kwargs)
    mock = AsyncMock(side_effect=create)
    return SimpleNamespace(messages=SimpleNamespace(create=mock))


def workspace(tmp_path, approve=True):
    registry = Registry(AsyncMock(return_value=approve))
    local_tools(registry, tmp_path)
    (tmp_path / "a.md").write_text("Acme notice period: 45 days")
    (tmp_path / "b.md").write_text("Northwind notice period: 90 days")
    return registry


def is_sub(kwargs):
    return kwargs["system"].startswith(SUB_SYSTEM)


def last_results(kwargs):
    content = kwargs["messages"][-1]["content"]
    return content if isinstance(content, list) else []


async def test_a_sub_agent_works_in_its_own_context_with_read_only_tools(tmp_path):
    registry = workspace(tmp_path)
    events, seen = [], {}

    def answer(kwargs):
        if is_sub(kwargs):
            seen["sub_tools"] = {t["name"] for t in kwargs["tools"]}
            seen["sub_first"] = kwargs["messages"][0]["content"]
            if not last_results(kwargs):
                return response([call("read_file", {"path": "a.md"}, "s1")], "tool_use", tokens=(300, 10))
            return response([text("Acme requires 45 days (a.md, line 1).")], tokens=(350, 20))
        if not last_results(kwargs):
            return response([call("delegate", {"task": "Read a.md and report the notice period."}, "d1")], "tool_use", tokens=(100, 10))
        seen["main_saw"] = last_results(kwargs)[0]["content"]
        return response([text("It is 45 days.")], tokens=(120, 10))

    agent = Agent(scripted(answer), "m", registry, {}, on_event=lambda *e: events.append(e))
    agent.enable_delegation(max_steps=5)
    run = await agent.run("What is Acme's notice period?")
    assert run.answer == "It is 45 days." and run.steps == 2
    assert seen["sub_first"] == "Read a.md and report the notice period."
    assert seen["sub_tools"] == {"list_files", "read_file", "search_files"}      # nothing that writes or delegates
    assert seen["main_saw"] == "[Sub-agent 1: 2 steps]\nAcme requires 45 days (a.md, line 1)."
    # The file's contents never entered the main conversation, only the finding did.
    assert "Acme notice period: 45 days" not in str(run.messages)
    assert (run.usage.input_tokens, run.usage.output_tokens) == (100 + 120 + 300 + 350, 10 + 10 + 10 + 20)
    assert ("call", "read_file", {"path": "a.md"}, "sub 1") in events
    assert ("call", "delegate", {"task": "Read a.md and report the notice period."}, "") in events
    assert "Delegation" in {r["section"] for r in agent.report}


async def test_sub_agents_asked_for_together_run_side_by_side_and_are_limited(tmp_path):
    registry = workspace(tmp_path)
    running, peak = 0, 0

    async def create(**kwargs):
        nonlocal running, peak
        if is_sub(kwargs):
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.02)
            running -= 1
            return response([text("Found: " + kwargs["messages"][0]["content"])])
        if not last_results(kwargs):
            return response([call("delegate", {"task": f"job {n}"}, f"d{n}") for n in (1, 2, 3)], "tool_use")
        return response([text(" | ".join(r["content"] for r in last_results(kwargs)))])

    client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(side_effect=create)))
    agent = Agent(client, "m", registry, {})
    agent.enable_delegation(limit=2)
    run = await agent.run("Do three jobs")
    assert peak == 2                                            # two ran at once; the third was refused
    first, second, third = run.answer.split(" | ")
    assert first.endswith("Found: job 1") and second.endswith("Found: job 2")
    assert "No more than 2 sub-agents per task" in third
    assert [r["is_error"] for r in run.messages[2]["content"]] == [False, False, True]


async def test_a_sub_agent_that_runs_out_of_steps_says_so(tmp_path):
    def answer(kwargs):
        if is_sub(kwargs):
            return response([call("list_files", {}, "s")], "tool_use")
        if not last_results(kwargs):
            return response([call("delegate", {"task": "loop"}, "d")], "tool_use")
        return response([text(last_results(kwargs)[0]["content"])])

    agent = Agent(scripted(answer), "m", workspace(tmp_path), {})
    agent.enable_delegation(max_steps=2)
    run = await agent.run("go")
    assert "[The sub-agent did not finish: step_limit.]" in run.answer


async def test_memory_and_guides_are_in_the_prompt_within_a_budget(tmp_path):
    registry = workspace(tmp_path)
    store = MemoryStore(tmp_path / "m.jsonl")
    memory_tools(registry, store)
    store.remember("procedure", "Save briefs in briefs/")
    for n in range(60):
        store.remember("fact", f"Fact number {n} about the user's projects and colleagues")
    client = scripted(lambda kwargs: response([text("ok")]))
    agent = Agent(client, "m", registry, {}, memory=store.standing(), memory_budget=120)
    await agent.run("hi")
    system = client.messages.create.await_args.kwargs["system"]
    assert "Save briefs in briefs/" in system and "Fact number 59" in system and "Fact number 0 " not in system
    assert "more lines left out to fit the budget]" in system and "Use recall to look up" in system
    first = agent.system()
    store.remember("fact", "A new fact saved mid-session")
    assert agent.system() is first                              # the prompt prefix stays the same all session


async def test_a_large_result_goes_to_the_scratchpad_and_is_read_back_in_parts(tmp_path):
    registry = workspace(tmp_path)
    pad = Scratchpad(tmp_path / "scratch")
    scratch_tools(registry, pad)
    (tmp_path / "big.txt").write_text("\n".join(f"entry {n} renewal" for n in range(2000)))
    events = []

    def answer(kwargs):
        results = last_results(kwargs)
        if not results:
            return response([call("search_files", {"query": "renewal"})], "tool_use")
        if "scratchpad" in results[0]["content"]:
            return response([call("read_scratch", {"name": "r1-search-files", "query": "entry 150 "}, "t2")], "tool_use")
        return response([text(results[0]["content"])])

    agent = Agent(scripted(answer), "m", registry, {}, scratchpad=pad, offload_chars=2000,
                  on_event=lambda *e: events.append(e))
    run = await agent.run("Find entry 150")
    stored = run.messages[2]["content"][0]["content"]
    assert "saved to the scratchpad as 'r1-search-files'" in stored and len(stored) < 3000
    assert "entry 150 renewal" in run.answer
    assert any(e[0] == "result" and e[4] and "kept out" in e[4] for e in events)


async def test_compaction_keeps_recent_exchanges_and_notes_word_for_word():
    history = [
        {"role": "user", "content": "Old task"},
        {"role": "assistant", "content": [call("list_files", {}, "a")]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": "files"}]},
        {"role": "assistant", "content": [text("Old answer")]},
        {"role": "user", "content": "Middle task"},
        {"role": "assistant", "content": [{"type": "thinking", "thinking": "hm", "signature": "s"}, text("Middle answer")]},
        {"role": "user", "content": "Latest task"},
        {"role": "assistant", "content": [text("Latest answer")]},
    ]
    older, recent = split_recent(history, keep=2)
    assert len(older) == 4 and recent == [
        {"role": "user", "content": "Middle task"}, {"role": "assistant", "content": "Middle answer"},
        {"role": "user", "content": "Latest task"}, {"role": "assistant", "content": "Latest answer"}]
    client = scripted(lambda kwargs: response([text("Earlier the user listed files.")], tokens=(500, 40)))
    from son_of_anton.agent import Usage
    usage = Usage()
    short = await compact(client, "m", history, notes={"plan": "ship on Friday"}, usage=usage)
    sent = client.messages.create.await_args.kwargs["messages"][0]["content"]
    assert "Old task" in sent and "Latest task" not in sent      # only the older part is summarised
    assert "Earlier the user listed files." in short[0]["content"]
    assert "Notes you saved, unchanged:\n- plan: ship on Friday" in short[0]["content"]
    assert [m["role"] for m in short] == ["user", "assistant", "user", "assistant", "user", "assistant"]
    assert short[2:] == recent and "thinking" not in str(short)
    assert (usage.input_tokens, usage.output_tokens) == (500, 40)
    unfinished = history + [{"role": "user", "content": "Now"}, {"role": "assistant", "content": [call("list_files", {}, "z")]}]
    assert split_recent(unfinished, keep=2) == (unfinished, [])    # a task in progress is never cut in two


async def test_a_long_task_is_summarised_part_way_and_carries_on(tmp_path):
    registry = workspace(tmp_path)
    pad = Scratchpad(tmp_path / "scratch")
    scratch_tools(registry, pad)
    pad.note("found", "Acme is 45 days")
    archived, saved = [], []

    def answer(kwargs):
        first = kwargs["messages"][0]["content"]
        if kwargs["system"].startswith("You compress"):
            return response([text("So far: read a.md.")], tokens=(900, 30))
        if isinstance(first, str) and first.startswith("Summary of our earlier conversation"):
            assert kwargs["messages"][-1]["content"].startswith("Continue the task you were given: Compare the contracts")
            assert "- found: Acme is 45 days" in first
            return response([text("Done after the summary.")], tokens=(200, 10))
        return response([call("read_file", {"path": "a.md"})], "tool_use", tokens=(5000, 10))

    agent = Agent(scripted(answer), "m", registry, {}, scratchpad=pad, compact_at=1000,
                  on_compact=lambda history: archived.append(len(history)))
    run = await agent.run("Compare the contracts", on_step=lambda messages, usage: saved.append(len(messages)))
    assert run.answer == "Done after the summary." and run.status == "done"
    assert archived == [3] and saved == [2, 3, 3]
    assert [m["role"] for m in run.messages] == ["user", "assistant", "user", "assistant"]
    assert run.usage.input_tokens == 5000 + 900 + 200
