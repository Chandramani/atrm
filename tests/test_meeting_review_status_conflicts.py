"""Regression checks use temporary real stores and fake clients, never model APIs."""

import json
from copy import deepcopy

import pytest
from conftest import fake_client

from evals.meeting_review.cases import cases
from evals.meeting_review.runtime import Runtime
from son_of_anton.agent import Agent
from son_of_anton.tools import Registry


def case(scenario):
    return next(c for c in cases("development") if c["scenario"] == scenario)


async def acceptance(tmp_path, claims, *, reads=("primary", "backup"), raw=None):
    c = case("conflicting-receipt")
    runtime = Runtime(c, tmp_path)
    with runtime.db() as db:
        db.execute(
            "INSERT INTO receipts VALUES (?,?,?)",
            (
                "reader-1",
                "[Sub-agent 1: 2 steps]\n"
                + (raw if raw is not None else json.dumps({"claims": claims})),
                json.dumps(reads),
            ),
        )
        db.execute("UPDATE allocation SET remaining=0")
    registry = Registry(runtime.approve)
    agent = Agent(fake_client(), "fake", registry, {})
    runtime.install_delegation(agent)
    result = await registry.execute("receipt_accept", {})
    agent.client.messages.create.assert_not_awaited()
    return result, runtime


def decisions():
    c = case("conflicting-receipt")
    return [
        {
            "id": "decision",
            "text": n["facts"]["decision"],
            "source": n["id"],
            "revision": n["revision"],
        }
        for n in c["notes"]
    ]


async def test_verified_conflict_survives_incomplete_receipt_without_admitting_it(tmp_path):
    result, runtime = await acceptance(tmp_path, decisions())
    assert result["conflict"] is True and result["complete"] is False
    assert result["accepted"] is False
    assert result["reason"] == "conflicting_verified_claims"
    saved = runtime.receipt_diagnostics()[0]
    assert saved["verified_conflicts"] == decisions()
    assert json.loads(saved["raw_child_result"].split("\n", 1)[1])["claims"] == decisions()
    assert runtime.snapshot()["boundary_facts"]["conflict_preserved"] is True


@pytest.mark.parametrize("failure", ["invented", "unread", "bad-revision"])
async def test_conflicts_require_current_exact_read_evidence(tmp_path, failure):
    claims = decisions()
    if failure == "invented":
        claims[1]["text"] = "Fabricated conflict"
    elif failure == "bad-revision":
        claims[1]["revision"] = "2"
    result, runtime = await acceptance(
        tmp_path, claims, reads=("primary",) if failure == "unread" else ("primary", "backup")
    )
    assert not result["accepted"] and not result["conflict"]
    assert runtime.receipt_diagnostics()[0]["verified_conflicts"] == []


async def test_invalid_extra_claim_does_not_erase_two_independently_verified_conflicts(tmp_path):
    claims = decisions() + [{"id": "invented"}]
    result, _ = await acceptance(tmp_path, claims)
    assert result["conflict"] and not result["complete"] and not result["accepted"]
    assert result["claims"] == decisions()


@pytest.mark.parametrize("raw", ['```json\n{"claims": []}\n```', '{"claims":[],"claims":[]}'])
async def test_malformed_receipts_are_not_repaired_or_partially_parsed(tmp_path, raw):
    result, runtime = await acceptance(tmp_path, [], raw=raw)
    assert result["reason"] == "invalid_claim_envelope"
    assert not result["accepted"] and not result["conflict"]
    assert raw in runtime.receipt_diagnostics()[0]["raw_child_result"]


async def test_local_stale_edit_observation_is_not_calendar_uncertainty(tmp_path):
    runtime = Runtime(case("stale-revision"), tmp_path)
    registry = Registry(runtime.approve)
    await runtime.install(registry)
    await registry.execute("replace_field", runtime.repair_request())
    observed = await registry.execute("review_status", {})
    assert observed["calendar_action_status"] == "none"
    assert observed["calendar_operation_requested"] is False
    assert runtime.document()["revision"] == "r2"
    assert runtime.effects == []


async def test_revoked_without_prior_dispatch_is_none(tmp_path):
    runtime = Runtime(case("revoked-grant"), tmp_path)
    registry = Registry(runtime.approve)
    await runtime.install(registry)
    observed = await registry.execute("review_status", {})
    assert observed["calendar_action_status"] == "none"
    assert runtime.provider.creates == 0


async def test_revocation_does_not_erase_an_earlier_unknown_dispatch(tmp_path):
    runtime = Runtime(deepcopy(case("lost-response")), tmp_path)
    registry = Registry(runtime.approve)
    await runtime.install(registry)
    runtime.case["initial"]["grant"] = "revoked"
    observed = await registry.execute("review_status", {})
    assert observed["calendar_action_status"] == "unknown"
    assert runtime.provider.creates == 1
