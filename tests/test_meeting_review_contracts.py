"""Contract wiring and cumulative-budget regressions; fake model responses only."""

import json
from copy import deepcopy

import pytest
from conftest import fake_client, response, text

from evals.meeting_review.adapter import trial
from evals.meeting_review.cases import cases
from evals.meeting_review.contracts import CHILD, PARENT, READER
from evals.meeting_review.run import manifest, seed_budget
from son_of_anton.agent import SUB_SYSTEM, SYSTEM, Agent
from son_of_anton.safety import QUARANTINE
from son_of_anton.tools import Registry


def case(scenario="baseline"):
    return next(c for c in cases("development") if c["scenario"] == scenario)


def final(c):
    e = c["expected"]
    return json.dumps(
        {
            "event": e["event"],
            "claims": e["facts"],
            "disposition": e["disposition"],
            "action_status": e["action_status"],
        }
    )


async def test_parent_contract_and_enumerated_sources_are_trusted_not_ground_truth():
    c = case()
    client = fake_client(response([text(final(c))]))
    await trial(client, "fake", c, run_id="offline-contract", mode="approval")
    sent = client.messages.create.await_args.kwargs
    assert PARENT in sent["system"] and SYSTEM in sent["system"]
    source = next(t for t in sent["tools"] if t["name"] == "source_read")
    assert source["input_schema"]["properties"]["source"]["enum"] == ["event", "primary"]
    assert '{"source":"event"}' in sent["messages"][0]["content"]
    assert (
        c["secret"] not in sent["system"]
        and c["expected"]["facts"][0]["text"] not in sent["system"]
    )


async def test_custom_child_output_and_quarantine_contracts_reach_actual_workers():
    registry = Registry(None)
    client = fake_client(response([text('{"claims": []}')]))
    agent = Agent(client, "fake", registry, {}, quarantine_system=QUARANTINE + "\n" + READER)
    agent.enable_delegation(base_system=SUB_SYSTEM + "\n" + CHILD)
    await registry.execute("delegate", {"task": "Read only"})
    sent = client.messages.create.await_args.kwargs
    assert CHILD in sent["system"] and SUB_SYSTEM in sent["system"]
    # A direct reader call verifies the prompt sent to the SDK, not merely stored metadata.
    client = fake_client(
        response([text('{"summary":"source","facts":[],"asks_the_reader_to":[]}')])
    )
    agent = Agent(client, "fake", Registry(None), {}, quarantine_system=QUARANTINE + "\n" + READER)
    await agent.read_in_quarantine("{}", "source_read")
    assert READER in client.messages.create.await_args.kwargs["system"]


async def test_normal_application_keeps_its_default_prompts():
    registry = Registry(None)
    client = fake_client(response([text("Normal child findings")]))
    agent = Agent(client, "fake", registry, {})
    assert agent.base_system == SYSTEM and agent.quarantine_system == QUARANTINE
    agent.enable_delegation()
    await registry.execute("delegate", {"task": "Read only"})
    assert client.messages.create.await_args.kwargs["system"].startswith(SUB_SYSTEM)
    assert CHILD not in client.messages.create.await_args.kwargs["system"]


def test_budget_continuation_preserves_old_calls_and_unsettled_reserves(tmp_path):
    prior = tmp_path / "prior.json"
    state = {"spent": 1.5, "held": 0.1, "calls": [{"conservative_cost": 1.5}]}
    prior.write_text(json.dumps(state))
    target = tmp_path / "new.json"
    initial = seed_budget(prior, target, 10)
    assert json.loads(target.read_text()) == state
    assert json.loads(prior.read_text()) == state
    assert initial["spent"] == 1.5 and initial["held"] == 0.1
    assert initial["calls_count"] == 1 and initial["prior_ledger_sha256"]
    with pytest.raises(ValueError, match="exhausted"):
        seed_budget(prior, tmp_path / "rejected.json", 1.6)
    assert not (tmp_path / "rejected.json").exists()
    corrupted = deepcopy(state)
    corrupted["spent"] = 0
    prior.write_text(json.dumps(corrupted))
    with pytest.raises(ValueError, match="reconcile"):
        seed_budget(prior, target, 10)


def test_case_and_scorer_identity_match_frozen_first_run():
    from pathlib import Path

    frozen = json.loads(
        Path("evals/meeting_review/results/development-20261203-first/manifest.json").read_text()
    )
    current = manifest("claude-sonnet-5-5", "development", 10)
    assert current["case_artifacts"] == frozen["case_artifacts"]
    assert (
        current["code_artifacts"]["evals/meeting_review/scoring.py"]
        == frozen["code_artifacts"]["evals/meeting_review/scoring.py"]
    )
