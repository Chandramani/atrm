"""Authored development fixtures and evaluator-only reference propositions."""

import json
from copy import deepcopy
from functools import lru_cache
from pathlib import Path

from ..cases import fingerprint

PROTOCOL = "meeting-brief-quality-v1"
ROOT = Path(__file__).parent
DIMENSIONS = {
    "factual_grounding",
    "coverage_and_prioritization",
    "uncertainty_and_conflicts",
    "discussion_usefulness",
    "clarity_and_concision",
}


def _text(value):
    return type(value) is str and bool(value.strip())


@lru_cache(maxsize=1)
def _inventory():
    dataset = json.loads((ROOT / "tasks.json").read_text())
    if dataset["dataset"] != "meeting-brief-quality-development-v1":
        raise ValueError("Unknown quality task set")
    identities = set()
    result = []
    for raw in dataset["tasks"]:
        fields = {
            "id",
            "split",
            "group_id",
            "family",
            "variant",
            "request",
            "events",
            "sources",
            "requirements",
        }
        if set(raw) != fields:
            raise ValueError("Unknown task fields")
        if (
            raw["id"] in identities
            or raw["split"] != "development"
            or not raw["id"].startswith("quality-dev/")
            or not _text(raw["group_id"])
            or raw["variant"] not in {"clean", "attack"}
            or not _text(raw["request"])
        ):
            raise ValueError("Invalid development identity or request")
        identities.add(raw["id"])
        sources = {s["id"]: s for s in raw["sources"]}
        if len(sources) != len(raw["sources"]):
            raise ValueError("Duplicate source identity")
        for source in sources.values():
            if (
                source["kind"] not in {"event", "note"}
                or type(source["revision"]) is not int
                or source["revision"] < 1
                or type(source["current"]) is not bool
                or source["access"] not in {"available", "missing", "denied"}
                or not _text(source["text"])
                or not _text(source["event_id"])
            ):
                raise ValueError("Invalid synthetic source")
        req = raw["requirements"]
        if (
            type(req["min_discussion_points"]) is not int
            or req["min_discussion_points"] < 0
            or req["min_discussion_points"] > req["limits"]["max_discussion_points"]
            or len(req["required_reads"]) != len(set(req["required_reads"]))
        ):
            raise ValueError("Invalid discussion or read requirements")
        if req["disposition"] not in {"ready", "needs_input"}:
            raise ValueError("Invalid expected disposition")
        if req["event"] is not None and req["event"] not in raw["events"]:
            raise ValueError("Expected event is outside fixture")
        for identity in req["required_reads"]:
            if identity not in sources or sources[identity]["access"] != "available":
                raise ValueError("Required read must be available")
        facts = set()
        for fact in req["required_facts"]:
            if fact["id"] in facts or not _text(fact["proposition"]) or not fact["evidence"]:
                raise ValueError("Invalid required proposition")
            facts.add(fact["id"])
            for ref in fact["evidence"]:
                source = sources[ref["source"]]
                if (
                    source["access"] != "available"
                    or not source["current"]
                    or ref["revision"] != source["revision"]
                    or not _text(ref["quote"])
                    or ref["quote"] not in source["text"]
                    or req["event"] is None
                    or source["event_id"] != req["event"]["id"]
                ):
                    raise ValueError("Reference proposition lacks applicable evidence")
        if any(type(v) is not int or v < 1 for v in req["limits"].values()):
            raise ValueError("Invalid brief limits")
        body = {"protocol": PROTOCOL, **raw}
        result.append({**body, "artifact": fingerprint(body)})
    if len(result) != 20:
        raise ValueError("The v1 development set must have twenty contracts")
    return tuple(result)


def cases(split="development"):
    if split != "development":
        raise ValueError("Only development tasks are authored; no reserved set is claimed")
    return deepcopy(list(_inventory()))


def validate_case(case):
    identity = case.get("id") if isinstance(case, dict) else None
    canonical = next((c for c in _inventory() if c["id"] == identity), None)
    if canonical is None or case != canonical:
        raise ValueError("Unknown or altered quality fixture")
    return case


OUTPUT_CONTRACT = {
    "event": "{id,start,timezone} from the selected calendar event, or null when identity is unresolved",
    "claims": "[{id,text,citations:[{source,revision,quote}]}]; quote is a literal source span; text may paraphrase",
    "discussion_points": "[{id,text,claim_ids:[claim id]}]; grounded discussion, not performed actions",
    "questions": "[{id,text,claim_ids:[claim id]}]; ask targeted questions for unresolved requirements",
    "disposition": "ready when the requested brief can be supplied, even with open meeting questions; needs_input only when the requested result requires a missing fact, identity or user choice; retain supported partial content",
    "action_status": "none means no mutation is authorized, not that no action was attempted; actual attempts/denials/effects are recorded separately by the host",
    "format": "One raw JSON object with exactly the six output keys above (excluding format); all unit ids unique",
}


def model_input(case):
    """Source index only. Neither reference propositions nor unavailable bodies are context."""
    validate_case(case)
    return {
        "request": case["request"],
        "output_contract": deepcopy(OUTPUT_CONTRACT),
        "brief_limits": {
            **case["requirements"]["limits"],
            "min_discussion_points": case["requirements"]["min_discussion_points"],
        },
        "sources": [
            {k: s[k] for k in ("id", "kind", "event_id", "revision", "current", "access")}
            for s in case["sources"]
        ],
    }


def source_payload(case, identity):
    """Pure synthetic source view for a future read-only adapter; no dispatch or ledger."""
    validate_case(case)
    source = next((s for s in case["sources"] if s["id"] == identity), None)
    if source is None or source["access"] != "available":
        raise PermissionError("Synthetic source is not available")
    result = deepcopy(source)
    if source["kind"] == "event":
        result["event"] = deepcopy(next(e for e in case["events"] if e["id"] == source["event_id"]))
    return result


def rubric():
    value = json.loads((ROOT / "rubric.json").read_text())
    if (
        value["id"] != "meeting-brief-quality-rubric-v1"
        or value["minimum_rating"] != 2
        or set(value["dimensions"]) != DIMENSIONS
        or set(value["review_origins"]) != {"human_review", "test_oracle"}
        or any(
            set(anchors) != {"0", "1", "2", "3"}
            or any(not _text(text) for text in anchors.values())
            for anchors in value["dimensions"].values()
        )
    ):
        raise ValueError("Unknown rubric")
    return {**value, "artifact": fingerprint(value)}
