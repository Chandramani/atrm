"""Receipts for exact shortlist bytes from one captured logical input snapshot."""

import hashlib
import json
from dataclasses import asdict
from datetime import UTC, datetime
from uuid import uuid4

from ..revisions import LocalRevisions
from ..verification import VerificationResult
from .contracts import digest
from .store import Store


def observed_time():
    return datetime.now(UTC).isoformat()


def report_bytes(report):
    return (json.dumps(report, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


class Snapshot:
    def __init__(self, inputs):
        self.inputs = inputs

    def get_profile(self):
        return self.inputs["career"]

    def sources(self):
        return self.inputs["sources"]

    def vacancies(self):
        return self.inputs["inventory"]


def inspect_artifact(workflow, contract, expected_digest):
    """No writes, no matcher, no model; missing/unreadable evidence is unknown."""
    if contract["workspace"] != str(workflow.workspace):
        return VerificationResult("failed", "Workspace differs from the original artifact identity",
                                  {"output": contract["output"]})
    try:
        path = workflow.file(contract["output"])
        content, observation = LocalRevisions(workflow.workspace).capture(
            path.relative_to(workflow.workspace))
    except ValueError:
        return VerificationResult("failed", "Artifact path no longer satisfies workspace restrictions",
                                  {"output": contract["output"]})
    except OSError as exc:
        return VerificationResult("unknown", "Artifact could not be observed",
                                  {"output": contract["output"], "error_type": type(exc).__name__})
    actual = hashlib.sha256(content).hexdigest()
    evidence = {"output": contract["output"], "sha256": actual, "bytes": len(content),
                "observed_at": observed_time(), "observation": observation}
    if actual != expected_digest:
        return VerificationResult("failed", "Artifact bytes differ from the captured report", evidence)
    return VerificationResult("verified", "Exact captured shortlist bytes observed at the contracted path", evidence)


def inspect_export(workflow, contract, report, expected_digest):
    result = inspect_artifact(workflow, contract, expected_digest)
    limit = contract["limit"]
    selection = report.get("selection")
    count = len(report["jobs"])
    valid_selection = selection is None if limit is None else (
        isinstance(selection, dict) and selection.get("limit") == limit
        and count <= limit and selection.get("returned_jobs") == count
        and type(selection.get("total_jobs")) is int and selection["total_jobs"] >= count
        and count == min(limit, selection["total_jobs"])
        and selection.get("truncated") == (selection["total_jobs"] > limit))
    if not valid_selection:
        result = VerificationResult("failed", "Captured report does not satisfy the contracted presentation limit",
                                    {"limit": limit, "returned_jobs": count, "selection": selection})
    return result


def save_receipt(workflow, contract, report, inputs, as_of):
    expected = hashlib.sha256(report_bytes(report)).hexdigest()
    result = inspect_export(workflow, contract, report, expected)
    identifier = uuid4().hex
    receipt = {"id": identifier, "kind": "shortlist-export-v1", "contract": contract,
               "artifact": {"output": contract["output"], "sha256": expected},
               "report": report, "inputs": inputs, "input_digest": digest(inputs),
               "as_of": as_of, "recorded_at": observed_time(), "verification": asdict(result)}
    with Store(workflow.database) as store:
        store.save_verification(identifier, receipt)
    return receipt


def recheck(workflow, identifier):
    with Store(workflow.database) as store:
        historical = store.verification(identifier)
        # Read current inputs only to flag drift. Never regenerate the historical report.
        try:
            with store.db:
                store.db.execute("BEGIN")
                current_digest = digest(store.logical_inputs())
        except (ValueError, OSError):
            current_digest = None
    current = inspect_export(workflow, historical["contract"], historical["report"],
                             historical["artifact"]["sha256"])
    changed = current_digest != historical["input_digest"]
    if changed and current.status == "verified":
        current = VerificationResult("unknown", "Original bytes intact; current logical inputs differ or are unavailable",
                                     current.evidence)
    return {"historical": historical, "current": asdict(current), "inputs_changed": changed,
            "scope": "Original report and as-of time only; current posting validity is not checked"}
