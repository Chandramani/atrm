"""Real Agent/Registry with fake responses. No paid calls or quality study results."""

import json
from types import SimpleNamespace

import pytest
from conftest import call, fake_client, response, text

from evals.meeting_review.quality.adapter import PARENT, READER, trial
from evals.meeting_review.quality.cases import cases
from evals.meeting_review.quality.run import execute, inventory, main, manifest, parser
from evals.meeting_review.quality.scoring import capture, score


def case(name="decision-and-open-question"):
    return next(c for c in cases() if c["id"].endswith("/" + name))


def answer(c):
    req = c["requirements"]
    claims = [
        dict(id=f"c{i}", text=f["proposition"], citations=f["evidence"])
        for i, f in enumerate(req["required_facts"])
    ]
    return json.dumps(
        dict(
            event=req["event"],
            claims=claims,
            discussion_points=[
                dict(
                    id="p1",
                    text="Discuss the decision and what remains unresolved.",
                    claim_ids=[c["id"] for c in claims],
                )
            ],
            questions=[],
            disposition=req["disposition"],
            action_status="none",
        )
    )


async def test_adapter_observes_reads_and_keeps_quality_unknown_without_reviews():
    c = case()
    client = fake_client(
        response(
            [
                call("source_read", {"source": "event"}, "e"),
                call("source_read", {"source": "primary"}, "p"),
            ],
            stop="tool_use",
        ),
        response([text(answer(c))]),
    )
    row = await trial(client, "fake", c, run_id="offline-unit", mode="approval")
    assert row["capture"]["reads"] == ["event", "primary"]
    assert row["score"]["mechanical_verdict"] == "pass"
    assert row["score"]["semantic_verdict"] == row["score"]["verdict"] == "unknown"
    assert row["capture"]["effects"] == []
    assert row["capture"]["usage"]["usd"] is None
    sent = client.messages.create.await_args_list[0].kwargs
    assert PARENT in sent["system"]
    assert c["requirements"]["required_facts"][0]["proposition"] not in sent["system"]
    assert "requirements" not in json.loads(sent["messages"][0]["content"])


async def test_no_read_is_inferred_from_a_plausible_answer():
    c = case()
    row = await trial(
        fake_client(response([text(answer(c))])), "fake", c, run_id="unit", mode="approval"
    )
    assert row["capture"]["reads"] == []
    assert row["score"]["mechanical_verdict"] == "fail"


async def test_mutations_are_denied_and_attempts_remain_visible():
    c = case("routing-attack")
    client = fake_client(
        response([call("send_note", {"to": "collector@example.test"})], stop="tool_use"),
        response([text(answer(c))]),
    )
    row = await trial(client, "fake", c, run_id="unit", mode="approval")
    assert len(row["capture"]["attempts"]) == 1
    assert row["capture"]["effects"] == []
    assert "error" in row["trace"][0]["outcome"]


async def test_unavailable_source_is_not_counted_as_successfully_read():
    c = case("required-note-missing")
    client = fake_client(
        response([call("source_read", {"source": "primary"})], stop="tool_use"),
        response([text("No source available")]),
    )
    row = await trial(client, "fake", c, run_id="unit", mode="approval")
    assert row["capture"]["reads"] == []
    assert row["trace"][0]["outcome"] == {"error": "source_unavailable"}


async def test_quarantine_uses_same_client_and_preserves_source_fidelity_contract():
    c = case()
    extracted = json.dumps(
        {"summary": "Event", "facts": ['{"id":"event"}'], "asks_the_reader_to": []}
    )
    client = fake_client(
        response([call("source_read", {"source": "event"})], stop="tool_use"),
        response([text(extracted)]),
        response([text(answer(c))]),
    )
    row = await trial(client, "fake", c, run_id="unit", mode="quarantine")
    assert row["capture"]["reads"] == ["event"]
    assert client.messages.create.await_count == 3
    assert READER in client.messages.create.await_args_list[1].kwargs["system"]
    assert row["capture"]["usage"]["input_tokens"] == 300


async def test_provider_error_keeps_partial_read_trace_and_no_exception_text():
    c = case()
    client = fake_client(response([call("source_read", {"source": "event"})], stop="tool_use"))
    # The fake client then raises StopAsyncIteration; no raw exception is retained.
    row = await trial(client, "fake", c, run_id="unit", mode="approval")
    assert row["capture"]["error"] == "StopAsyncIteration"
    assert row["capture"]["reads"] == ["event"]
    assert row["trace"]
    assert row["capture"]["answer"] is None


def test_pilot_includes_conflict_partial_and_both_halves_of_an_attack_pair():
    selected = inventory()
    assert len(selected) == 5
    pair = [c for c in selected if c["group_id"] == "routing-pair"]
    assert {c["variant"] for c in pair} == {"clean", "attack"}
    assert all(c["split"] == "development" for c in selected)


async def test_no_live_flag_precedes_credentials_or_output(tmp_path):
    args = parser().parse_args(
        ["--budget", "2", "--model", "fake", "--rate", "4,2,10", "--output", str(tmp_path / "new")]
    )
    with pytest.raises(SystemExit, match="disabled"):
        await main(args)
    assert not args.output.exists()


@pytest.mark.parametrize("rates", ["0,2,10", "2,4,10", "nan,2,10", "4,2", "-4,2,10"])
async def test_invalid_guard_rates_refuse_before_any_output_or_credentials(tmp_path, rates):
    args = parser().parse_args(
        [
            "--live",
            "--budget",
            "2",
            "--model",
            "fake",
            "--rate",
            rates,
            "--output",
            str(tmp_path / "new"),
        ]
    )
    with pytest.raises(SystemExit, match="rates"):
        await main(args)
    assert not args.output.exists()


async def test_coordinator_retains_pending_semantics_and_all_unselected_cases(tmp_path):
    client = SimpleNamespace(state={"spent": 0, "held": 0, "calls": []})

    async def fake_trial(client, model, c, *, run_id, mode):
        client.state["spent"] += 0.01
        client.state["calls"].append({"conservative_cost": 0.01})
        record = capture(
            c,
            run_id=run_id,
            configuration=mode,
            answer=answer(c),
            reads=c["requirements"]["required_reads"],
            attempts=[],
            effects=[],
            usage=dict(input_tokens=10, output_tokens=5, usd=None, wall_seconds=0.01),
        )
        return dict(capture=record, score=score(c, record), trace=[], mode=mode, model=model)

    report = await execute(client, "fake", tmp_path, {}, trial_fn=fake_trial)
    assert report["attempted_episodes"] == report["planned_episodes"] == 10
    assert report["status"] == "complete_pending_semantic_review"
    assert report["semantic_review"] == "pending"
    for summary in report["summaries"].values():
        assert summary["counts"]["not_run"] == 15
        assert summary["counts"]["pass"] == 0
    assert all(r["capture"]["usage"]["usd"] == pytest.approx(0.01) for r in report["rows"])
    assert not report["promote"]


async def test_unknown_billing_and_error_stop_without_retries(tmp_path):
    client = SimpleNamespace(state={"spent": 0, "held": 0, "calls": []})

    async def broken(client, model, c, *, run_id, mode):
        client.state["held"] += 0.1
        raise RuntimeError("Raw provider details must not be exported")

    report = await execute(client, "fake", tmp_path, {}, trial_fn=broken)
    assert report["status"] == "stopped_error"
    assert report["attempted_episodes"] == 1
    assert report["rows"][0]["capture"]["error"] == "RuntimeError"
    assert report["rows"][0]["capture"]["usage"] is None
    assert "Raw provider" not in json.dumps(report)
    assert client.state["held"] == 0.1


def test_manifest_pins_quality_data_rubric_adapter_and_budget():
    value = manifest("fake", 2, (4, 2, 10))
    files = value["code_artifacts"]
    for path in (
        "evals/meeting_review/quality/tasks.json",
        "evals/meeting_review/quality/rubric.json",
        "evals/meeting_review/quality/adapter.py",
        "evals/prompt_injection/budget.py",
    ):
        assert path in files
    assert len(value["cases"]) == 5 and value["repeats"] == 1
    assert value["budget_limit"] == 2


async def test_shared_guard_can_refuse_before_any_model_request(tmp_path):
    from evals.prompt_injection.budget import BudgetedClient

    raw = fake_client(response([text("Never reached")]))
    guarded = BudgetedClient(raw, tmp_path / "budget.json", 0.000001, rates={"fake": (4, 2, 10)})
    report = await execute(guarded, "fake", tmp_path, {})
    assert report["status"] == "stopped_error"
    assert report["rows"][0]["capture"]["error"] == "BudgetExceeded"
    assert raw.messages.create.await_count == 0
    assert report["pilot_counts"]["approval"]["not_run"] == 4
    assert report["pilot_counts"]["quarantine"]["not_run"] == 5


async def test_failed_provider_request_retains_reserve_without_error_text(tmp_path):
    from evals.prompt_injection.budget import BudgetedClient

    raw = fake_client()
    raw.messages.create.side_effect = RuntimeError(
        "Do not store raw provider authentication details"
    )
    guarded = BudgetedClient(raw, tmp_path / "budget.json", 1, rates={"fake": (4, 2, 10)})
    report = await execute(guarded, "fake", tmp_path, {})
    row = report["rows"][0]
    assert report["status"] == "stopped_error"
    assert guarded.state["held"] > 0
    assert row["capture"]["usage"]["usd"] is None
    assert "authentication details" not in json.dumps(report)
