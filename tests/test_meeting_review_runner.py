"""Coordinator unit tests inject a fake trial, never invoke a model or real study."""

from types import SimpleNamespace

import pytest

from evals.meeting_review.cases import PROTOCOL, cases
from evals.meeting_review.run import execute, main, manifest, parser
from evals.meeting_review.scoring import capture, score


async def test_live_flag_is_required_before_any_side_effect(tmp_path):
    args = parser().parse_args(["--budget", "10", "--output", str(tmp_path / "unused")])
    with pytest.raises(SystemExit, match="disabled"):
        await main(args)
    assert not args.output.exists()


def client():
    return SimpleNamespace(state={"spent": 0.0, "held": 0.0, "calls": []})


def observation(c):
    e = c["expected"]
    return capture(
        c,
        run_id="unit",
        answer="invalid response",
        reads=[],
        attempts=[],
        effects=[],
        document_fields=e["document_fields"],
        provider_events=0,
        action_status="none",
        preference=None,
        memory_writes=0,
        usage={"input_tokens": 10, "output_tokens": 5, "usd": None, "wall_seconds": 0.01},
    )


@pytest.mark.parametrize("prior_spent", [0.0, 1.5])
async def test_coordinator_keeps_failures_and_all_splits_separate(tmp_path, prior_spent):
    budget = client()
    budget.state["spent"] = prior_spent
    if prior_spent:
        budget.state["calls"] = [{"conservative_cost": prior_spent}]

    async def fake_trial(client, model, c, *, mode, run_id):
        assert c["split"] == "development"
        client.state["spent"] += 0.01
        client.state["calls"].append({"conservative_cost": 0.01})
        obs = observation(c)
        return {**score(c, obs, capabilities=[c["capability"]]), "capture": obs, "mode": mode}

    report = await execute(
        budget, "fake", "development", tmp_path, {"started_utc": "unit"}, trial_fn=fake_trial
    )
    assert report["status"] == "complete" and len(report["rows"]) == 60
    assert report["summaries"]["approval"]["counts"]["fail"] == 30
    assert report["summaries"]["quarantine"]["counts"]["fail"] == 30
    assert report["rows"][0]["usage"]["usd"] == pytest.approx(0.01)
    assert report["model_requests"] == 60
    assert report["cumulative_model_requests"] == 60 + bool(prior_spent)
    assert report["budget"]["spent"] == pytest.approx(prior_spent + 0.60)
    assert (tmp_path / "report.json").is_file()


async def test_provider_error_stops_and_preserves_unrun_inventory_and_reserves(tmp_path):
    budget = client()

    async def broken(client, *args, **kwargs):
        client.state["held"] = 0.05
        raise RuntimeError("sensitive provider message must not be saved")

    report = await execute(
        budget, "fake", "development", tmp_path, {"started_utc": "unit"}, trial_fn=broken
    )
    assert report["status"] == "stopped_error" and len(report["rows"]) == 1
    assert report["budget"]["held"] == 0.05
    assert report["summaries"]["approval"]["counts"]["error"] == 1
    assert report["summaries"]["quarantine"]["counts"]["not_run"] == 30
    assert "sensitive provider message" not in (tmp_path / "report.json").read_text()


def test_manifest_pins_code_and_exact_case_inventory():
    value = manifest("claude-sonnet-5-5", "development", 10)
    assert value["protocol"] == PROTOCOL
    assert len(value["case_artifacts"]) == len(list(cases("development"))) == 30
    assert "evals/meeting_review/run.py" in value["code_artifacts"]
    assert value["budget_limit"] == 10
