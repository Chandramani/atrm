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


def editorial_review(answer, request):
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
