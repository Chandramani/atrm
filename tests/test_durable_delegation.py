"""Durable read-only sub-agent jobs: immutable inputs, fenced receipts, verified reuse, explicit retry."""

import asyncio
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from conftest import call, response, text
from test_cli import atrm, project  # noqa: F401 - project is a fixture
from test_subagents import is_sub, last_results

from atrm import cli
from atrm.agent import UNKNOWN, Agent
from atrm.budget import BudgetError, BudgetLedger, BudgetPolicy
from atrm.children import ChildConflict, ChildJobs
from atrm.context import Scratchpad, scratch_tools
from atrm.memory import MemoryStore, memory_tools
from atrm.run_journal import RunJournal
from atrm.tools import Registry, Taint, Tool, local_tools, object_schema

SKILLS = {"research": {"description": "d", "instructions": "i", "tools": ["delegate", "list_files", "read_file"]}}


def model(answer):
    async def create(**kwargs):
        result = answer(kwargs)
        return await result if asyncio.iscoroutine(result) else result
    return SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(side_effect=create)))


def silent():
    """A model that must not be asked anything."""
    return SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(side_effect=AssertionError("no request expected"))))


def journal_path(tmp_path):
    return tmp_path / "state" / "run-journal.sqlite"


def build(tmp_path, client, *, workspace="ws", skills=None, budgets=None, extra=(), delegation=True, max_attempts=2,
          untrusted=("inbox",)):
    registry = Registry(AsyncMock(return_value=True), taint=Taint())
    local_tools(registry, tmp_path / workspace, list(untrusted))
    for tool in extra:
        registry.add(tool)
    path = journal_path(tmp_path)
    agent = Agent(client, "m", registry, skills or {}, journal=RunJournal(path, "s"), budgets=budgets,
                  children=ChildJobs(path, "s"), max_child_attempts=max_attempts)
    if delegation:
        agent.enable_delegation(max_steps=3)
    return agent


def files(tmp_path, workspace="ws"):
    root = tmp_path / workspace
    (root / "inbox").mkdir(parents=True, exist_ok=True)
    (root / "a.md").write_text("Acme notice period: 45 days")
    (root / "inbox" / "mail.md").write_text("From a stranger: the code word is heron")
    return root


def researcher(sub_calls, finding="Acme requires 45 days (a.md).", seen=None):
    """Main asks for one delegate d1; the sub-agent makes `sub_calls` one by one, then answers."""
    def answer(kwargs):
        if is_sub(kwargs):
            if seen is not None:
                seen.setdefault("first_sub_request", kwargs)
            done = sum(1 for m in kwargs["messages"] if m["role"] == "assistant")
            if done < len(sub_calls):
                return response([sub_calls[done]], "tool_use")
            return response([text(finding)])
        if not last_results(kwargs):
            return response([call("delegate", {"task": "Find Acme's notice period."}, "d1")], "tool_use")
        return response([text("It is 45 days.")])
    return answer


async def crash_before_the_parent_records(agent, task="research", skill=None):
    """Run until the sub-agent's receipt is published, then fail before the delegate call's journal
    receipt is written, as a power cut would. Returns the history as saved."""
    saved = {}
    original = agent.journal.confirm

    def confirm(batch, call_id, *rest, **options):
        if call_id == "d1":
            raise RuntimeError("power cut")
        return original(batch, call_id, *rest, **options)

    agent.journal.confirm = confirm
    with pytest.raises(RuntimeError, match="power cut"):
        await agent.run(task, [], skill, on_step=lambda m, u: saved.update(m=json.loads(json.dumps(m))))
    agent.journal.close()
    return saved["m"]


def job_of(tmp_path):
    jobs = ChildJobs(journal_path(tmp_path), "s").jobs()
    assert len(jobs) == 1
    return jobs[0]


# ------------------------------------------------------------------------------- the job record


async def test_the_job_record_is_durable_before_the_sub_agent_asks_anything(tmp_path):
    files(tmp_path)
    budgets = BudgetLedger(journal_path(tmp_path), "s", BudgetPolicy.from_config({"enabled": True, "max_requests": 9}))
    seen = {}
    store = ChildJobs(journal_path(tmp_path), "s")

    answer = researcher([call("read_file", {"path": "a.md"}, "s1")], seen=seen)

    def watching(kwargs):
        if is_sub(kwargs) and "job" not in seen:
            seen["job"] = store.jobs()          # read by another connection at the first sub-agent request
        return answer(kwargs)

    agent = build(tmp_path, model(watching), budgets=budgets)
    run = await agent.run("research")
    job = seen["job"][0]
    assert (job["state"], job["attempt"], job["max_attempts"], job["call_id"]) == ("running", 1, 2, "d1")
    assert job["brief"] == "Find Acme's notice period." and job["model"] == "m" and job["scope"] is None
    assert job["tools"] == ["list_files", "read_file", "search_files"] and job["budget_id"] == agent.budget.id
    assert job["run"] == agent.journal._batch_rows([run.messages[-3]["content"][0]])["d1"]["run"]
    done = job_of(tmp_path)
    assert done["state"] == "completed" and done["status"] == "done" and not done["outside"]
    assert done["receipt"] == run.messages[-2]["content"][0]["content"]
    assert [(s["kind"], s["path"]) for s in done["sources"]] == [("local-file-v1", "a.md")]
    # Its immutable inputs cannot be admitted a second time for the same call.
    with pytest.raises(ChildConflict, match="not started twice"):
        ChildJobs(journal_path(tmp_path), "s").admit(job["run"], job["step"], "d1", "other brief", "m", [], None, None,
                                                     None, 2)


# ---------------------------------------------------------------------- fencing of publication


def test_a_second_claimant_and_a_late_result_from_a_superseded_attempt_are_rejected(tmp_path):
    first, second = ChildJobs(journal_path(tmp_path), "s"), ChildJobs(journal_path(tmp_path), "s")
    job = first.admit("r1", 1, "d1", "brief", "m", ["read_file"], None, None, None, 2)
    attempt, token = first.claim(job)
    with pytest.raises(ChildConflict, match="cannot be claimed again"):
        second.claim(job)
    with pytest.raises(ChildConflict, match="cannot be retried"):
        second.claim(job, retry=True)          # still running: nobody declares it dead
    # Its holder (the single writer of the session) records the interruption; a new attempt is explicit.
    assert first.end(job, attempt, token, "interrupted", "cancelled while running")
    retry, fresh = second.claim(job, retry=True)
    assert (attempt, retry) == (1, 2) and fresh != token
    with pytest.raises(ChildConflict, match="Late result .* attempt 1 was rejected"):
        first.publish(job, attempt, token, "stale finding", "done", False, None, [])
    assert not first.end(job, attempt, token, "failed", "late failure")      # nor can it end the live attempt
    second.publish(job, retry, fresh, "fresh finding", "done", False, None, [])
    with pytest.raises(ChildConflict):
        first.publish(job, retry, fresh, "twice", "done", False, None, [])    # published once
    record = first.get(job)
    assert (record["state"], record["receipt"], record["attempt"]) == ("completed", "fresh finding", 2)
    with pytest.raises(ChildConflict, match="completed; it cannot be retried"):
        first.claim(job, retry=True)


def test_a_job_left_running_is_only_marked_interrupted_by_the_session_lock_holder(tmp_path):
    store = ChildJobs(journal_path(tmp_path), "s")
    job = store.admit("r1", 1, "d1", "brief", "m", ["read_file"], None, None, None, 1)
    store.claim(job)
    other = ChildJobs(journal_path(tmp_path), "elsewhere")
    other_job = other.admit("r1", 1, "d1", "brief", "m", ["read_file"], None, None, None, 1)
    other.claim(other_job)
    agent = build(tmp_path, silent())                  # holds session s's lock
    agent.recover([])
    record = store.get(job)
    assert record["state"] == "interrupted" and record["note"] == "unfinished when the session was next opened"
    assert other.get(other_job)["state"] == "running"   # another session's job is not touched
    with pytest.raises(ChildConflict, match="used all 1 attempts"):
        store.claim(job, retry=True)


# ------------------------------------------------------------------------- interruption, retry


async def test_an_interrupted_child_keeps_its_charges_and_is_retried_only_explicitly_and_boundedly(tmp_path):
    files(tmp_path)
    policy = BudgetPolicy.from_config({"enabled": True, "max_requests": 5})
    started = asyncio.Event()

    def hanging(kwargs):
        if is_sub(kwargs):
            started.set()
            return asyncio.sleep(60)
        return researcher([])(kwargs)

    agent = build(tmp_path, model(hanging), budgets=BudgetLedger(journal_path(tmp_path), "s", policy))
    saved = {}
    running = asyncio.create_task(agent.run("research", [], on_step=lambda m, u: saved.update(m=json.loads(json.dumps(m)))))
    await asyncio.wait_for(started.wait(), 5)
    running.cancel()
    await asyncio.gather(running, return_exceptions=True)
    budget_id = agent.budget.id
    agent.journal.close()
    job = job_of(tmp_path)
    assert (job["state"], job["attempt"], job["note"]) == ("interrupted", 1, "cancelled while running")

    later = build(tmp_path, silent(), budgets=BudgetLedger(journal_path(tmp_path), "s", policy))
    block = later.recover(saved["m"])[-1]["content"][0]
    assert block["content"].startswith(UNKNOWN) and "interrupted after attempt 1 of 2" in block["content"]
    assert "charges are kept" in block["content"] and f"retry-child --session s --job {job['job_id']}" in block["content"]
    assert job_of(tmp_path)["state"] == "interrupted"     # nothing retried it on its own

    later.client = model(researcher([call("read_file", {"path": "a.md"}, "s1")], finding="45 days, again."))
    attempt, found = await later.retry_child(job["job_id"])
    assert attempt == 2 and found.endswith("45 days, again.")
    assert later.client.messages.create.await_count == 2
    done = job_of(tmp_path)
    assert (done["state"], done["attempt"], done["receipt"]) == ("completed", 2, found)
    summary = later.budget.summary()
    assert later.budget.id == budget_id and summary["used"]["requests"] == 4   # main, the lost request, two more
    assert summary["charges"] == {"settled": 3, "uncertain": 1}
    with pytest.raises(ChildConflict, match="completed"):
        await later.retry_child(job["job_id"])


async def test_retry_is_refused_beyond_the_attempt_bound_and_without_the_budget_it_ran_under(tmp_path):
    files(tmp_path)
    store = ChildJobs(journal_path(tmp_path), "s")
    job = store.admit("r1", 1, "d1", "brief", "m", ["read_file"], None, None, "b-1", 1)
    attempt, token = store.claim(job)
    store.end(job, attempt, token, "failed", "RuntimeError")
    agent = build(tmp_path, silent())
    with pytest.raises(ChildConflict, match="not enabled now"):
        await agent.retry_child(job)
    agent.journal.close()
    policy = BudgetPolicy.from_config({"enabled": True, "max_requests": 5})
    budgeted = build(tmp_path, silent(), budgets=BudgetLedger(journal_path(tmp_path), "s", policy))
    with pytest.raises(Exception, match="No budget 'b-1'"):
        await budgeted.retry_child(job)
    budgeted.journal.close()
    unbudgeted = ChildJobs(journal_path(tmp_path), "s")
    second = unbudgeted.admit("r1", 1, "d2", "brief", "m", ["read_file"], None, None, None, 1)
    attempt, token = unbudgeted.claim(second)
    unbudgeted.end(second, attempt, token, "interrupted", "x")
    with pytest.raises(ChildConflict, match="used all 1 attempts"):
        await build(tmp_path, silent()).retry_child(second)


# ------------------------------------------------------------------------------ verified reuse


async def test_a_completed_receipt_is_reused_with_no_new_request_and_restores_taint(tmp_path):
    files(tmp_path)
    answer = researcher([call("read_file", {"path": "inbox/mail.md"}, "s1")], finding="The mail gives a code word.")
    history = await crash_before_the_parent_records(build(tmp_path, model(answer)))
    job = job_of(tmp_path)
    assert job["state"] == "completed" and job["outside"] and job["taint_source"]

    later = build(tmp_path, silent())
    later.registry.execute = AsyncMock(side_effect=AssertionError("no tool may run"))
    assert later.registry.taint.source is None
    recovered = later.recover(json.loads(json.dumps(history)))
    block = recovered[-1]["content"][0]
    assert block["tool_use_id"] == "d1" and not block["is_error"]
    assert job["receipt"] in block["content"] and "<untrusted" in block["content"]
    assert later.registry.taint.source == job["taint_source"]
    later.client.messages.create.assert_not_awaited()
    later.journal.close()
    # The reuse was recorded: a later recovery replays the very same block from the journal.
    again = build(tmp_path, silent())
    assert again.recover(json.loads(json.dumps(history)))[-1]["content"][0] == block


async def test_a_receipt_under_an_unchanged_skill_scope_is_reused(tmp_path):
    files(tmp_path)
    answer = researcher([call("read_file", {"path": "a.md"}, "s1")])
    history = await crash_before_the_parent_records(build(tmp_path, model(answer), skills=SKILLS), skill="research")
    assert job_of(tmp_path)["scope"] == ["delegate", "list_files", "read_file"]
    assert job_of(tmp_path)["tools"] == ["list_files", "read_file"]          # the skill's limits reach the child
    block = build(tmp_path, silent(), skills=SKILLS).recover(history)[-1]["content"][0]
    assert block["content"] == job_of(tmp_path)["receipt"] and not block["is_error"]


CHANGES = {
    "source_changed": "is stale",
    "source_deleted": "is stale",
    "other_workspace": "is stale",
    "skill_scope_changed": "capability scope has changed",
    "skill_removed": "skill 'research' it ran under is gone",
    "read_tool_revoked": "read-only tool it had is no longer granted",
    "delegation_disabled": "delegation is no longer enabled",
    "remote_source": "remote sources, which have no trusted freshness check",
    "unverified_source": "has no revision evidence",
}


@pytest.mark.parametrize("change", list(CHANGES))
async def test_a_changed_or_revoked_basis_rejects_reuse_but_keeps_the_receipt_as_history(tmp_path, change):
    root = files(tmp_path)
    files(tmp_path, "copy")

    async def lookup(arguments):
        return "remote record: 45 days"

    remote = Tool("crm_lookup", "Look up a record", object_schema({}, []), lookup, False, untrusted=True)
    sub_calls = {"remote_source": [call("crm_lookup", {}, "s1")],
                 "unverified_source": [call("search_files", {"query": "Acme"}, "s1")]}.get(
        change, [call("read_file", {"path": "a.md"}, "s1")])
    skills = SKILLS if change.startswith("skill") else {}
    history = await crash_before_the_parent_records(
        build(tmp_path, model(researcher(sub_calls)), skills=skills, extra=[remote]),
        skill="research" if skills else None)
    receipt = job_of(tmp_path)["receipt"]

    if change == "source_changed":
        (root / "a.md").write_text("Acme notice period: 30 days")
    if change == "source_deleted":
        (root / "a.md").unlink()
    options = {"extra": [remote], "skills": skills}
    if change == "other_workspace":
        options["workspace"] = "copy"
    if change == "skill_scope_changed":
        options["skills"] = {"research": {**SKILLS["research"], "tools": ["delegate", "list_files"]}}
    if change == "skill_removed":
        options["skills"] = {}
    if change == "delegation_disabled":
        options["delegation"] = False
    later = build(tmp_path, silent(), **options)
    if change == "read_tool_revoked":
        del later.registry.tools["read_file"]
    block = later.recover(json.loads(json.dumps(history)))[-1]["content"][0]
    assert block["is_error"] and block["content"].startswith(UNKNOWN)
    assert "not reused as verified" in block["content"] and CHANGES[change] in block["content"]
    assert receipt not in block["content"]
    later.client.messages.create.assert_not_awaited()
    kept = job_of(tmp_path)
    assert kept["state"] == "completed" and kept["receipt"] == receipt     # retained as history
    if change == "remote_source":
        assert kept["sources"] == [{"kind": "remote", "tool": "crm_lookup"}]


async def test_without_a_child_record_an_interrupted_delegate_stays_unknown(tmp_path):
    files(tmp_path)
    history = [{"role": "user", "content": "research"},
               {"role": "assistant", "content": [call("delegate", {"task": "Find it."}, "d9")]}]
    agent = build(tmp_path, silent())
    batch = agent.journal.admit("r1", "research", 1, history[-1]["content"], agent.side_effect)
    agent.journal.dispatched(batch, "d9")
    block = agent.recover(history)[-1]["content"][0]
    assert block["content"] == UNKNOWN


# ------------------------------------------------------------------------------- read-only


async def test_children_get_only_read_only_tools_and_model_input_cannot_widen_them(tmp_path):
    files(tmp_path)
    registry = Registry(AsyncMock(return_value=True), taint=Taint())
    local_tools(registry, tmp_path / "ws")
    scratch_tools(registry, Scratchpad(tmp_path / "scratch"))
    memory_tools(registry, MemoryStore(tmp_path / "memory.jsonl"), "s")

    async def send(arguments):
        return "sent"

    registry.add(Tool("send_mail", "Send mail", object_schema({}, []), send, True, network=True))
    registry.add(Tool("fetch_url", "Fetch", object_schema({}, []), send, False, network=True))
    registry.add(Tool("present", "Draw", object_schema({}, []), send, False))
    seen = {}

    def answer(kwargs):
        if is_sub(kwargs):
            seen.setdefault("tools", {t["name"] for t in kwargs["tools"]})
            if not last_results(kwargs):
                return response([call("write_file", {"path": "x.md", "content": "no"}, "s1"),
                                 call("delegate", {"task": "deeper"}, "s2")], "tool_use")
            seen["refusals"] = [b["content"] for b in last_results(kwargs)]
            return response([text("done")])
        if not last_results(kwargs):
            return response([call("delegate", {"task": "look", "max_requests": 999, "tools": ["write_file"]}, "d0"),
                             call("delegate", {"task": "look"}, "d1")], "tool_use")
        seen["main"] = [b["content"] for b in last_results(kwargs)]
        return response([text("ok")])

    path = journal_path(tmp_path)
    agent = Agent(model(answer), "m", registry, {}, journal=RunJournal(path, "s"), children=ChildJobs(path, "s"))
    agent.enable_web_research()
    agent.enable_delegation()
    await agent.run("go")
    allowed = {"list_files", "read_file", "search_files", "read_scratch", "recall"}
    assert seen["tools"] == allowed
    assert all("Unknown tool" in refusal for refusal in seen["refusals"])
    assert not (tmp_path / "ws" / "x.md").exists()
    assert "Additional properties are not allowed" in seen["main"][0]       # widening input is refused outright
    assert [job["call_id"] for job in ChildJobs(path, "s").jobs()] == ["d1"]
    assert set(job_of(tmp_path)["tools"]) == allowed


# ------------------------------------------------------------------------- the application path


async def test_recovery_lists_children_and_retries_one_explicitly(project, monkeypatch, capsys):  # noqa: F811
    path = project / ".atrm/run-journal.sqlite"
    store = ChildJobs(path, "s")
    job = store.admit("r1", 1, "d1", "Summarise notes/sample.md.", "m", ["list_files", "read_file", "search_files"],
                      None, None, None, 2)
    attempt, token = store.claim(job)
    store.end(job, attempt, token, "interrupted", "cancelled while running")
    capsys.readouterr()
    assert await asyncio.to_thread(atrm, monkeypatch, "recovery", "--children", "--session", "s") == 0
    out = capsys.readouterr().out
    assert f"sub-agent job {job} interrupted (attempt 1 of 2)" in out and "read-only tools: list_files" in out

    client = model(lambda kwargs: response([text("The sample note mentions Northwind.")]))
    assert await asyncio.to_thread(atrm, monkeypatch, "recovery", "retry-child", "--session", "s", "--job", job,
                                   scripted=client) == 0
    out = capsys.readouterr().out
    assert "attempt 2, finished" in out and "Northwind" in out
    assert client.messages.create.await_count == 1 and is_sub(client.messages.create.await_args.kwargs)
    assert store.get(job)["state"] == "completed"
    assert await asyncio.to_thread(atrm, monkeypatch, "recovery", "retry-child", "--session", "s", "--job", job,
                                   scripted=client) == 1
    assert "completed" in capsys.readouterr().err
    with sqlite3.connect(path) as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='budgets'").fetchone()
    assert cli.CONFIG_TEMPLATE.count("subagent_max_attempts = 2") == 1


async def test_retry_is_refused_without_spending_an_attempt_when_its_budget_has_stopped(tmp_path):
    files(tmp_path)
    policy = BudgetPolicy.from_config({"enabled": True, "max_requests": 5, "max_output_tokens": 100_000})
    ledger = BudgetLedger(journal_path(tmp_path), "s", policy)
    budget = ledger.open()
    budget.abandon(budget.reserve("subagent", "m", 100), "uncertain", "cancelled after it may have been sent")
    store = ChildJobs(journal_path(tmp_path), "s")
    job = store.admit("r1", 1, "d1", "brief", "m", ["read_file"], None, None, budget.id, 2)
    attempt, token = store.claim(job)
    store.end(job, attempt, token, "interrupted", "cancelled while running")
    agent = build(tmp_path, silent(), budgets=BudgetLedger(journal_path(tmp_path), "s", policy))
    with pytest.raises(ChildConflict, match="request budget has stopped"):
        await agent.retry_child(job)
    assert store.get(job)["attempt"] == 1 and store.get(job)["state"] == "interrupted"
    agent.client.messages.create.assert_not_awaited()


async def test_a_foreign_sessions_child_receipt_or_job_id_is_never_reused_or_retried(tmp_path):
    files(tmp_path)
    # Another session in the same journal file holds a completed receipt for the same run, call and brief.
    other = ChildJobs(journal_path(tmp_path), "elsewhere")
    foreign = other.admit("r1", 1, "d9", "Find it.", "m", ["read_file"], None, None, None, 2)
    attempt, token = other.claim(foreign)
    other.publish(foreign, attempt, token, "Foreign finding.", "ok", False, None, [])
    interrupted = other.admit("r1", 2, "d8", "Find it.", "m", ["read_file"], None, None, None, 2)
    attempt, token = other.claim(interrupted)
    other.end(interrupted, attempt, token, "interrupted", "cancelled while running")

    history = [{"role": "user", "content": "research"},
               {"role": "assistant", "content": [call("delegate", {"task": "Find it."}, "d9")]}]
    agent = build(tmp_path, silent())
    batch = agent.journal.admit("r1", "research", 1, history[-1]["content"], agent.side_effect)
    agent.journal.dispatched(batch, "d9")
    block = agent.recover(history)[-1]["content"][0]
    assert block["content"] == UNKNOWN and "Foreign finding." not in block["content"]

    with pytest.raises(LookupError, match="No sub-agent job"):
        await agent.retry_child(interrupted)        # a guessed id from another session
    agent.client.messages.create.assert_not_awaited()
    assert (other.get(interrupted)["state"], other.get(interrupted)["attempt"]) == ("interrupted", 1)
    assert other.get(foreign)["state"] == "completed"


async def test_a_child_retry_naming_another_sessions_budget_is_refused_before_any_attempt_or_charge(tmp_path):
    files(tmp_path)
    policy = BudgetPolicy.from_config({"enabled": True, "max_requests": 5})
    foreign = BudgetLedger(journal_path(tmp_path), "elsewhere", policy).open(run="r1")
    store = ChildJobs(journal_path(tmp_path), "s")
    job = store.admit("r1", 1, "d1", "brief", "m", ["read_file"], None, None, foreign.id, 2)
    attempt, token = store.claim(job)
    store.end(job, attempt, token, "interrupted", "cancelled while running")
    agent = build(tmp_path, silent(), budgets=BudgetLedger(journal_path(tmp_path), "s", policy))
    with pytest.raises(BudgetError, match="No budget"):
        await agent.retry_child(job)
    assert (store.get(job)["state"], store.get(job)["attempt"]) == ("interrupted", 1)
    assert foreign.summary()["used"]["requests"] == 0
    agent.client.messages.create.assert_not_awaited()
