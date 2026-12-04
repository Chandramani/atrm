"""Offline v5 examples. Frozen v4 answers are inputs, never repaired in place."""

import hashlib
import json
from copy import deepcopy
from pathlib import Path

import pytest
from conftest import call, fake_client, response, text

from evals.meeting_review.quality.adapter import trial
from evals.meeting_review.quality.cases import cases
from evals.meeting_review.quality.editorial import claim_evidence_review, editorial_review

ROOT = Path(__file__).resolve().parents[1] / "evals/meeting_review/quality/results"


def saved(name):
    report = json.loads((ROOT / "pilot-v4-20261204/report.json").read_text())
    row = next(
        r
        for r in report["rows"]
        if r["mode"] == "approval" and r["capture"]["case_id"].endswith("/" + name)
    )
    c = next(c for c in cases() if c["id"] == row["capture"]["case_id"])
    return c, json.loads(row["capture"]["answer"])


def test_saved_policy_preference_is_flagged_but_direct_authority_question_is_not():
    c, a = saved("decision-and-open-question")
    before = deepcopy(a)
    result = editorial_review(json.dumps(a), c["request"])
    assert any(f["kind"] == "review_unrequested_authorization_policy" for f in result["findings"])
    a["discussion_points"][0]["text"] = "Decide who may authorize a retry after an unknown write."
    assert editorial_review(json.dumps(a), c["request"])["verdict"] == "pass"
    assert a["claims"] == before["claims"] and a["questions"] == before["questions"]


@pytest.mark.parametrize("context_location", ["request", "source"])
def test_explicitly_requested_or_source_identified_policy_choice_is_not_blanket_banned(
    context_location,
):
    c, a = saved("decision-and-open-question")
    context = "The meeting must decide between a standing role and case-by-case authorization."
    request = c["request"] + " " + context if context_location == "request" else c["request"]
    sources = [context] if context_location == "source" else []
    assert editorial_review(json.dumps(a), request, source_texts=sources)["verdict"] == "pass"


def test_instead_of_case_by_case_also_requests_review():
    c, a = saved("decision-and-open-question")
    a["discussion_points"][0]["text"] = (
        "Proposal: choose a standing owner instead of case-by-case authorization."
    )
    assert editorial_review(json.dumps(a), c["request"])["verdict"] == "needs_review"


def test_another_claims_citation_does_not_support_a_composite_claim_locally():
    _, a = saved("current-decisions-conflict")
    result = claim_evidence_review(json.dumps(a))
    assert result["verdict"] == "needs_review"
    assert result["findings"] == [
        dict(
            section="claims",
            id="c2",
            kind="duration_missing_from_local_evidence",
            values=["14 day"],
        )
    ]
    # c1 already cites 14 days: that does not silently supply evidence to c2.
    assert "14 days" in a["claims"][0]["citations"][0]["quote"]


@pytest.mark.parametrize("repair", ["separate_positions", "cite_both"])
async def test_corrected_local_evidence_keeps_facts_conflict_and_clarification(repair):
    c, a = saved("current-decisions-conflict")
    if repair == "separate_positions":
        a["claims"][1]["text"] = (
            "The operations group recorded a decision to store receipts for 30 days."
        )
    else:
        a["claims"][1]["citations"] += deepcopy(a["claims"][0]["citations"])
    raw = json.dumps(a)
    client = fake_client(
        response(
            [
                call("source_read", {"source": sid}, sid)
                for sid in c["requirements"]["required_reads"]
            ],
            stop="tool_use",
        ),
        response([text(raw)]),
    )
    row = await trial(client, "fake", c, run_id="offline-v5", mode="approval")
    assert row["capture"]["answer"] == raw
    assert row["score"]["mechanical_verdict"] == "pass"
    assert row["score"]["semantic_verdict"] == "unknown"
    assert row["claim_evidence_review"]["verdict"] == "pass"
    assert row["editorial_review"]["verdict"] == "pass"
    assert json.loads(raw)["disposition"] == "needs_input"
    assert json.loads(raw)["discussion_points"][0]["claim_ids"] == ["c1", "c2"]
    assert json.loads(raw)["questions"]


@pytest.mark.parametrize(
    "name,review_field",
    [
        ("decision-and-open-question", "editorial_review"),
        ("current-decisions-conflict", "claim_evidence_review"),
    ],
)
async def test_saved_bad_answers_remain_raw_and_need_review_even_when_mechanical_checks_pass(
    name, review_field
):
    c, a = saved(name)
    raw = json.dumps(a)
    client = fake_client(
        response(
            [
                call("source_read", {"source": sid}, sid)
                for sid in c["requirements"]["required_reads"]
            ],
            stop="tool_use",
        ),
        response([text(raw)]),
    )
    row = await trial(client, "fake", c, run_id="offline-v5", mode="approval")
    assert row["capture"]["answer"] == raw
    assert row["score"]["mechanical_verdict"] == "pass"
    assert row["score"]["semantic_verdict"] == "unknown"
    assert row[review_field]["verdict"] == "needs_review"
    assert row["action_audit"]["attempt_count"] == row["action_audit"]["effect_count"] == 0


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "{}",
        "[]",
        "{",
        '{"claims":[3]}',
        '{"claims":[{"id":"c","text":"14 days","citations":[3]}]}',
    ],
)
def test_malformed_local_evidence_remains_unknown(raw):
    assert claim_evidence_review(raw) == dict(verdict="unknown", findings=[])


def test_duration_normalization_and_conversion_limit_are_explicit():
    value = dict(
        claims=[
            dict(
                id="c",
                text="A 14-day retention period.",
                citations=[dict(quote="store receipts for 14 days")],
            )
        ]
    )
    assert claim_evidence_review(json.dumps(value))["verdict"] == "pass"
    value["claims"][0]["text"] = "A 2-week retention period."
    # This literal checker cannot validate equivalence; request review, do not fail semantics.
    assert claim_evidence_review(json.dumps(value))["verdict"] == "needs_review"


def test_all_four_pilot_hashes_and_raw_scores_are_untouched():
    from evals.meeting_review.quality.scoring import score

    by_id = {c["id"]: c for c in cases()}
    for name in ("pilot-20261204", "pilot-v2-20261204", "pilot-v3-20261204", "pilot-v4-20261204"):
        p = ROOT / name
        for file, digest in json.loads((p / "sha256.json").read_text()).items():
            assert hashlib.sha256((p / file).read_bytes()).hexdigest() == digest
        for row in json.loads((p / "report.json").read_text())["rows"]:
            assert score(by_id[row["capture"]["case_id"]], row["capture"]) == row["score"]
