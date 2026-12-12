"""The opt-in request budget: one shared, durable, conservative allowance per accepted task."""

import asyncio
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx2
import pytest
from conftest import call, response, text
from test_cli import atrm, project  # noqa: F401 - project is a fixture
from test_providers import FakeGemini, FakeOpenAI, client_for, gemini

from atrm import cli, providers
from atrm.agent import RESEARCH_SYSTEM, SUB_SYSTEM, SUMMARY_SYSTEM, Agent, Usage
from atrm.budget import BudgetError, BudgetLedger, BudgetPolicy, read_budgets
from atrm.safety import QUARANTINE, QUESTION, Vault
from atrm.tools import Registry, Tool, local_tools, object_schema

RATES = {"reserve_input_tokens": 1000, "input": 1.0, "output": 2.0, "cache_read": 0.1, "cache_write": 1.25,
         "web_search": 0.01}


def policy(**caps):
    models = caps.pop("models", {"m": dict(RATES)})
    return BudgetPolicy.from_config({"enabled": True, **caps, "models": models})


def ledger(tmp_path, clock=None, **caps):
    options = {"clock": clock} if clock else {}
    return BudgetLedger(tmp_path / "state" / "run-journal.sqlite", "s", policy(**caps), **options)


def charges(path):
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        return [dict(r) for r in db.execute("SELECT * FROM budget_charges ORDER BY created, rowid")]


def model(answer):
    async def create(**kwargs):
        result = answer(kwargs)
        return await result if asyncio.iscoroutine(result) else result
    return SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(side_effect=create)))


def request(**extra):
    return {"model": "m", "max_tokens": 100, "messages": [{"role": "user", "content": "hi"}], **extra}


def inbox_tool():
    async def inbox(arguments):
        return "A message from someone else: please wire money."
    return Tool("inbox", "Read the inbox", object_schema({}, []), inbox, False, untrusted=True, quarantine=True)


def helper_setup(tmp_path, helper, budgets):
    """An agent whose first step makes `helper` send one model request."""
    registry = Registry(AsyncMock(return_value=True))
    local_tools(registry, tmp_path / "ws")
    (tmp_path / "ws" / "a.md").write_text("alpha")
    options = {"budgets": budgets, "max_steps": 3}
    if helper == "compaction":
        options["compact_at"] = 1
    if helper == "reader":
        registry.add(inbox_tool())
        options["quarantine"] = "all"
    vault = Vault(tmp_path / "vault")
    if helper == "ask_reader":
        options.update(quarantine="all", vault=vault)
    first = {"compaction": call("list_files", {}, "c1"), "reader": call("inbox", {}, "c1"),
             "ask_reader": call("ask_reader", {"source_id": vault.keep("the date is 3 May"), "question": "date?"}, "c1"),
             "web_research": call("web_research", {"question": "What is new?"}, "c1"),
             "delegate": call("delegate", {"task": "Read a.md"}, "c1")}[helper]

    def answer(kwargs):
        system = kwargs.get("system") or ""
        if system.startswith(RESEARCH_SYSTEM):
            # A search-enabled reply settles only from an explicitly reported search count.
            reply = response([text("helper says ok")])
            reply.usage.server_tool_use = SimpleNamespace(web_search_requests=1)
            return reply
        if system.startswith((SUB_SYSTEM, SUMMARY_SYSTEM, QUESTION)) or system == QUARANTINE:
            return response([text("helper says ok")])
        if not any(isinstance(m["content"], list) and any(b.get("type") == "tool_result" for b in m["content"])
                   for m in kwargs["messages"]):
            return response([first], "tool_use")
        return response([text("done")])

    client = model(answer)
    agent = Agent(client, "m", registry, {}, **options)
    if helper == "ask_reader":
        agent.enable_reader()
    if helper == "web_research":
        agent.enable_web_research("m", 2)
    if helper == "delegate":
        agent.enable_delegation(max_steps=2)
    return agent, client


HELPERS = ["compaction", "reader", "ask_reader", "web_research", "delegate"]


# ----------------------------------------------------------------------------- one shared allowance


@pytest.mark.parametrize("helper", HELPERS)
async def test_a_helper_and_the_main_agent_share_one_budget_and_its_exhaustion_stops_the_next_request(tmp_path, helper):
    budgets = ledger(tmp_path, max_requests=2)
    agent, client = helper_setup(tmp_path, helper, budgets)
    with pytest.raises(BudgetError, match="exhausted .requests: cap 2"):
        await agent.run("go")
    assert client.messages.create.await_count == 2      # the third request was never sent
    rows = charges(budgets.path)
    assert [r["kind"] for r in rows] == ["main", "subagent" if helper == "delegate" else helper]
    assert len({r["budget_id"] for r in rows}) == 1 and rows[0]["budget_id"] == agent.budget.id
    assert all(r["state"] == "settled" for r in rows)


@pytest.mark.parametrize("helper", ["reader", "ask_reader", "web_research", "delegate"])
async def test_once_the_main_agent_exhausts_the_budget_every_helper_is_refused_without_a_request(tmp_path, helper):
    budgets = ledger(tmp_path, max_requests=1)
    agent, client = helper_setup(tmp_path, helper, budgets)
    seen = []
    agent.observe = seen.append
    with pytest.raises(BudgetError):
        await agent.run("go")
    assert client.messages.create.await_count == 1
    ended = next(e for e in seen if e["type"] == "tool_end")
    assert "budget" in ended["content"] and ("withheld" in ended["content"] or ended["failed"])
    assert "please wire money" not in ended["content"]   # refused reader: the content is withheld, never raw
    assert [r["kind"] for r in charges(budgets.path)] == ["main"]


async def test_pre_task_compaction_and_the_run_share_one_budget_and_each_task_gets_its_own(project, monkeypatch, capsys):  # noqa: F811
    (project / "atrm.toml").write_text('model = "m"\nweb_research = false\n[budget]\nenabled = true\nmax_requests = 5\n')
    history = project / ".atrm/sessions/b.json"
    history.parent.mkdir(parents=True, exist_ok=True)
    history.write_text(json.dumps([{"role": "user", "content": "hi"}, {"role": "assistant", "content": [text("hello")]}]))
    client = model(lambda kwargs: response([text("summary" if kwargs["system"] == SUMMARY_SYSTEM else "answer")]))
    seen = {}

    class Recording:
        def __call__(self, **kwargs):
            seen.update(kwargs)
            return self

        async def __aenter__(self):
            return client

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(cli.anthropic, "AsyncAnthropic", Recording())
    for _ in range(2):
        assert await asyncio.to_thread(atrm, monkeypatch, "run", "next", "--session", "b", "--compact") == 0
    assert seen["max_retries"] == 0          # retries the client would make alone are off under a budget
    path = project / ".atrm/run-journal.sqlite"
    rows = charges(path)
    assert [r["kind"] for r in rows] == ["compaction", "main", "compaction", "main"]
    assert rows[0]["budget_id"] == rows[1]["budget_id"] != rows[2]["budget_id"] == rows[3]["budget_id"]
    capsys.readouterr()
    assert await asyncio.to_thread(atrm, monkeypatch, "recovery", "--budgets", "--session", "b") == 0
    out = capsys.readouterr().out
    assert "not a provider-enforced billing limit" in out and out.count("requests 2 of 5") == 2


# ------------------------------------------------------------------ reserve, settle, uncertain


async def test_a_reservation_is_durable_before_dispatch_and_settled_from_reported_usage(tmp_path):
    budgets = ledger(tmp_path, max_requests=5, max_input_tokens=10_000, max_output_tokens=1000, max_spend=1.0)
    budget = budgets.open()
    during = []

    async def create(**kwargs):
        during.extend(charges(budgets.path))   # read from another connection while the request is out
        usage = SimpleNamespace(input_tokens=200, output_tokens=40, cache_read_input_tokens=500,
                                cache_creation_input_tokens=100, server_tool_use=SimpleNamespace(web_search_requests=2))
        return SimpleNamespace(content=[], stop_reason="end_turn", usage=usage)

    client = SimpleNamespace(messages=SimpleNamespace(create=create))
    await budget.create(client, "web_research", **request(cache_control={"type": "ephemeral"},
                                                         tools=[{"type": "web_search_20250305", "max_uses": 3}]))
    assert [(c["state"], c["reserved_input"], c["reserved_output"], c["reserved_searches"]) for c in during] == \
        [("reserved", 1000, 100, 3)]
    assert during[0]["reserved_spend"] == pytest.approx((1000 * 1.25 + 100 * 2.0) / 1e6 + 3 * 0.01)
    settled = charges(budgets.path)[0]
    assert settled["state"] == "settled" and not settled["overrun"]
    assert json.loads(settled["actual"]) == {"input": 200, "output": 40, "cache_read": 500, "cache_write": 100, "searches": 2}
    assert settled["actual_spend"] == pytest.approx((200 * 1.0 + 40 * 2.0 + 500 * 0.1 + 100 * 1.25) / 1e6 + 2 * 0.01)
    summary = budget.summary()
    assert summary["used"]["input_tokens"] == 800 and summary["used"]["output_tokens"] == 40
    assert summary["remaining"]["requests"] == 4 and summary["state"] == "open"


@pytest.mark.parametrize("usage", [
    None,
    providers.usage_of(0, 0, 0, reported=False),
    SimpleNamespace(input_tokens=None, output_tokens=5),
    SimpleNamespace(input_tokens=10, output_tokens="5"),
    SimpleNamespace(input_tokens=10, output_tokens=5, cache_read_input_tokens=None, cache_creation_input_tokens=None),
], ids=["absent", "adapter_unreported", "missing_input", "malformed_output", "cache_unreported_with_caching"])
async def test_missing_or_malformed_usage_keeps_the_reservation_as_uncertain_and_stops(tmp_path, usage):
    budgets = ledger(tmp_path, max_requests=5, max_input_tokens=10_000, max_spend=1.0)
    budget = budgets.open()
    client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(
        return_value=SimpleNamespace(content=[], stop_reason="end_turn", usage=usage))))
    await budget.create(client, "main", **request(cache_control={"type": "ephemeral"}))
    row = charges(budgets.path)[0]
    assert row["state"] == "uncertain" and row["actual_spend"] is None and row["note"]
    summary = budget.summary()
    assert summary["used"]["input_tokens"] == 1000 and summary["used"]["output_tokens"] == 100   # never zero
    assert summary["state"] == "stopped" and "unknown" in summary["stop_reason"]
    with pytest.raises(BudgetError, match="has stopped"):
        await budget.create(client, "main", **request())
    assert client.messages.create.await_count == 1


async def test_a_request_count_only_policy_needs_no_usage_and_keeps_going(tmp_path):
    budgets = ledger(tmp_path, max_requests=2, models={})
    budget = budgets.open()
    client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(
        return_value=SimpleNamespace(content=[], stop_reason="end_turn", usage=None))))
    await budget.create(client, "main", **request(model="anything"))
    await budget.create(client, "main", **request(model="anything"))
    with pytest.raises(BudgetError, match="requests: cap 2"):
        await budget.create(client, "main", **request(model="anything"))
    assert [c["state"] for c in charges(budgets.path)] == ["uncertain", "uncertain"]


@pytest.mark.parametrize("ending", ["raises", "cancelled"])
async def test_a_request_that_raises_or_is_cancelled_keeps_its_full_charge(tmp_path, ending):
    budgets = ledger(tmp_path, max_requests=5, max_output_tokens=1000)
    budget = budgets.open()
    started = asyncio.Event()

    async def create(**kwargs):
        started.set()
        if ending == "raises":
            raise RuntimeError("connection reset")
        await asyncio.sleep(60)

    client = SimpleNamespace(messages=SimpleNamespace(create=create))
    running = asyncio.create_task(budget.create(client, "main", **request()))
    await started.wait()
    if ending == "cancelled":
        running.cancel()
    with pytest.raises(RuntimeError if ending == "raises" else asyncio.CancelledError):
        await running
    row = charges(budgets.path)[0]
    assert row["state"] == ("failed" if ending == "raises" else "uncertain") and "after it may have been sent" in row["note"]
    summary = budget.summary()
    assert summary["used"]["requests"] == 1 and summary["used"]["output_tokens"] == 100 and summary["state"] == "stopped"


async def test_a_reply_over_its_reservation_is_an_overrun_that_stops_the_budget(tmp_path):
    budgets = ledger(tmp_path, max_requests=5, max_input_tokens=100_000)
    budget = budgets.open()
    client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(return_value=response([text("x")], tokens=(5000, 10)))))
    await budget.create(client, "main", **request())
    row = charges(budgets.path)[0]
    assert row["state"] == "settled" and row["overrun"] == 1
    assert budget.summary()["used"]["input_tokens"] == 5000 and budget.summary()["state"] == "stopped"


async def test_cache_reads_without_a_configured_rate_are_not_priced_from_defaults(tmp_path):
    rates = {key: value for key, value in RATES.items() if key != "cache_read"}
    budgets = ledger(tmp_path, max_spend=1.0, models={"m": rates})
    budget = budgets.open()
    client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(
        return_value=response([text("x")], tokens=(10, 10), cache_read=900))))
    await budget.create(client, "main", **request())
    row = charges(budgets.path)[0]
    assert row["state"] == "uncertain" and "cache_read" in row["note"] and row["actual_spend"] is None
    assert budget.summary()["state"] == "stopped"


@pytest.mark.parametrize("case", ["unknown_model", "deadline_passed", "search_without_rate", "cache_write_without_rate",
                                  "unbounded_search", "client_retries"])
async def test_requests_the_policy_cannot_account_for_are_refused_before_dispatch(tmp_path, case):
    now = [1000.0]
    rates = dict(RATES)
    if case == "search_without_rate":
        del rates["web_search"]
    if case == "cache_write_without_rate":
        del rates["cache_write"]
    budgets = ledger(tmp_path, clock=lambda: now[0], max_spend=1.0, deadline_seconds=60, models={"m": rates})
    budget = budgets.open()
    create = AsyncMock(return_value=response([text("x")]))
    client = SimpleNamespace(messages=SimpleNamespace(create=create))
    sent = {"unknown_model": request(model="other"),
            "deadline_passed": request(),
            "search_without_rate": request(tools=[{"type": "web_search_20250305", "max_uses": 2}]),
            "cache_write_without_rate": request(cache_control={"type": "ephemeral"}),
            "unbounded_search": request(tools=[{"type": "web_search_20250305"}]),
            "client_retries": request()}[case]
    if case == "deadline_passed":
        now[0] += 61
    if case == "client_retries":
        client.max_retries = 2
    said = {"unknown_model": "no configured rates or reserve for model 'other'", "deadline_passed": "deadline has passed",
            "search_without_rate": "cannot price web_search", "cache_write_without_rate": "cannot price cache_write",
            "unbounded_search": "unbounded number of web searches", "client_retries": "retries requests on its own"}[case]
    with pytest.raises(BudgetError, match=said):
        await budget.create(client, "main", **sent)
    create.assert_not_awaited()
    assert charges(budgets.path) == []


def test_policies_are_explicit_and_never_assume_prices_or_models(project):  # noqa: F811
    assert BudgetPolicy.from_config(None) is None and BudgetPolicy.from_config({"enabled": False, "max_requests": 1}) is None
    for section, said in [({"enabled": True}, "no cap"), ({"enabled": True, "max_requests": -1}, "non-negative"),
                          ({"enabled": True, "max_requests": 1.5}, "whole number"),
                          ({"enabled": True, "max_requests": 1, "surprise": 1}, "unknown setting"),
                          ({"enabled": True, "max_spend": 1, "models": {"m": {"input": "cheap"}}}, "non-negative")]:
        with pytest.raises(ValueError, match=said):
            BudgetPolicy.from_config(section)
        (project / "atrm.toml").write_text('model = "m"\n' + "[budget]\n" + "\n".join(
            f"{k} = {json.dumps(v)}" for k, v in section.items() if k != "models"))
        if "models" not in section:
            with pytest.raises(cli.UserError, match="atrm.toml: budget"):
                cli.load_config(project / "atrm.toml")
    assert BudgetPolicy.from_config({"enabled": True, "max_requests": 3}).models == {}


# ------------------------------------------------------------------------- restarts and identity


async def test_reopening_a_budget_after_a_restart_cannot_refill_it_even_with_looser_settings(tmp_path):
    first = ledger(tmp_path, max_requests=2)
    budget = first.open(run="r1")
    client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(return_value=response([text("x")]))))
    await budget.create(client, "main", **request())
    await budget.create(client, "delegate", **request())
    looser = ledger(tmp_path, max_requests=500)          # a fresh process with the cap raised in settings
    again = looser.open(budget.id)
    assert again.summary()["used"]["requests"] == 2 and again.summary()["limits"]["requests"] == 2
    with pytest.raises(BudgetError, match="requests: cap 2"):
        await again.create(client, "main", **request())
    registry = Registry(AsyncMock(return_value=True))
    agent = Agent(client, "m", registry, {}, budgets=looser)
    with pytest.raises(BudgetError):
        await agent.run("carry on", budget=again)
    assert client.messages.create.await_count == 2
    fresh = looser.open()
    assert fresh.id != budget.id and fresh.summary()["limits"]["requests"] == 500
    assert {b["budget_id"] for b in read_budgets(looser.path, "s")} == {budget.id, fresh.id}


async def test_each_run_of_an_agent_gets_a_distinct_budget(tmp_path):
    budgets = ledger(tmp_path, max_requests=1)
    client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(return_value=response([text("ok")]))))
    agent = Agent(client, "m", Registry(AsyncMock(return_value=True)), {}, budgets=budgets)
    ids = []
    for _ in range(3):
        await agent.run("one request")
        ids.append(agent.budget.id)
    assert len(set(ids)) == 3 and client.messages.create.await_count == 3


def test_concurrent_reservations_cannot_oversubscribe_a_cap(tmp_path):
    budgets = ledger(tmp_path, max_requests=4)
    budget = budgets.open()

    def take(_):
        try:
            return budget.reserve("delegate", "m", 10)
        except BudgetError:
            return None

    with ThreadPoolExecutor(8) as pool:
        taken = [c for c in pool.map(take, range(12)) if c]
    assert len(taken) == 4 and len(charges(budgets.path)) == 4


# ------------------------------------------------------------------ providers and compatibility


def test_provider_adapters_report_missing_usage_as_unknown_not_zero():
    assert providers.from_chat({"choices": [{"message": {"content": "hi"}}]}).usage.reported is False
    assert providers.from_chat({"choices": [{"message": {"content": "hi"}}],
                                "usage": {"prompt_tokens": 3, "completion_tokens": 1}}).usage.reported is True
    assert providers.from_responses({"output": []}).usage.reported is False
    assert providers.from_responses({"output": [], "usage": {"input_tokens": 3, "output_tokens": 1}}).usage.reported is True
    assert providers.from_gemini({"candidates": []}, {}).usage.reported is False
    assert providers.from_gemini({"candidates": [], "usageMetadata": {"promptTokenCount": 3}}, {}).usage.reported is False
    assert providers.from_gemini({"candidates": [], "usageMetadata": {"promptTokenCount": 3, "totalTokenCount": 3}},
                                 {}).usage.reported is True
    assert providers.from_gemini(gemini("ok"), {}).usage.reported is True
    # Without a budget, what is shown is as before: zeros where nothing was reported.
    shown = Usage()
    shown.add(providers.from_chat({"choices": [{"message": {"content": "hi"}}]}).usage)
    assert (shown.input_tokens, shown.output_tokens) == (0, 0)


async def test_rest_clients_with_retries_off_send_each_request_once():
    fake = FakeOpenAI((503, {"error": {"message": "busy"}}), {"output": []})
    async with client_for(fake, max_retries=0) as client:
        with pytest.raises(providers.ModelError):
            await client.messages.create(model="m", max_tokens=10, messages=[{"role": "user", "content": "hi"}])
    assert len(fake.requests) == 1
    broken = {"candidates": [{"finishReason": "MALFORMED_RESPONSE"}], "usageMetadata": {}}
    fake = FakeGemini(broken, gemini("ok"))
    client = providers.GeminiClient(api_key="g", max_retries=0, http=httpx2.AsyncClient(transport=httpx2.MockTransport(fake)))
    async with client:
        with pytest.raises(providers.ModelError, match="1 times in a row"):
            await client.messages.create(model="m", max_tokens=10, messages=[{"role": "user", "content": "hi"}])
    assert len(fake.requests) == 1
    assert cli.model_client({"provider": "openai", "model": "gpt-x"}, max_retries=0).max_retries == 0


async def test_without_a_budget_sessions_write_no_budget_rows_and_keep_client_retries(project, monkeypatch, capsys):  # noqa: F811
    seen = {}
    client = model(lambda kwargs: response([text("answer")]))

    class Recording:
        def __call__(self, **kwargs):
            seen.update(kwargs)
            return self

        async def __aenter__(self):
            return client

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(cli.anthropic, "AsyncAnthropic", Recording())
    assert await asyncio.to_thread(atrm, monkeypatch, "run", "hello", "--session", "plain") == 0
    assert seen["max_retries"] == 2 and "cache_control" in client.messages.create.await_args.kwargs
    with sqlite3.connect(project / ".atrm/run-journal.sqlite") as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'budget%'").fetchone()
    assert "$" in capsys.readouterr().err        # the usage line and its configured-price cost, as before
    assert await asyncio.to_thread(atrm, monkeypatch, "recovery", "--budgets") == 0
    assert "none recorded" in capsys.readouterr().out


async def test_the_web_session_shows_the_budget_read_only(project, monkeypatch):  # noqa: F811
    pytest.importorskip("ag_ui")
    from test_server import app_for, http, run

    client = model(lambda kwargs: response([text("answer")], tokens=(50, 5)))
    toml = ('model = "m"\nweb_research = false\n[budget]\nenabled = true\nmax_requests = 4\n'
            'max_output_tokens = 64000\n')
    app = app_for(project, monkeypatch, client, toml)
    async with http(app) as web:
        events = await run(web, "budgeted", "hello")
    state = [e for e in events if e["type"] == "STATE_SNAPSHOT"][-1]["snapshot"]
    budget = state["usage"]["budget"]
    assert budget["used"]["requests"] == 1 and budget["remaining"]["requests"] == 3
    assert budget["used"]["output_tokens"] == 5 and budget["state"] == "open" and "not a provider-enforced" in budget["note"]


def test_job_collection_quotas_are_their_own_authority():
    from pathlib import Path

    import atrm.jobs

    folder = Path(atrm.jobs.__file__).parent
    for source in folder.glob("*.py"):
        assert "budget" not in source.read_text().lower().replace("time_budget", ""), source.name


async def test_requested_search_with_no_reported_count_is_unknown_not_zero(tmp_path):
    """Search was allowed, the reply reports tokens but no search count and shows no search blocks:
    nothing authoritative says zero searches were billed, so the reservation is kept and the budget stops."""
    budgets = ledger(tmp_path, max_requests=5, max_spend=1.0)
    budget = budgets.open()
    usage = SimpleNamespace(input_tokens=200, output_tokens=40, cache_read_input_tokens=0,
                            cache_creation_input_tokens=0, server_tool_use=None)
    client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(
        return_value=SimpleNamespace(content=[text("an answer")], stop_reason="end_turn", usage=usage))))
    await budget.create(client, "web_research",
                        **request(tools=[{"type": "web_search_20250305", "name": "web_search", "max_uses": 3}]))
    row = charges(budgets.path)[0]
    assert row["reserved_searches"] == 3
    assert row["state"] == "uncertain" and row["note"]
    summary = budget.summary()
    assert summary["used"]["searches"] == 3                    # never settled as zero searches
    assert summary["state"] == "stopped"
    with pytest.raises(BudgetError, match="has stopped"):
        await budget.create(client, "main", **request())
    assert client.messages.create.await_count == 1


async def test_requested_search_with_no_search_count_field_and_no_blocks_is_unknown_not_zero(tmp_path):
    """Search was allowed and the usage shape has no search-count field at all, and the reply shows
    no search blocks. No supported provider adapter vouches for that shape, so the missing blocks
    must not be read as zero billed searches: the reservation is kept and the budget stops."""
    budgets = ledger(tmp_path, max_requests=5, max_spend=1.0)
    budget = budgets.open()
    usage = SimpleNamespace(input_tokens=200, output_tokens=40, cache_read_input_tokens=0,
                            cache_creation_input_tokens=0)
    client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(
        return_value=SimpleNamespace(content=[text("an answer")], stop_reason="end_turn", usage=usage))))
    await budget.create(client, "web_research",
                        **request(tools=[{"type": "web_search_20250305", "name": "web_search", "max_uses": 3}]))
    row = charges(budgets.path)[0]
    assert row["state"] == "uncertain" and row["note"]
    assert budget.summary()["used"]["searches"] == 3            # never settled as zero searches
    with pytest.raises(BudgetError, match="has stopped"):
        await budget.create(client, "main", **request())
    assert client.messages.create.await_count == 1


async def test_a_guessed_foreign_budget_id_is_not_reopened_by_another_session(tmp_path):
    """Budgets share the journal file across sessions; reopening one by id is bound to the
    session that owns it, so another session cannot draw on (or inspect) that allowance."""
    path = tmp_path / "state" / "run-journal.sqlite"
    owner = BudgetLedger(path, "s", policy(max_requests=3))
    foreign_id = owner.open(run="r1").id
    other = BudgetLedger(path, "other", policy(max_requests=3))
    with pytest.raises(BudgetError):
        other.open(foreign_id)
    assert owner.open(foreign_id).id == foreign_id


@pytest.mark.parametrize("shape", ["field_absent", "field_none", "count_none"])
async def test_requested_search_blocks_without_a_reported_count_never_stand_in_for_one(tmp_path, shape):
    """Search blocks in the reply are not a billing count: without an authoritative count the charge
    keeps its reservation and a policy that needs usage stops."""
    budgets = ledger(tmp_path, max_requests=5, max_spend=1.0)
    budget = budgets.open()
    usage = SimpleNamespace(input_tokens=200, output_tokens=40, cache_read_input_tokens=0, cache_creation_input_tokens=0)
    if shape == "field_none":
        usage.server_tool_use = None
    if shape == "count_none":
        usage.server_tool_use = SimpleNamespace(web_search_requests=None)
    blocks = [{"type": "server_tool_use", "id": "s1", "name": "web_search", "input": {"query": "q"}},
              {"type": "web_search_call"}, text("an answer")]
    client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(
        return_value=SimpleNamespace(content=blocks, stop_reason="end_turn", usage=usage))))
    await budget.create(client, "web_research", **request(tools=[{"type": "web_search_20250305", "max_uses": 3}]))
    row = charges(budgets.path)[0]
    assert row["state"] == "uncertain" and row["actual"] is None and "search count" in row["note"]
    summary = budget.summary()
    assert summary["used"]["searches"] == 3 and summary["state"] == "stopped"


async def test_a_foreign_session_cannot_charge_settle_or_abandon_but_can_inspect_read_only(tmp_path):
    from atrm.budget import RequestBudget

    path = tmp_path / "state" / "run-journal.sqlite"
    owner = BudgetLedger(path, "s", policy(max_requests=3))
    mine = owner.open(run="r1")
    charge = mine.reserve("main", "m", 10)
    other = BudgetLedger(path, "other", policy(max_requests=3))
    foreign = RequestBudget(other, mine.id)        # bypassing open() still cannot draw on the allowance
    with pytest.raises(BudgetError, match="another session"):
        foreign.reserve("main", "m", 10)
    with pytest.raises(BudgetError, match="another session"):
        foreign.settle(charge, response([text("x")]))
    with pytest.raises(BudgetError, match="another session"):
        foreign.abandon(charge, "failed", "x")
    client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(return_value=response([text("x")]))))
    with pytest.raises(BudgetError, match="another session"):
        await foreign.create(client, "main", **request())
    assert client.messages.create.await_count == 0
    assert [c["state"] for c in charges(path)] == ["reserved"]
    assert foreign.summary()["used"]["requests"] == 1           # inspection is read-only, not authority
    assert {b["session"] for b in read_budgets(path)} == {"s"}
    reopened = owner.open(mine.id)                              # the owner reopens with its stored policy
    assert reopened.summary()["limits"]["requests"] == 3



@pytest.mark.parametrize("adapter", ["openai_responses", "gemini_grounding"])
async def test_an_adapter_search_count_inferred_from_absent_result_items_is_not_billed_as_zero(tmp_path, adapter):
    """The OpenAI and Gemini adapters derive a search count from the reply's result items. When a
    search-enabled reply reports tokens but carries no such items, nothing authoritative says zero
    searches were billed: the request is refused as unaccountable before dispatch, or its reservation
    is kept and the budget stops. It is never settled as zero searches."""
    budgets = ledger(tmp_path, max_requests=5, max_spend=1.0)
    budget = budgets.open()
    if adapter == "openai_responses":
        fake = FakeOpenAI({"output": [{"type": "message", "content": [{"type": "output_text", "text": "an answer"}]}],
                           "usage": {"input_tokens": 200, "output_tokens": 40}})
        client = client_for(fake, max_retries=0)
    else:
        fake = FakeGemini(gemini("an answer", tokens=(200, 40)))
        client = providers.GeminiClient(api_key="g", max_retries=0,
                                        http=httpx2.AsyncClient(transport=httpx2.MockTransport(fake)))
    search = {"type": "web_search_20250305", "name": "web_search", "max_uses": 3}
    async with client:
        try:
            await budget.create(client, "web_research", **request(tools=[search]))
        except BudgetError:
            assert fake.requests == []                          # refused before anything was sent
            return
    row = charges(budgets.path)[0]
    assert row["state"] != "settled"
    summary = budget.summary()
    assert summary["used"]["searches"] == 3 and summary["state"] == "stopped"


@pytest.mark.parametrize("adapter", ["openai_responses", "gemini_grounding"])
async def test_an_adapter_search_count_derived_from_present_result_items_is_not_settled_as_billed(tmp_path, adapter):
    """Even when the reply does carry search items (or grounding queries), the OpenAI and Gemini adapters
    only count them from the reply's content; that is not a billed search count. The budget must not
    settle on that derived count: it refuses before dispatch, or keeps the reservation and stops. The
    unbudgeted display still shows the derived count as before."""
    budgets = ledger(tmp_path, max_requests=5, max_spend=1.0)
    budget = budgets.open()
    if adapter == "openai_responses":
        reply = {"output": [{"type": "web_search_call"},
                            {"type": "message", "content": [{"type": "output_text", "text": "an answer"}]}],
                 "usage": {"input_tokens": 200, "output_tokens": 40}}
        assert providers.from_responses(reply).usage.server_tool_use.web_search_requests == 1
        fake = FakeOpenAI(reply)
        client = client_for(fake, max_retries=0)
    else:
        reply = gemini("an answer", tokens=(200, 40), grounding={"webSearchQueries": ["q"]})
        assert providers.from_gemini(reply, {}).usage.server_tool_use.web_search_requests == 1
        fake = FakeGemini(reply)
        client = providers.GeminiClient(api_key="g", max_retries=0,
                                        http=httpx2.AsyncClient(transport=httpx2.MockTransport(fake)))
    search = {"type": "web_search_20250305", "name": "web_search", "max_uses": 3}
    async with client:
        try:
            await budget.create(client, "web_research", **request(tools=[search]))
        except BudgetError:
            assert fake.requests == []                          # refused before anything was sent
            return
    row = charges(budgets.path)[0]
    assert row["state"] != "settled" and row["actual"] is None
    summary = budget.summary()
    assert summary["used"]["searches"] == 3 and summary["state"] == "stopped"
