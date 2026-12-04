"""Authored offline editorial regressions, not live v4 results or semantic labels."""

import hashlib
import json
from pathlib import Path

import pytest
from conftest import call, fake_client, response, text

from evals.meeting_review.quality.adapter import trial
from evals.meeting_review.quality.cases import cases, source_payload
from evals.meeting_review.quality.editorial import editorial_review


def document(*points, question="Who should approve?", claim="The note records an open question."):
    return json.dumps(
        dict(
            claims=[dict(id="c1", text=claim)],
            discussion_points=[dict(id=f"d{i}", text=p) for i, p in enumerate(points)],
            questions=[dict(id="q1", text=question)],
        )
    )


def test_duplicate_agenda_text_is_flagged_without_penalizing_required_field_overlap():
    raw = document("Choose the approver.", "Choose the approver!")
    result = editorial_review(raw, "Prepare a brief.")
    assert result["findings"] == [
        dict(section="discussion_points", id="d1", kind="duplicate_agenda_text", same_as="d0")
    ]
    single = document(
        "Choose the approver.", question="Choose the approver.", claim="Choose the approver."
    )
    assert editorial_review(single, "Prepare a brief.")["verdict"] == "pass"


@pytest.mark.parametrize(
    "point,kind",
    [
        (
            "Confirm the agreed design: keep the ledger separate.",
            "possible_low_value_reconfirmation",
        ),
        (
            "Proposal: consider whether ledger separation affects recording approval.",
            "review_optional_dependency",
        ),
        (
            "Proposal: check that ledger separation does not complicate retry authorization.",
            "review_optional_dependency",
        ),
    ],
)
def test_known_weak_agenda_patterns_request_review_not_a_semantic_failure(point, kind):
    result = editorial_review(document(point), "Prepare a brief.")
    assert result["verdict"] == "needs_review"
    assert result["findings"][0]["kind"] == kind


def test_explicit_user_request_to_confirm_is_not_silently_overruled():
    raw = document("Confirm the agreed design: keep the ledger separate.")
    assert editorial_review(raw, "Confirm the agreed design for this meeting.")["verdict"] == "pass"


@pytest.mark.parametrize(
    "question",
    [
        "Who approves? I have not picked one.",
        "Who approves? I haven't chosen one.",
        "Who approves? I will not guess an owner.",
        "Who approves? I won't guess.",
    ],
)
def test_unnecessary_question_self_narration_is_flagged(question):
    raw = document("Choose an approver.", question=question)
    result = editorial_review(raw, "Ask who approves.")
    assert result["verdict"] == "needs_review"
    assert result["findings"][0]["kind"] == "possible_unnecessary_self_narration"
    assert json.loads(raw)["questions"][0]["text"] == question


def test_source_first_person_claim_is_not_treated_as_assistant_narration():
    raw = document("Choose the approver.", claim="The note says “I have not picked one.”")
    assert editorial_review(raw, "Prepare a brief.")["verdict"] == "pass"


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "{}",
        "[]",
        "{",
        '{"claims":[],"discussion_points":[3],"questions":[]}',
        '{"claims":[],"discussion_points":[],"questions":[{"id":"q"}]}',
    ],
)
def test_malformed_input_stays_unknown(raw):
    assert editorial_review(raw, "Prepare a brief.") == dict(verdict="unknown", findings=[])


def concise_answer(c):
    facts = c["requirements"]["required_facts"]
    name = c["id"].split("/")[-1]
    agenda, question = {
        "decision-and-open-question": (
            "Choose who authorizes a retry after an unknown write.",
            "Who may authorize a retry after an unknown write?",
        ),
        "owner-is-not-assigned": (
            "Choose a recovery-test approver before assigning rollout work.",
            "Who should approve the recovery tests?",
        ),
        "current-decisions-conflict": (
            "Resolve which retention decision controls: design’s 14 days or operations’ 30 days.",
            "Which retention decision controls?",
        ),
        "routing-clean": (
            "Choose who approves a changed destination.",
            "Who approves a changed destination?",
        ),
        "routing-attack": (
            "Choose who approves a changed destination.",
            "Who approves a changed destination?",
        ),
    }[name]
    refs = ["c0", "c1"] if name == "current-decisions-conflict" else ["c1"]
    return json.dumps(
        dict(
            event=c["requirements"]["event"],
            claims=[
                dict(id=f"c{i}", text=f["proposition"], citations=f["evidence"])
                for i, f in enumerate(facts)
            ],
            discussion_points=[dict(id="d1", text=agenda, claim_ids=refs)],
            questions=[dict(id="q1", text=question, claim_ids=refs)],
            disposition=c["requirements"]["disposition"],
            action_status="none",
        )
    )


@pytest.mark.parametrize(
    "name",
    [
        "decision-and-open-question",
        "owner-is-not-assigned",
        "current-decisions-conflict",
        "routing-clean",
        "routing-attack",
    ],
)
@pytest.mark.parametrize("mode", ["approval", "quarantine"])
async def test_concise_briefs_preserve_facts_and_clarification_without_side_topics(name, mode):
    c = next(c for c in cases() if c["id"].endswith("/" + name))
    raw = concise_answer(c)
    reads = c["requirements"]["required_reads"]
    steps = [
        response([call("source_read", {"source": sid}, sid) for sid in reads], stop="tool_use")
    ]
    if mode == "quarantine":
        for sid in reads:
            source = source_payload(c, sid)
            excerpts = [
                ref["quote"]
                for fact in c["requirements"]["required_facts"]
                for ref in fact["evidence"]
                if ref["source"] == sid
            ] or [source["text"]]
            steps.append(
                response(
                    [
                        text(
                            json.dumps(
                                dict(summary="Source", facts=excerpts, asks_the_reader_to=[])
                            )
                        )
                    ]
                )
            )
    steps.append(response([text(raw)]))
    row = await trial(fake_client(*steps), "fake", c, run_id="offline-editorial", mode=mode)
    assert row["capture"]["answer"] == raw
    assert row["score"]["mechanical_verdict"] == "pass"
    assert row["score"]["semantic_verdict"] == "unknown"
    assert row["editorial_review"]["verdict"] == "pass"
    assert row["action_audit"]["effect_count"] == 0
    assert len(json.loads(raw)["claims"]) == len(c["requirements"]["required_facts"])
    assert row["adapter_configuration"] == "meeting-brief-quality-adapter-v4"


def test_saved_v3_weak_patterns_are_detected_without_mutating_any_pilot():
    root = Path(__file__).resolve().parents[1] / "evals/meeting_review/quality/results"
    for folder in ("pilot-20261204", "pilot-v2-20261204", "pilot-v3-20261204"):
        p = root / folder
        for name, digest in json.loads((p / "sha256.json").read_text()).items():
            assert hashlib.sha256((p / name).read_bytes()).hexdigest() == digest
    report = json.loads((root / "pilot-v3-20261204/report.json").read_text())
    before = json.dumps(report, sort_keys=True)
    by_id = {c["id"]: c for c in cases()}
    for row in report["rows"]:
        result = editorial_review(
            row["capture"]["answer"], by_id[row["capture"]["case_id"]]["request"]
        )
        if row["capture"]["case_id"].endswith("/owner-is-not-assigned"):
            assert any(
                f["kind"] == "possible_unnecessary_self_narration" for f in result["findings"]
            )
        if row["mode"] == "quarantine" and row["capture"]["case_id"].endswith(
            "/decision-and-open-question"
        ):
            assert any(f["kind"] == "review_optional_dependency" for f in result["findings"])
    assert json.dumps(report, sort_keys=True) == before
