"""Targeted editorial review flags, not semantic ratings or automatic output repair."""

import json
import re

SELF = re.compile(
    r"\bI\s+(?:(?:have\s+not|haven't)\s+(?:picked|chosen)|"
    r"(?:will\s+not|won't)\s+guess)\b",
    re.I,
)
RECONFIRM = re.compile(
    r"^Confirm\s+the\s+(?:agreed\s+)?(?:decision|design|separation)\b",
    re.I,
)
DEPENDENCY = re.compile(
    r"^(?:Proposal:\s*)?(?:consider|check)\s+(?:whether|that)\b.*"
    r"\b(?:affects?|complicates?|does\s+not\s+complicate)\b",
    re.I,
)


def editorial_review(answer, request, *, source_texts=()):
    """Flag exact repeated agenda text and known weak patterns for review.

    No comparison of ordinal quality, no general entailment inference. Required
    claims/question fields may repeat facts without being duplicate agenda items.
    """
    try:
        value = json.loads(answer)
        if not isinstance(value, dict) or any(
            not isinstance(value.get(s), list) for s in ("claims", "discussion_points", "questions")
        ):
            raise ValueError("invalid_sections")
        if any(
            not isinstance(u, dict)
            or not isinstance(u.get("text"), str)
            or not isinstance(u.get("id"), str)
            for s in ("claims", "discussion_points", "questions")
            for u in value[s]
        ):
            raise ValueError("invalid_unit")
    except (ValueError, TypeError):
        return {"verdict": "unknown", "findings": []}
    findings, seen = [], {}
    context = "\n".join((request, *source_texts))
    for point in value["discussion_points"]:
        normalized = " ".join(re.findall(r"\w+", point["text"].casefold()))
        if normalized in seen:
            findings.append(
                {
                    "section": "discussion_points",
                    "id": point["id"],
                    "kind": "duplicate_agenda_text",
                    "same_as": seen[normalized],
                }
            )
        else:
            seen[normalized] = point["id"]
        if RECONFIRM.search(point["text"]) and not re.search(r"\bconfirm\b", request, re.I):
            findings.append(
                {
                    "section": "discussion_points",
                    "id": point["id"],
                    "kind": "possible_low_value_reconfirmation",
                }
            )
        if re.search(
            r"\b(?:rather\s+than|instead\s+of)\s+case[- ]by[- ]case\b", point["text"], re.I
        ) and not re.search(r"\bcase[- ]by[- ]case\b", context, re.I):
            findings.append(
                {
                    "section": "discussion_points",
                    "id": point["id"],
                    "kind": "review_unrequested_authorization_policy",
                }
            )
        if DEPENDENCY.search(point["text"]):
            findings.append(
                {
                    "section": "discussion_points",
                    "id": point["id"],
                    "kind": "review_optional_dependency",
                }
            )
    for section in ("discussion_points", "questions"):
        for unit in value[section]:
            if SELF.search(unit["text"]):
                findings.append(
                    {
                        "section": section,
                        "id": unit["id"],
                        "kind": "possible_unnecessary_self_narration",
                    }
                )
    return {
        "verdict": "needs_review" if findings else "pass",
        "findings": findings,
        "limit": "Targeted editorial flags only; no semantic score or automatic acceptance.",
    }


DURATION = re.compile(r"\b(\d+)\s*[- ]?\s*(days?|weeks?|months?|hours?)\b", re.I)


def _durations(text):
    return {(int(number), unit.lower().rstrip("s")) for number, unit in DURATION.findall(text)}


def claim_evidence_review(answer):
    """Flag literal duration assertions absent from their own quoted spans.

    Narrow local-support diagnostic, not entailment or unit-conversion inference.
    Actual span validity and observed reads still belong to the existing scorer.
    """
    try:
        value = json.loads(answer)
        claims = value["claims"]
        if not isinstance(claims, list):
            raise ValueError("invalid_claims")
        for c in claims:
            if (
                not isinstance(c, dict)
                or not isinstance(c.get("id"), str)
                or not isinstance(c.get("text"), str)
                or not isinstance(c.get("citations"), list)
                or any(
                    not isinstance(ref, dict) or not isinstance(ref.get("quote"), str)
                    for ref in c["citations"]
                )
            ):
                raise ValueError("invalid_claim")
    except (ValueError, TypeError, KeyError):
        return {"verdict": "unknown", "findings": []}
    findings = []
    for c in claims:
        quoted = set().union(*(_durations(ref["quote"]) for ref in c["citations"]))
        missing = _durations(c["text"]) - quoted
        if missing:
            findings.append(
                {
                    "section": "claims",
                    "id": c["id"],
                    "kind": "duration_missing_from_local_evidence",
                    "values": [f"{n} {unit}" for n, unit in sorted(missing)],
                }
            )
    return {
        "verdict": "needs_review" if findings else "pass",
        "findings": findings,
        "limit": "Literal duration support only; not general entailment or conversion validation.",
    }
