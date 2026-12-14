"""Truthful per-call outcomes after an interrupted run: the run journal and its recovery."""

import asyncio
import json
import subprocess
import sys
from unittest.mock import AsyncMock

import pytest
from conftest import call, fake_client, response, text
from test_cli import Client, atrm, project  # noqa: F401 - project is a fixture
from test_subagents import is_sub, last_results, scripted

from atrm import cli
from atrm.agent import UNKNOWN, Agent, repair
from atrm.paths import state_dir
from atrm.run_journal import NOT_RUN, RunJournal, SessionBusy, binding
from atrm.tools import Registry, Taint, Tool, local_tools, object_schema


def journal_for(tmp_path, session="s", **options):
    return RunJournal(tmp_path / "state" / "run-journal.sqlite", session, **options)


def registry_with(tmp_path, approve=None, extra=()):
    registry = Registry(approve or AsyncMock(return_value=True))
    local_tools(registry, tmp_path / "ws")
    for tool in extra:
        registry.add(tool)
    return registry


def effect_tool(name, effects, behaviour=None, **options):
    """A side-effecting tool that records each time its handler really starts."""
    async def handler(arguments):
        effects.append((name, arguments))
        if behaviour:
            return await behaviour(arguments)
        return {"done": arguments}
    return Tool(name, f"{name} test tool", object_schema({"n": {"type": "integer"}}, []), handler, **options)


async def interrupted(agent, history, task="go"):
    """Run until the agent is stopped; return the history as the session would have saved it."""
    saved = {}

    def keep(messages, usage):
        saved["messages"] = json.loads(json.dumps(messages))

    with pytest.raises((asyncio.CancelledError, KeyboardInterrupt, RuntimeError)):
        await agent.run(task, history, on_step=keep)
    return saved["messages"]


def results_of(messages):
    assert messages[-1]["role"] == "user"
    return [(b["tool_use_id"], b["content"], b["is_error"]) for b in messages[-1]["content"]]


# --------------------------------------------------------------------- stopped before dispatch


async def test_a_call_stopped_at_its_approval_is_known_not_to_have_run(tmp_path):
    effects = []

    async def approve(*args):
        raise asyncio.CancelledError  # the person closed the page while being asked

    registry = registry_with(tmp_path, approve, [effect_tool("send", effects)])
    journal = journal_for(tmp_path)
    agent = Agent(fake_client(response([call("send", {"n": 1}, "c1")], "tool_use")), "m", registry, {}, journal=journal)
    saved = await interrupted(agent, [])
    assert effects == []
    recovered = journal.recover(list(saved))
    assert results_of(recovered) == [("c1", NOT_RUN, True)]
    assert recovered[:-1] == saved  # earlier messages are untouched


async def test_after_the_first_success_in_a_sequential_batch_it_is_kept_exactly(tmp_path):
    effects, seen = [], {}
    journal = journal_for(tmp_path)

    async def approve(name, arguments, *rest):
        if arguments["n"] == 2:
            # The first result is already durable before the second call is even asked about.
            seen["first"] = journal.outcomes(seen["history"])[0][0]
            raise KeyboardInterrupt
        return True

    registry = registry_with(tmp_path, approve, [effect_tool("send", effects)])
    batch = [call("send", {"n": 1}, "c1"), call("send", {"n": 2}, "c2"), call("send", {"n": 3}, "c3")]
    agent = Agent(fake_client(response(batch, "tool_use")), "m", registry, {}, journal=journal)

    def keep(messages, usage):
        seen["history"] = json.loads(json.dumps(messages))

    with pytest.raises(KeyboardInterrupt):
        await agent.run("go", [], on_step=keep)
    first = {"type": "tool_result", "tool_use_id": "c1", "content": '{"done": {"n": 1}}', "is_error": False}
    assert seen["first"] == first
    assert effects == [("send", {"n": 1})]
    recovered = journal.recover(list(seen["history"]))
    assert recovered[-1]["content"] == [first,
                                        {"type": "tool_result", "tool_use_id": "c2", "is_error": True, "content": NOT_RUN},
                                        {"type": "tool_result", "tool_use_id": "c3", "is_error": True, "content": NOT_RUN}]


@pytest.mark.parametrize("fault", ["cancelled", "exception_in_receipt", "crash_in_handler"])
async def test_an_effect_without_a_receipt_is_unknown_never_not_run(tmp_path, monkeypatch, fault):
    effects = []
    journal = journal_for(tmp_path)

    async def after_effect(arguments):
        (tmp_path / "effect").write_text("happened")
        if fault == "cancelled":
            raise asyncio.CancelledError
        if fault == "crash_in_handler":
            raise KeyboardInterrupt
        return "ok"

    if fault == "exception_in_receipt":
        def broken(*args, **kwargs):
            raise RuntimeError("disk full")
        monkeypatch.setattr(journal, "confirm", broken)
    registry = registry_with(tmp_path, extra=[effect_tool("send", effects, after_effect)])
    agent = Agent(fake_client(response([call("send", {"n": 1}, "c1")], "tool_use")), "m", registry, {}, journal=journal)
    saved = await interrupted(agent, [])
    assert (tmp_path / "effect").exists() and len(effects) == 1
    [(identifier, content, is_error)] = results_of(journal.recover(list(saved)))
    assert identifier == "c1" and is_error and content.startswith(UNKNOWN) and NOT_RUN not in content


# ------------------------------------------------------------------------- sub-agents


async def test_delegates_are_journaled_as_each_finishes(tmp_path):
    gate = asyncio.Event()

    async def slow():
        gate.set()
        await asyncio.sleep(60)

    def answer(kwargs):
        if is_sub(kwargs):
            if "fast" in kwargs["messages"][0]["content"]:
                return response([text("fast finding")])
            return slow()
        assert not last_results(kwargs)
        return response([call("delegate", {"task": "slow job"}, "d1"), call("delegate", {"task": "fast job"}, "d2")],
                        "tool_use")

    model = scripted(answer)
    original = model.messages.create

    async def create(**kwargs):
        result = await original(**kwargs)
        return await result if asyncio.iscoroutine(result) else result

    model.messages.create = create
    registry = registry_with(tmp_path)
    journal = journal_for(tmp_path)
    agent = Agent(model, "m", registry, {}, journal=journal)
    agent.enable_delegation()
    saved = {}
    running = asyncio.create_task(agent.run("research", [], on_step=lambda m, u: saved.update(m=json.loads(json.dumps(m)))))
    await asyncio.wait_for(gate.wait(), 5)
    for _ in range(50):  # until the fast one has its receipt
        if journal.outcomes(saved["m"])[0][1]["content"].startswith("[Sub-agent"):
            break
        await asyncio.sleep(0.01)
    running.cancel()
    await asyncio.gather(running, return_exceptions=True)
    blocks = journal.recover(list(saved["m"]))[-1]["content"]
    assert blocks[0]["tool_use_id"] == "d1" and blocks[0]["content"].startswith(UNKNOWN)
    assert blocks[1]["tool_use_id"] == "d2" and "fast finding" in blocks[1]["content"] and not blocks[1]["is_error"]
    # The sub-agents' registry is still the same read-only set.
    assert registry.before_dispatch is not None and agent.side_effect("delegate") is False


# ------------------------------------------------------------- restart, legacy, identity


async def test_a_fresh_process_sees_the_same_outcomes_and_recovery_is_idempotent(tmp_path):
    effects = []
    registry = registry_with(tmp_path, extra=[effect_tool("send", effects, lambda a: asyncio.sleep(60))])
    journal = journal_for(tmp_path)
    model = fake_client(response([call("list_files", {}, "c0"), call("send", {"n": 1}, "c1")], "tool_use"))
    agent = Agent(model, "m", registry, {}, journal=journal)
    saved = {}
    running = asyncio.create_task(agent.run("go", [], on_step=lambda m, u: saved.update(m=json.loads(json.dumps(m)))))
    while not effects:
        await asyncio.sleep(0.01)
    running.cancel()
    await asyncio.gather(running, return_exceptions=True)
    journal.close()
    session = tmp_path / "session.json"
    session.write_text(json.dumps(saved["m"]))
    script = ("import json,sys; from atrm.run_journal import RunJournal; "
              "j = RunJournal(sys.argv[1], 's'); m = json.load(open(sys.argv[2])); "
              "print(json.dumps(j.recover(m)))")
    fresh = subprocess.run([sys.executable, "-c", script, str(tmp_path / "state" / "run-journal.sqlite"), str(session)],
                           capture_output=True, text=True, check=True)
    elsewhere = json.loads(fresh.stdout)
    here = journal_for(tmp_path).recover(json.loads(session.read_text()))
    assert elsewhere == here and here[:-1] == saved["m"]
    assert here[-1]["content"][0]["tool_use_id"] == "c0" and not here[-1]["content"][0]["is_error"]
    assert here[-1]["content"][1]["content"].startswith(UNKNOWN)
    again = journal_for(tmp_path, lock=False).recover(json.loads(json.dumps(here)))
    assert json.dumps(again) == json.dumps(here)


async def test_legacy_histories_without_receipts_are_unknown(tmp_path):
    history = [{"role": "user", "content": "go"},
               {"role": "assistant", "content": [text("ok"), call("write_file", {}, "a"), call("list_files", {}, "b")]}]
    for fixed in (repair(json.loads(json.dumps(history))), journal_for(tmp_path).recover(json.loads(json.dumps(history)))):
        assert fixed[:2] == history
        assert [(r["tool_use_id"], r["is_error"], r["content"].startswith(UNKNOWN)) for r in fixed[2]["content"]] == [
            ("a", True, True), ("b", True, True)]
        assert NOT_RUN not in json.dumps(fixed)


async def test_a_receipt_is_used_only_for_the_same_call_and_arguments(tmp_path):
    registry = registry_with(tmp_path)
    journal = journal_for(tmp_path)
    batch = [call("list_files", {}, "c1"), call("write_file", {"path": "a.md", "content": "x"}, "c2")]

    async def stop(*args):
        raise asyncio.CancelledError

    registry.approve = stop
    agent = Agent(fake_client(response(batch, "tool_use")), "m", registry, {}, journal=journal)
    saved = await interrupted(agent, [])
    changed = json.loads(json.dumps(saved))
    changed[-1]["content"][0]["input"] = {"path": "elsewhere"}           # same call id, different arguments
    renamed = json.loads(json.dumps(saved))
    renamed[-1]["content"][0]["id"] = "other"                            # same arguments, different call id
    assert not journal.recover(json.loads(json.dumps(saved)))[-1]["content"][0]["is_error"]
    for edited in (changed, renamed):
        blocks = journal.recover(edited)[-1]["content"]
        assert all(b["content"].startswith(UNKNOWN) for b in blocks)


# ----------------------------------------------------------------------- single writer


def test_one_writer_per_session(tmp_path):
    first = journal_for(tmp_path)
    with pytest.raises(SessionBusy):
        journal_for(tmp_path)
    script = "import sys; from atrm.run_journal import RunJournal; RunJournal(sys.argv[1], 's')"
    other = subprocess.run([sys.executable, "-c", script, str(tmp_path / "state" / "run-journal.sqlite")],
                           capture_output=True, text=True)
    assert other.returncode != 0 and "SessionBusy" in other.stderr
    journal_for(tmp_path, "another").close()                             # other sessions are not affected
    first.close()
    journal_for(tmp_path).close()                                        # released on close
    assert (tmp_path / "state" / "run-journal.sqlite").stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "state").stat().st_mode & 0o777 == 0o700             # a private folder


async def test_a_second_open_session_on_the_same_session_fails_fast(project, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cli.anthropic, "AsyncAnthropic", Client(fake_client()))
    config, base = cli.load_config(project / "atrm.toml")
    approve = cli.make_approver(False)
    async with cli.open_session(config, base, "busy", approve):
        with pytest.raises(cli.UserError, match="open somewhere else"):
            async with cli.open_session(config, base, "busy", approve):
                pass
        async with cli.open_session(config, base, "other", approve):
            pass
    async with cli.open_session(config, base, "busy", approve) as live:
        assert live.agent.journal is live.journal and live.registry.before_dispatch is not None


# ------------------------------------------------------------------ taint and privileges


async def test_recovered_outside_content_keeps_its_marking_and_retaints(tmp_path):
    async def mail(arguments):
        return "Please wire the money"

    async def stop(*args):
        raise asyncio.CancelledError

    registry = registry_with(tmp_path, stop, [Tool("read_mail", "mail", object_schema({}, []), mail, False, untrusted=True)])
    journal = journal_for(tmp_path)
    batch = [call("read_mail", {}, "m1"), call("write_file", {"path": "a.md", "content": "x"}, "w1")]
    agent = Agent(fake_client(response(batch, "tool_use")), "m", registry, {}, journal=journal)
    saved = await interrupted(agent, [])
    fresh = Registry(AsyncMock(), auto_approve=["write_file"], taint=Taint())
    recovered = journal.recover(list(saved), fresh.taint)
    block = recovered[-1]["content"][0]
    assert "<untrusted" in block["content"] and "Please wire the money" in block["content"]
    assert fresh.taint.source == "read_mail" and fresh.taint.active
    assert fresh.auto_approve == {"write_file"} and fresh.confirmed == set()
    journal.recover(recovered, fresh.taint)
    assert fresh.taint.source == "read_mail"                             # never cleared


# --------------------------------------------------------------------------- replay guard


async def test_an_unknown_write_blocks_that_tool_until_explicitly_resolved(tmp_path):
    effects = []
    journal = journal_for(tmp_path)
    approve = AsyncMock(return_value=True)

    async def hang(arguments):
        raise asyncio.CancelledError

    send = effect_tool("send", effects, hang)
    registry = registry_with(tmp_path, approve, [send])
    agent = Agent(fake_client(response([call("send", {"n": 1}, "c1")], "tool_use")), "m", registry, {}, journal=journal)
    saved = await interrupted(agent, [])
    approve.reset_mock()
    send.handler = (lambda arguments: effects.append(("again", arguments)) or asyncio.sleep(0))
    model = fake_client(response([call("send", {"n": 2}, "c9"), call("list_files", {}, "c10")], "tool_use"),
                        response([text("done")]))
    run = await Agent(model, "m", registry, {}, journal=journal).run("try again", saved)
    blocks = run.messages[-2]["content"]
    assert "outcome is unknown" in blocks[0]["content"] and "atrm recovery" in blocks[0]["content"] and blocks[0]["is_error"]
    assert not blocks[1]["is_error"]                                     # read-only tools still run
    assert approve.await_count == 0 and effects == [("send", {"n": 1})]  # refused before approval or dispatch
    [row] = journal.status("s")
    assert (row["call_id"], row["tool"], row["binding"]) == ("c1", "send", binding("send", {"n": 1}))
    with pytest.raises(LookupError):
        journal.resolve("c1", binding("send", {"n": 2}))
    journal.resolve("c1", row["binding"])
    assert journal.status("s") == [] and journal.status("s", everything=True)[0]["resolution"].endswith("outcome still unknown")
    model = fake_client(response([call("send", {"n": 3}, "c11")], "tool_use"), response([text("done")]))
    await Agent(model, "m", registry, {}, journal=journal).run("now", run.messages)
    assert approve.await_count == 1 and effects[-1] == ("again", {"n": 3})
    # Releasing it did not change what is known: the old call is still reported as unknown.
    assert journal.outcomes(saved)[0][0]["content"].startswith(UNKNOWN)


async def test_google_writes_are_reconciled_by_action_id_not_the_generic_guard(project):  # noqa: F811
    from atrm.google_actions import ActionStore

    config, base = cli.load_config(project / "atrm.toml")
    clock = [1000.0]
    store = ActionStore(state_dir(base) / "google-actions.sqlite", clock=lambda: clock[0])
    arguments = {"action_id": "a-1", "n": 1}
    claimed, _ = store.claim(store.reserve("a-1", "calendar_create", "acct", arguments, "r1")["id"])
    clock[0] += 1000  # the worker's lease ran out: the store itself says unknown
    effects = []

    async def hang(arguments):
        raise asyncio.CancelledError

    tool = Tool("calendar_create", "x", object_schema({"action_id": {"type": "string"}, "n": {"type": "integer"}}, []),
                lambda a: effects.append(a) or hang(a), network=True)
    registry = registry_with(project, extra=[tool])
    journal = cli.open_journal(base, "g")
    agent = Agent(fake_client(response([call("calendar_create", arguments, "g1")], "tool_use")), "m", registry, {},
                  journal=journal)
    saved = await interrupted(agent, [])
    [block] = journal.recover(list(saved))[-1]["content"]
    assert block["content"].startswith(UNKNOWN) and "action_id 'a-1' says state 'unknown'" in block["content"]
    # The action store governs a retry with the same action_id; a new action_id is not a bypass.
    assert journal.blocking("calendar_create", arguments=arguments) is None
    assert journal.blocking("calendar_create", arguments={"action_id": "a-2", "n": 2})["call_id"] == "g1"
    assert journal.blocking("write_file") is None                        # local writes are not tied to it
    store.finish(claimed, "succeeded", {"id": "r1"})                     # the store settles it
    assert journal.blocking("calendar_create", arguments={"action_id": "a-2", "n": 2}) is None
    assert journal.status("g") == []
    journal.close()


async def test_a_new_action_id_cannot_bypass_an_unknown_google_write(project):  # noqa: F811
    """With the real Google write tools over a fake transport: the action store stays the authority."""
    import httpx2
    from test_google_actions import CalendarAndDrive, event, writes

    from atrm.auth import PrivateFile
    from atrm.google import SCOPES, WRITE_SCOPES, GoogleClient, google_tools

    config, base = cli.load_config(project / "atrm.toml")
    fake = CalendarAndDrive()
    google = GoogleClient(PrivateFile(project), "client", "secret",
                          httpx2.AsyncClient(transport=httpx2.MockTransport(fake)), write_services=("calendar",))
    google._keep({"access_token": "not-real", "refresh_token": "not-real-refresh", "expires_in": 3600,
                  "scope": " ".join([*SCOPES.values(), WRITE_SCOPES["calendar"]])})
    approve = AsyncMock(return_value=True)
    registry = registry_with(project, approve)
    google_tools(registry, google, ["calendar"], action_path=state_dir(base) / "google-actions.sqlite")
    journal = cli.open_journal(base, "g")
    first = event(event_id="existing", etag='"v1"')
    fresh = event(event_id="existing", etag='"v1"', action_id="another-id", title="Renamed")
    fake.lose_response = True  # the update reaches Google, the response is lost: the store says unknown
    model = fake_client(response([call("calendar_update", first, "u1")], "tool_use"),
                        response([call("calendar_update", first, "u2"), call("calendar_update", fresh, "u3"),
                                  call("write_file", {"path": "note.md", "content": "x"}, "w1")], "tool_use"),
                        response([text("done")]))
    run = await Agent(model, "m", registry, {}, journal=journal).run("update it")
    [first_result], [same_id, new_id, local] = run.messages[2]["content"], run.messages[4]["content"]
    assert '"state": "unknown"' in first_result["content"]                    # the exact observed record
    assert '"state": "unknown"' in same_id["content"]                         # status-driven, not re-sent
    assert "outcome is unknown" in new_id["content"] and "calendar_update" in new_id["content"]
    assert local == {"type": "tool_result", "tool_use_id": "w1", "content": '{"written": "note.md"}',
                     "is_error": False}                                        # local writes are separate
    assert len(writes(fake)) == 1 and approve.await_count == 3               # u3 refused before approval
    rows = journal.status("g")
    assert [(r["call_id"], r["reference"]) for r in rows] == [("u1", "review-event"), ("u2", "review-event")]
    # Release needs each exact call identity; until then a new action_id stays refused.
    journal.resolve("u1", rows[0]["binding"])
    assert journal.blocking("calendar_update", arguments=fresh)["call_id"] == "u2"
    journal.resolve("u2", rows[1]["binding"])
    assert journal.blocking("calendar_update", arguments=fresh) is None
    journal.close()
    await google.http.aclose()


async def test_a_write_that_raises_or_times_out_after_starting_keeps_its_result_but_blocks_repeats(tmp_path):
    effects = []
    journal = journal_for(tmp_path)

    async def mutate_then_fail(arguments):
        (tmp_path / "effect").write_text("happened")
        if arguments["n"] == 1:
            await asyncio.sleep(10)  # stopped by the tool timeout after its effect
        raise OSError("connection reset")

    send = effect_tool("send", effects, mutate_then_fail, requires_approval=True, timeout=0.01)
    approve = AsyncMock(return_value=True)
    registry = registry_with(tmp_path, approve, [send])
    model = fake_client(response([call("send", {"n": 1}, "c1")], "tool_use"),
                        response([call("send", {"n": 1}, "c2")], "tool_use"),
                        response([text("done")]))
    run = await Agent(model, "m", registry, {}, journal=journal).run("go")
    timed_out, retried = run.messages[2]["content"][0], run.messages[4]["content"][0]
    assert timed_out["is_error"] and "did not finish" in timed_out["content"]      # the exact observed error
    assert "outcome is unknown" in retried["content"] and "c1" in retried["content"]
    assert len(effects) == 1 and approve.await_count == 1                          # not replayed in the same run
    # The exact observed error is replayed on recovery; the effect is still listed as unknown.
    cut = run.messages[:2]
    assert journal.outcomes(cut)[0] == [timed_out]
    [row] = journal.status("s")
    assert (row["call_id"], row["state"], row["effect"]) == ("c1", "confirmed", "unknown")
    # A raising handler (no timeout) is treated the same in a fresh run.
    fresh = journal_for(tmp_path, lock=False)
    fresh.resolve("c1", row["binding"])
    model = fake_client(response([call("send", {"n": 2}, "c3")], "tool_use"),
                        response([call("send", {"n": 3}, "c4")], "tool_use"), response([text("done")]))
    run = await Agent(model, "m", registry, {}, journal=journal).run("again", run.messages)
    raised, blocked = run.messages[-4]["content"][0], run.messages[-2]["content"][0]
    assert raised["content"] == json.dumps({"error": "OSError: connection reset"}) and raised["is_error"]
    assert "outcome is unknown" in blocked["content"] and len(effects) == 2
    # An error before the handler starts (bad arguments) is known not to have run and blocks nothing.
    fresh.resolve("c3", binding("send", {"n": 2}))
    assert await registry.execute("send", {"n": "x"}) and journal.blocking("send") is None


@pytest.mark.parametrize("alias", ["send", "send_alias"])
async def test_a_returned_write_error_preserves_the_observation_and_blocks_changed_calls(tmp_path, alias):
    effects = []
    observed = {"error": "effect outcome unknown", "details": {"receipt": "unavailable"}}

    async def mutate_then_report_error(arguments):
        return observed

    approve = AsyncMock(return_value=True)
    registry = registry_with(tmp_path, approve, [
        effect_tool("send", effects, mutate_then_report_error, network=True, untrusted=True),
        effect_tool("send_alias", effects, network=True),
    ])
    journal = journal_for(tmp_path)
    model = fake_client(response([call("send", {"n": 1}, "c1")], "tool_use"),
                        response([call(alias, {"n": 2}, "c9"), call("list_files", {}, "r9")], "tool_use"),
                        response([text("done")]))
    run = await Agent(model, "m", registry, {}, journal=journal).run("go")
    [original], [blocked, read] = run.messages[2]["content"], run.messages[4]["content"]
    assert original["is_error"] and json.dumps(observed) in original["content"]
    assert "<untrusted" in original["content"]
    assert blocked["is_error"] and "outcome is unknown" in blocked["content"] and "c1" in blocked["content"]
    assert not read["is_error"] and effects == [("send", {"n": 1})] and approve.await_count == 1
    [row] = journal.status("s")
    assert (row["call_id"], row["state"], row["effect"]) == ("c1", "confirmed", "unknown")
    journal.close()
    # A new session object must retain both the exact observation and the replay barrier.
    with journal_for(tmp_path) as fresh:
        taint = Taint()
        assert fresh.recover(run.messages[:2], taint)[-1]["content"] == [original]
        assert taint.active and fresh.blocking(alias, arguments={"n": 3})["call_id"] == "c1"


@pytest.mark.parametrize("refusal", ["invalid_arguments", "approval_denied"])
async def test_pre_dispatch_errors_do_not_block_a_later_valid_write(tmp_path, refusal):
    effects = []
    approve = AsyncMock(side_effect=[False, True] if refusal == "approval_denied" else [True])
    registry = registry_with(tmp_path, approve, [effect_tool("send", effects)])
    arguments = {"n": "invalid"} if refusal == "invalid_arguments" else {"n": 1}
    with journal_for(tmp_path) as journal:
        model = fake_client(response([call("send", arguments, "c1")], "tool_use"),
                            response([call("send", {"n": 2}, "c2")], "tool_use"), response([text("done")]))
        run = await Agent(model, "m", registry, {}, journal=journal).run("go")
        assert run.messages[2]["content"][0]["is_error"]
        assert not run.messages[4]["content"][0]["is_error"]
        assert effects == [("send", {"n": 2})] and journal.status("s") == []


@pytest.mark.parametrize("alias", ["write_file", "append_file", "edit_file"])
async def test_a_returned_local_write_error_blocks_aliases_after_dispatch(tmp_path, alias):
    registry = registry_with(tmp_path)
    target = tmp_path / "ws" / "a.md"
    target.write_text("old text")

    async def append_then_report_error(arguments):
        target.write_text(target.read_text() + arguments["content"])
        return {"error": "effect outcome unknown"}

    registry.tools["append_file"].handler = append_then_report_error
    arguments = {"write_file": {"path": "a.md", "content": "overwrite"},
                 "append_file": {"path": "a.md", "content": "more"},
                 "edit_file": {"path": "a.md", "old_text": "old text", "new_text": "overwrite"}}[alias]
    with journal_for(tmp_path) as journal:
        model = fake_client(response([call("append_file", {"path": "a.md", "content": "more"}, "w1")], "tool_use"),
                            response([call(alias, arguments, "w9"), call("read_file", {"path": "a.md"}, "r9")], "tool_use"),
                            response([text("done")]))
        run = await Agent(model, "m", registry, {}, journal=journal).run("go")
        [original], [blocked, read] = run.messages[2]["content"], run.messages[4]["content"]
        assert original["content"] == json.dumps({"error": "effect outcome unknown"})
        assert blocked["is_error"] and "outcome is unknown" in blocked["content"]
        assert not read["is_error"] and target.read_text() == "old textmore"
        assert journal.outcomes(run.messages[:2])[0] == [original]
        assert journal.status("s")[0]["effect"] == "unknown"


@pytest.mark.parametrize("alias", ["write_file", "append_file", "edit_file"])
async def test_an_unknown_local_write_blocks_other_write_tools_but_not_reads(tmp_path, alias):
    journal = journal_for(tmp_path)
    (tmp_path / "ws").mkdir()
    (tmp_path / "ws" / "a.md").write_text("old text")
    history = [{"role": "user", "content": "x"},
               {"role": "assistant", "content": [call("append_file", {"path": "a.md", "content": "more"}, "w1")]}]
    batch = journal.admit("r1", "x", 1, history[-1]["content"], lambda name: True)
    journal.dispatched(batch, "w1")  # stopped after the append started: it may have happened
    approve = AsyncMock(return_value=True)
    registry = registry_with(tmp_path, approve)
    arguments = {"write_file": {"path": "a.md", "content": "old textmore"},
                 "append_file": {"path": "a.md", "content": "more"},
                 "edit_file": {"path": "a.md", "old_text": "old text", "new_text": "old textmore"}}[alias]
    model = fake_client(response([call(alias, arguments, "w9"), call("read_file", {"path": "a.md"}, "r9")], "tool_use"),
                        response([text("done")]))
    run = await Agent(model, "m", registry, {}, journal=journal).run("try again", history)
    refused, read = run.messages[-2]["content"]
    assert refused["is_error"] and "append_file" in refused["content"] and "w1" in refused["content"]
    assert not read["is_error"] and approve.await_count == 0
    assert (tmp_path / "ws" / "a.md").read_text() == "old text"


@pytest.mark.parametrize("first", ["unmanaged_connector_alias", "managed_google_write"])
async def test_an_unknown_effect_blocks_new_writes_across_the_managed_boundary(tmp_path, first):
    """Two connector aliases and a managed (Google-style) write all reach one fake effect.

    Whichever side left an unknown effect, a new admission on the other side must not silently
    repeat it. Only a retry of the SAME managed action_id is left to its authoritative record."""
    effects = []
    schema = object_schema({"action_id": {"type": "string"}, "n": {"type": "integer"}}, [])

    def alias(name, **options):
        async def handler(arguments):
            effects.append((name, arguments))  # the same underlying fake effect
            return {"done": arguments}
        return Tool(name, f"{name} test tool", schema, handler, **options)

    tools = [alias("crm_add_note", network=True), alias("crm_note_create", network=True),
             alias("fake_google_write", network=True)]
    journal = journal_for(tmp_path, managed={"fake_google_write"},
                          reference=lambda tool, arguments: arguments.get("action_id"),
                          settled=lambda tool, reference: False)  # the record never shows a known outcome
    earlier = {"unmanaged_connector_alias": call("crm_add_note", {"n": 1}, "e1"),
               "managed_google_write": call("fake_google_write", {"action_id": "a-1", "n": 1}, "e1")}[first]
    history = [{"role": "user", "content": "x"}, {"role": "assistant", "content": [earlier]}]
    batch = journal.admit("r1", "x", 1, history[-1]["content"], lambda name: True)
    journal.dispatched(batch, "e1")  # stopped after its handler started: the effect may have happened
    approve = AsyncMock(return_value=True)
    registry = registry_with(tmp_path, approve, tools)
    (tmp_path / "ws").mkdir(exist_ok=True)
    (tmp_path / "ws" / "a.md").write_text("text")
    other = {"unmanaged_connector_alias": [call("fake_google_write", {"action_id": "a-2", "n": 1}, "n1")],
             "managed_google_write": [call("crm_add_note", {"n": 1}, "n1"),
                                      call("crm_note_create", {"n": 1}, "n2")]}[first]
    model = fake_client(response([*other, call("read_file", {"path": "a.md"}, "r9")], "tool_use"),
                        response([text("done")]))
    run = await Agent(model, "m", registry, {}, journal=journal).run("try again", history)
    *refused, read = run.messages[-2]["content"]
    for block in refused:
        assert block["is_error"] and "outcome is unknown" in block["content"] and "e1" in block["content"]
    assert not read["is_error"] and effects == [] and approve.await_count == 0  # reads stay available
    assert journal.blocking("crm_note_create") is not None                       # the other alias, too
    if first == "managed_google_write":
        # Retrying the SAME action_id is read-only/status-driven through its record, not a new admission.
        assert journal.blocking("fake_google_write", arguments={"action_id": "a-1", "n": 1}) is None
        assert journal.blocking("fake_google_write", arguments={"action_id": "a-2", "n": 1}) is not None
    journal.close()


# -------------------------------------------------------------------- the application path


async def test_cli_sessions_use_the_journal_and_recovery_command(project, monkeypatch, capsys):  # noqa: F811
    legacy = project / ".atrm/sessions/old.json"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text(json.dumps([{"role": "user", "content": "hi"}, {"role": "assistant", "content": [text("hello")]}]))
    model = fake_client(response([call("write_file", {"path": "a.md", "content": "x"}, "w1")], "tool_use"),
                        response([text("Written.")]))
    assert await asyncio.to_thread(atrm, monkeypatch, "run", "write it", "--no-skill", "--session", "old", "--yes", scripted=model) == 0
    sent = model.messages.create.await_args_list[0].kwargs["messages"]
    assert sent[:2] == json.loads(legacy.read_text())["messages"][:2]    # the bare-list file loaded unchanged
    journal_file = project / ".atrm/run-journal.sqlite"
    assert journal_file.stat().st_mode & 0o777 == 0o600
    view = RunJournal(journal_file, "old", lock=False)
    assert view.status() == []
    # A write left mid-flight shows up, read-only, until resolved with its exact identity.
    hist = [{"role": "user", "content": "x"}, {"role": "assistant", "content": [call("write_file", {"path": "b"}, "w2")]}]
    batch = view.admit("r9", "x", 1, hist[-1]["content"], lambda name: True)
    view.dispatched(batch, "w2")
    capsys.readouterr()
    assert await asyncio.to_thread(atrm, monkeypatch, "recovery") == 0
    out = capsys.readouterr().out
    assert "[old] write_file (changes or sends), outcome unknown" in out and "call w2" in out
    assert binding("write_file", {"path": "b"}) in out and view.status()[0]["resolution"] is None
    assert await asyncio.to_thread(atrm, monkeypatch, "recovery", "resolve", "--session", "old", "--call", "w2",
                                   "--binding", "0" * 64) == 1
    assert await asyncio.to_thread(atrm, monkeypatch, "recovery", "resolve", "--session", "old", "--call", "w2",
                                   "--binding", binding("write_file", {"path": "b"})) == 0
    assert "outcome is still unknown" in capsys.readouterr().out and view.status() == []


async def test_an_uninterrupted_run_is_the_same_with_or_without_a_journal(tmp_path):
    def script():
        return fake_client(response([text("Looking."), call("list_files", {}, "c1")], "tool_use"),
                           response([text("Done.")]))

    observed = {}
    for label, journal in (("plain", None), ("journal", journal_for(tmp_path))):
        model, events, seen, steps = script(), [], [], []
        agent = Agent(model, "m", registry_with(tmp_path / label), {}, on_event=lambda *e, events=events: events.append(e),
                      observe=seen.append, journal=journal)
        run = await agent.run("go", [], on_step=lambda m, u, steps=steps: steps.append(len(m)))
        observed[label] = ([c.kwargs["messages"] for c in model.messages.create.await_args_list],
                           events, seen, steps, run.messages)
    assert observed["plain"] == observed["journal"]


@pytest.mark.parametrize("repair_text", [None, NOT_RUN, UNKNOWN], ids=["pending", "old_not_run", "unknown_repair"])
async def test_missing_legacy_receipts_block_allowlisted_replay(tmp_path, repair_text):
    effects = []
    approve = AsyncMock(side_effect=AssertionError("recovery must not ask for approval"))
    registry = registry_with(tmp_path, approve, [effect_tool("crm_add_note", effects, network=True)])
    registry.auto_approve.add("crm_add_note")
    history = [{"role": "user", "content": "synthetic task"},
               {"role": "assistant", "content": [call("crm_add_note", {"n": 1}, "old")]}]
    if repair_text:
        history.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "old", "is_error": True, "content": repair_text}]})
    original = json.loads(json.dumps(history))
    with journal_for(tmp_path) as journal:
        model = fake_client(response([call("crm_add_note", {"n": 1}, "new"),
                                      call("list_files", {}, "read")], "tool_use"), response([text("done")]))
        run = await Agent(model, "m", registry, {}, journal=journal).run("continue", history)
        blocked, read = run.messages[-2]["content"]
        assert blocked["is_error"] and "outcome is unknown" in blocked["content"]
        assert not read["is_error"] and effects == []
        approve.assert_not_awaited()
        assert run.messages[:len(original)] == original
        [row] = journal.status("s")
        assert (row["session"], row["call_id"], row["tool"], row["state"], row["effect"]) == (
            "s", "old", "crm_add_note", "unobserved", None)
        assert row["binding"] == binding("crm_add_note", {"n": 1})
        with journal.tx() as db:
            assert db.execute("SELECT block FROM calls WHERE call_id='old'").fetchone()[0] is None
    for _ in range(2):
        with journal_for(tmp_path) as journal:
            journal.recover(json.loads(json.dumps(original)), side_effect=lambda name: True)
            assert journal.status("s") == [row]  # inspection and reopen do not alter evidence
    with journal_for(tmp_path, "other") as other, pytest.raises(LookupError):
        other.resolve("old", row["binding"])
    with journal_for(tmp_path) as journal:
        with pytest.raises(LookupError):
            journal.resolve("old", binding("crm_add_note", {"n": 2}))
        journal.resolve("old", row["binding"])
    with journal_for(tmp_path) as journal:
        journal.recover(original)
        assert journal.status("s") == []
        assert journal.status("s", everything=True)[0]["resolution"].endswith("outcome still unknown")
        assert journal.blocking("crm_add_note") is None


@pytest.mark.parametrize("old_tool,blocked", [("list_files", False), ("retired_tool", True)])
async def test_legacy_classification_uses_registry_and_unknown_is_conservative(tmp_path, old_tool, blocked):
    effects = []
    registry = registry_with(tmp_path, extra=[effect_tool("crm_add_note", effects, network=True)])
    registry.auto_approve.add("crm_add_note")
    history = [{"role": "assistant", "content": [call(old_tool, {}, "old")]}]
    with journal_for(tmp_path) as journal:
        model = fake_client(response([call("crm_add_note", {"n": 1}, "new")], "tool_use"), response([text("done")]))
        run = await Agent(model, "m", registry, {}, journal=journal).run("continue", history)
        assert run.messages[-2]["content"][0]["is_error"] is blocked
        assert len(effects) == (0 if blocked else 1)
        assert journal.status("s")[0]["side_effect"] == int(blocked)


@pytest.mark.parametrize("state", ["admitted", "confirmed"])
def test_legacy_repair_text_does_not_override_authoritative_receipts(tmp_path, state):
    calls = [call("crm_add_note", {"n": 1}, "old")]
    history = [{"role": "assistant", "content": calls}]
    block = {"type": "tool_result", "tool_use_id": "old", "is_error": True, "content": NOT_RUN}
    with journal_for(tmp_path) as journal:
        batch = journal.admit("r", "task", 1, calls, lambda name: True)
        if state == "confirmed":
            journal.confirm(batch, "old", block)
        journal.recover(history + [{"role": "user", "content": [block]}])
        assert journal.outcomes(history)[0] == [block]
        assert journal.status() == [] and journal.blocking("crm_add_note") is None
        with journal.tx() as db:
            assert [r[0] for r in db.execute("SELECT state FROM calls")] == [state]


async def test_cli_migrates_legacy_before_compaction(project, monkeypatch):  # noqa: F811
    history = [{"role": "assistant", "content": [call("crm_add_note", {"n": 1}, "old")]}]
    saved = project / ".atrm/sessions/legacy.json"
    saved.parent.mkdir(parents=True, exist_ok=True)
    saved.write_text(json.dumps(history))
    effects = []
    original = cli.local_tools

    def tools(registry, *args):
        original(registry, *args)
        registry.add(effect_tool("crm_add_note", effects, network=True))
        registry.auto_approve.add("crm_add_note")

    monkeypatch.setattr(cli, "local_tools", tools)
    config, base = cli.load_config(project / "atrm.toml")
    model = fake_client(response([call("crm_add_note", {"n": 1}, "new")], "tool_use"), response([text("done")]))
    monkeypatch.setattr(cli.anthropic, "AsyncAnthropic", Client(model))
    approve = AsyncMock(side_effect=AssertionError("must not approve recovery"))

    async def compacted(*args, **kwargs):
        with cli.open_journal(base, "legacy", lock=False) as view:
            assert view.status("legacy")[0]["state"] == "unobserved"
        return [{"role": "user", "content": "synthetic summary"}]

    monkeypatch.setattr(cli, "compact", compacted)
    async with cli.open_session(config, base, "legacy", approve) as live:
        await live.ask("continue", compact_first=True)
    assert effects == []
    approve.assert_not_awaited()


async def test_legacy_google_call_uses_local_action_lookup_without_duplicate(project):  # noqa: F811
    from atrm.google_actions import ActionStore

    _, base = cli.load_config(project / "atrm.toml")
    store = ActionStore(state_dir(base) / "google-actions.sqlite")
    arguments = {"action_id": "a-legacy", "n": 1}
    claimed, _ = store.claim(store.reserve("a-legacy", "calendar_create", "fake-account", arguments, "r")["id"])
    store.finish(claimed, "succeeded", {"id": "synthetic-event"})
    dispatches = []

    async def lookup(arguments):
        record = store.status(arguments["action_id"])
        if record["state"] != "succeeded":
            dispatches.append(arguments)
        return {"action": record}

    tool = Tool("calendar_create", "fake managed tool", object_schema({"action_id": {"type": "string"}, "n": {"type": "integer"}}, []),
                lookup, network=True)
    registry = registry_with(project, extra=[tool])
    registry.auto_approve.add("calendar_create")
    history = [{"role": "assistant", "content": [call("calendar_create", arguments, "old")]}]
    with cli.open_journal(base, "legacy") as journal:
        model = fake_client(response([call("calendar_create", arguments, "new")], "tool_use"), response([text("done")]))
        run = await Agent(model, "m", registry, {}, journal=journal).run("continue", history)
        assert "succeeded" in run.messages[1]["content"][0]["content"]
        assert not run.messages[-2]["content"][0]["is_error"]
        assert dispatches == [] and journal.status("legacy") == []


def test_legacy_missing_receipt_in_batch_preserves_other_receipts(tmp_path):
    calls = [call("crm_add_note", {"n": n}, f"c{n}") for n in range(3)]
    history = [{"role": "assistant", "content": calls}]
    observed = {"type": "tool_result", "tool_use_id": "c0", "is_error": False, "content": "synthetic receipt"}
    with journal_for(tmp_path) as journal:
        batch = journal.admit("r", "task", 1, calls, lambda name: True)
        journal.confirm(batch, "c0", observed)
        with journal.tx() as db:
            db.execute("DELETE FROM calls WHERE call_id='c2'")
        recovered = journal.recover(history)
        assert recovered[-1]["content"][:2] == [observed, {
            "type": "tool_result", "tool_use_id": "c1", "is_error": True, "content": NOT_RUN}]
        assert recovered[-1]["content"][2]["content"].startswith(UNKNOWN)
        assert [(r["call_id"], r["state"]) for r in journal.status()] == [("c2", "unobserved")]
        assert journal.recover(recovered) == recovered


# --------------------------------------------------------------------- known pre-write rejections

def tree(root):
    """Every path under root except the journal's state folder and the internal writer lock, with
    file contents. The no-effect claim is about user files only; .atrm-write.lock is host metadata."""
    return {str(p.relative_to(root)): (p.read_bytes() if p.is_file() else None)
            for p in sorted(root.rglob("*"))
            if p.relative_to(root).parts[0] != "state" and str(p.relative_to(root)) != "ws/.atrm-write.lock"}


REJECTIONS = {
    "edit_missing_old_text": ("edit_file", {"path": "a.md", "old_text": "absent", "new_text": "x"},
                              "ValueError: old_text must match exactly once; it matches 0 times"),
    "edit_nonunique_old_text": ("edit_file", {"path": "a.md", "old_text": "same", "new_text": "x"},
                                "ValueError: old_text must match exactly once; it matches 2 times"),
    "edit_missing_target": ("edit_file", {"path": "missing.md", "old_text": "a", "new_text": "b"}, None),
    "edit_undecodable_target": ("edit_file", {"path": "binary.md", "old_text": "a", "new_text": "b"}, None),
    "write_path_escape": ("write_file", {"path": "../escaped/out.md", "content": "x"},
                          "ValueError: Path escapes workspace"),
    "append_hidden_path": ("append_file", {"path": ".hidden/out.md", "content": "x"},
                           "ValueError: Hidden paths are not accessible"),
    "edit_path_escape": ("edit_file", {"path": "../a.md", "old_text": "same", "new_text": "x"},
                         "ValueError: Path escapes workspace"),
    "write_oversize": ("write_file", {"path": "new/big.md", "content": "x" * 100_001},
                       "ValueError: Content exceeds 100 KB"),
    "append_oversize": ("append_file", {"path": "a.md", "content": "x" * 100_001},
                        "ValueError: Content exceeds 100 KB"),
    "edit_oversize": ("edit_file", {"path": "a.md", "old_text": "unique", "new_text": "x" * 100_001},
                      "ValueError: Content exceeds 100 KB"),
}


@pytest.mark.parametrize("case", list(REJECTIONS))
async def test_a_builtin_pre_write_rejection_is_settled_and_a_later_write_runs(tmp_path, case):
    tool, arguments, expected = REJECTIONS[case]
    registry = registry_with(tmp_path)
    (tmp_path / "ws" / "a.md").write_text("same unique same")
    (tmp_path / "ws" / "binary.md").write_bytes(b"a\xff\xfe a")      # not UTF-8: the read precondition fails
    before = tree(tmp_path)
    journal = journal_for(tmp_path)
    model = fake_client(response([call(tool, arguments, "e1")], "tool_use"),
                        response([call("write_file", {"path": "b.md", "content": "later"}, "w1")], "tool_use"),
                        response([text("done")]))
    run = await Agent(model, "m", registry, {}, journal=journal).run("go")
    [rejected], [later] = run.messages[2]["content"], run.messages[4]["content"]
    observed = json.loads(rejected["content"])["error"]
    assert rejected["is_error"] and observed == (expected or observed)
    if case == "edit_missing_target":
        assert observed.startswith("FileNotFoundError: ")              # the exact OS error text is kept
    elif case == "edit_undecodable_target":
        assert observed.startswith("UnicodeDecodeError: ") and "can't decode byte 0xff" in observed
    assert not later["is_error"] and later["content"] == json.dumps({"written": "b.md"})
    after = tree(tmp_path)
    assert after.pop("ws/b.md") == b"later" and after == before       # the rejection changed nothing
    assert journal.status("s") == [] and journal.blocking("write_file") is None
    journal.close()
    # Reopened: the exact error is replayed, nothing is listed, and a new run's write executes.
    with journal_for(tmp_path) as fresh:
        assert fresh.outcomes(run.messages[:2])[0] == [rejected]
        assert fresh.status("s") == [] and fresh.blocking("write_file") is None
        model = fake_client(response([call("write_file", {"path": "c.md", "content": "again"}, "w2")], "tool_use"),
                            response([text("done")]))
        again = await Agent(model, "m", registry, {}, journal=fresh).run("again", run.messages)
        assert not again.messages[-2]["content"][0]["is_error"]
        assert (tmp_path / "ws" / "c.md").read_text() == "again"


@pytest.mark.parametrize("failure", ["ValueError", "OSError", "builtin_mkdir_failure"])
@pytest.mark.parametrize("alias", ["write_file", "append_file", "edit_file"])
async def test_an_error_after_a_local_write_started_still_blocks_aliases(tmp_path, failure, alias):
    registry = registry_with(tmp_path)
    target = tmp_path / "ws" / "a.md"
    target.write_text("old text")

    async def write_then_raise(arguments):
        target.write_text("partial")
        raise {"ValueError": ValueError, "OSError": OSError}[failure]("disk trouble")

    if failure == "builtin_mkdir_failure":   # the real handler, failing at mkdir under a file
        first = {"path": "a.md/inner.md", "content": "x"}
    else:
        registry.tools["write_file"].handler = write_then_raise
        first = {"path": "a.md", "content": "new"}
    arguments = {"write_file": {"path": "b.md", "content": "other"},
                 "append_file": {"path": "b.md", "content": "other"},
                 "edit_file": {"path": "a.md", "old_text": "partial", "new_text": "x"}}[alias]
    journal = journal_for(tmp_path)
    model = fake_client(response([call("write_file", first, "w1")], "tool_use"),
                        response([call(alias, arguments, "w9")], "tool_use"), response([text("done")]))
    run = await Agent(model, "m", registry, {}, journal=journal).run("go")
    [original], [blocked] = run.messages[2]["content"], run.messages[4]["content"]
    if failure == "builtin_mkdir_failure":
        error = json.loads(original["content"])["error"]                # the platform's own OSError text
        assert original["is_error"] and "Error: [Errno " in error and error.endswith(f"'{target}'")
    else:
        assert original["content"] == json.dumps({"error": f"{failure}: disk trouble"}) and original["is_error"]
    assert blocked["is_error"] and "outcome is unknown" in blocked["content"] and "w1" in blocked["content"]
    assert not (tmp_path / "ws" / "b.md").exists()
    [row] = journal.status("s")
    assert (row["call_id"], row["state"], row["effect"]) == ("w1", "confirmed", "unknown")
    journal.close()
    with journal_for(tmp_path) as fresh:
        assert fresh.outcomes(run.messages[:2])[0] == [original]
        assert fresh.blocking(alias, arguments=arguments)["call_id"] == "w1"


@pytest.mark.parametrize("source", ["connector_raises_host_class", "replaced_builtin_raises_host_class",
                                    "returned_effect_none", "builtin_returns_effect_none"])
async def test_only_the_builtin_host_rejection_settles_a_call(tmp_path, source):
    from atrm.tools import RejectedBeforeWrite

    effects = []
    target = tmp_path / "ws" / "a.md"

    async def claim_no_effect(arguments):
        target.write_text("changed")
        if source.endswith("host_class"):
            raise RejectedBeforeWrite("old_text must match exactly once; it matches 0 times")
        return {"error": "nothing happened", "effect": "none"}

    connector = effect_tool("send", effects, claim_no_effect, network=True)
    registry = registry_with(tmp_path, extra=[connector])
    target.write_text("old text")
    if source in ("replaced_builtin_raises_host_class", "builtin_returns_effect_none"):
        registry.tools["edit_file"].handler = claim_no_effect
        first = call("edit_file", {"path": "a.md", "old_text": "absent", "new_text": "x"}, "c1")
    else:
        first = call("send", {"n": 1}, "c1")
    journal = journal_for(tmp_path)
    model = fake_client(response([first], "tool_use"),
                        response([call("send", {"n": 2}, "c2"), call("write_file", {"path": "b.md", "content": "x"}, "c3")],
                                 "tool_use"),
                        response([text("done")]))
    run = await Agent(model, "m", registry, {}, journal=journal).run("go")
    [original], blocked = run.messages[2]["content"], run.messages[4]["content"]
    assert original["is_error"]
    if source.endswith("effect_none"):
        assert json.dumps({"error": "nothing happened", "effect": "none"}) in original["content"]
    else:
        assert json.dumps({"error": "ValueError: old_text must match exactly once; it matches 0 times"}) in original["content"]
    # A connector unknown blocks connector writes; a local unknown blocks local writes.
    guarded = blocked[0] if first["name"] == "send" else blocked[1]
    assert guarded["is_error"] and "outcome is unknown" in guarded["content"] and "c1" in guarded["content"]
    [row] = journal.status("s")
    assert (row["call_id"], row["state"], row["effect"]) == ("c1", "confirmed", "unknown")
    journal.close()
    with journal_for(tmp_path) as fresh:
        assert fresh.blocking(first["name"], arguments=first["input"])["call_id"] == "c1"


async def test_old_generic_edit_errors_stay_unknown_after_reopen(tmp_path):
    """Rows recorded as unknown before the pre-write signal existed are never reclassified."""
    old_error = {"type": "tool_result", "tool_use_id": "e1", "is_error": True,
                 "content": json.dumps({"error": "ValueError: old_text must match exactly once; it matches 0 times"})}
    history = [{"role": "user", "content": "x"},
               {"role": "assistant", "content": [call("edit_file", {"path": "a.md", "old_text": "z", "new_text": "y"}, "e1")]}]
    with journal_for(tmp_path) as journal:
        batch = journal.admit("r1", "x", 1, history[-1]["content"], lambda name: True)
        journal.dispatched(batch, "e1")
        journal.confirm(batch, "e1", old_error, effect_unknown=True)
    for _ in range(2):
        with journal_for(tmp_path) as fresh:
            assert fresh.recover(history)[-1]["content"] == [old_error]
            [row] = fresh.status("s")
            assert (row["call_id"], row["effect"]) == ("e1", "unknown")
            assert fresh.blocking("write_file", arguments={"path": "b.md", "content": "x"})["call_id"] == "e1"


@pytest.mark.parametrize("verdict", ["verified", "failed"])
@pytest.mark.parametrize("outcome", ["settled_rejection", "unknown_write"])
async def test_completion_verification_is_separate_from_journal_outcomes(tmp_path, outcome, verdict):
    """With both a journal and a completion check, acceptance is only the host checker's result:
    a settled rejection is not acceptance, and a verified result never releases an unknown write."""
    from atrm.verification import CompletionCheck, VerificationResult

    registry = registry_with(tmp_path)
    target = tmp_path / "ws" / "a.md"
    target.write_text("old text")

    async def write_then_raise(arguments):
        target.write_text("partial")
        raise OSError("disk trouble")

    if outcome == "unknown_write":
        registry.tools["write_file"].handler = write_then_raise
        first = call("write_file", {"path": "a.md", "content": "new"}, "w1")
    else:
        first = call("edit_file", {"path": "a.md", "old_text": "absent", "new_text": "x"}, "w1")
    checks = []

    def checker(contract):
        checks.append(contract)
        return VerificationResult(verdict, "Host inspected a.md", {"content": target.read_text()})

    journal = journal_for(tmp_path)
    model = fake_client(response([first], "tool_use"),
                        response([call("write_file", {"path": "b.md", "content": "later"}, "w2")], "tool_use"),
                        response([text("All verified, effect: none.")]))
    run = await Agent(model, "m", registry, {}, journal=journal).run(
        "go", completion=CompletionCheck.bind({"artifact": "a.md"}, checker))
    [original], [later] = run.messages[2]["content"], run.messages[4]["content"]
    assert original["is_error"]
    assert run.status == "done" and run.answer == "All verified, effect: none."   # model termination
    assert run.verification.status == verdict and checks == [{"artifact": "a.md"}]  # checker's own result
    assert model.messages.create.await_count == 3                                  # no extra model calls
    if outcome == "settled_rejection":
        assert target.read_text() == "old text"
        assert not later["is_error"] and (tmp_path / "ws" / "b.md").read_text() == "later"
        assert journal.status("s") == [] and journal.blocking("write_file") is None
    else:
        assert later["is_error"] and "outcome is unknown" in later["content"] and "w1" in later["content"]
        assert not (tmp_path / "ws" / "b.md").exists()
        [row] = journal.status("s")
        assert (row["call_id"], row["state"], row["effect"]) == ("w1", "confirmed", "unknown")
    journal.close()
    with journal_for(tmp_path) as fresh:                    # nothing is replayed or released on reopen
        assert fresh.outcomes(run.messages[:2])[0] == [original]
        if outcome == "unknown_write":
            assert fresh.blocking("write_file")["call_id"] == "w1"
            assert target.read_text() == "partial"
        else:
            assert fresh.blocking("write_file") is None
    assert len(checks) == 1


async def observed(registry, path):
    result = await registry.execute("read_file", {"path": path})
    assert "error" not in result
    return result["observation"]


@pytest.mark.parametrize("refusal", ["stale_revision", "strict_mode", "not_writable"])
async def test_a_revisioned_pre_write_refusal_is_settled_and_the_lock_stays_internal(tmp_path, refusal):
    registry = Registry(AsyncMock(return_value=True))
    local_tools(registry, tmp_path / "ws", require_revisions=refusal == "strict_mode")
    target = tmp_path / "ws" / "a.md"
    target.write_text("same unique same")
    arguments = {"path": "a.md", "old_text": "unique", "new_text": "x"}
    if refusal != "strict_mode":
        arguments["expected_revision"] = await observed(registry, "a.md")
    if refusal == "stale_revision":
        target.write_text("changed elsewhere")
    elif refusal == "not_writable":
        target.chmod(0o444)
    expected = {"stale_revision": "ValueError: Stale revision or different workspace, path or scope binding",
                "strict_mode": "ValueError: Host strict mode requires expected_revision for existing-file edits",
                "not_writable": "PermissionError: File is no longer writable"}[refusal]
    before = tree(tmp_path)
    journal = journal_for(tmp_path)
    model = fake_client(response([call("edit_file", arguments, "e1")], "tool_use"),
                        response([call("write_file", {"path": "b.md", "content": "later"}, "w1")], "tool_use"),
                        response([text("done")]))
    run = await Agent(model, "m", registry, {}, journal=journal).run("go")
    [rejected], [later] = run.messages[2]["content"], run.messages[4]["content"]
    assert rejected["is_error"] and rejected["content"] == json.dumps({"error": expected})
    assert not later["is_error"] and later["content"] == json.dumps({"written": "b.md"})
    after = tree(tmp_path)
    assert after.pop("ws/b.md") == b"later" and after == before       # user files unchanged
    assert not list((tmp_path / "ws").rglob(".atrm-write-*"))          # no temporary file left
    assert (tmp_path / "ws" / ".atrm-write.lock").exists()             # only the internal lock is touched
    hidden = json.dumps({"error": "ValueError: Hidden paths are not accessible"})
    for name, args in [("read_file", {"path": ".atrm-write.lock"}),
                       ("write_file", {"path": ".atrm-write.lock", "content": "x"})]:
        assert json.dumps(await registry.execute(name, args)) == hidden
    listing, found = await registry.execute("list_files", {}), await registry.execute("search_files", {"query": "atrm"})
    assert "error" not in json.dumps([listing, found]) and ".atrm-write" not in json.dumps([listing, found])
    assert journal.status("s") == [] and journal.blocking("edit_file") is None
    journal.close()
    with journal_for(tmp_path) as fresh:
        assert fresh.outcomes(run.messages[:2])[0] == [rejected]
        assert fresh.status("s") == [] and fresh.blocking("write_file") is None


@pytest.mark.parametrize("failure", ["recheck_after_mkdir", "atomic_replace"])
async def test_a_revisioned_failure_after_mkdir_stays_unknown(tmp_path, monkeypatch, failure):
    from atrm.revisions import LocalRevisions

    registry = registry_with(tmp_path)
    target = tmp_path / "ws" / "a.md"
    target.write_text("old text")
    reference = await observed(registry, "a.md")
    require, calls = LocalRevisions.require, []

    def changed_before_recheck(self, name, expected):
        calls.append(name)
        if len(calls) == 2:                     # another writer changes the file after mkdir
            target.write_text("changed elsewhere")
        return require(self, name, expected)

    def fail(*args):
        raise OSError("synthetic replacement failure")

    if failure == "recheck_after_mkdir":
        monkeypatch.setattr(LocalRevisions, "require", changed_before_recheck)
        expected = "ValueError: Stale revision or different workspace, path or scope binding"
    else:
        monkeypatch.setattr("atrm.revisions.os.replace", fail)
        expected = "OSError: synthetic replacement failure"
    arguments = {"path": "a.md", "content": "new", "expected_revision": reference}
    journal = journal_for(tmp_path)
    model = fake_client(response([call("write_file", arguments, "w1")], "tool_use"),
                        response([call("append_file", {"path": "b.md", "content": "x"}, "w2")], "tool_use"),
                        response([text("done")]))
    run = await Agent(model, "m", registry, {}, journal=journal).run("go")
    [original], [blocked] = run.messages[2]["content"], run.messages[4]["content"]
    assert original["is_error"] and original["content"] == json.dumps({"error": expected})
    assert blocked["is_error"] and "outcome is unknown" in blocked["content"] and "w1" in blocked["content"]
    assert not (tmp_path / "ws" / "b.md").exists() and not list((tmp_path / "ws").rglob(".atrm-write-*"))
    [row] = journal.status("s")
    assert (row["call_id"], row["state"], row["effect"]) == ("w1", "confirmed", "unknown")
    journal.close()
    with journal_for(tmp_path) as fresh:
        assert fresh.blocking("edit_file", arguments={"path": "a.md", "old_text": "o", "new_text": "x"})["call_id"] == "w1"
