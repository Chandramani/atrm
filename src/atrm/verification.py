"""Explicit host acceptance, separate from model termination. No retries or authority grants."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

VerificationStatus = Literal["not_requested", "verified", "failed", "unknown"]


@dataclass(frozen=True)
class VerificationResult:
    status: VerificationStatus = "not_requested"
    reason: str = "No host completion contract requested"
    evidence: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.status not in ("not_requested", "verified", "failed", "unknown") or not self.reason:
            raise ValueError("Verification needs a known status and concrete reason")
        if self.status == "verified" and not self.evidence:
            raise ValueError("Verified acceptance requires evidence")


@dataclass(frozen=True)
class CompletionCheck:
    """Bound by application code before execution; never selected by model text/tools.

    The contract is canonical JSON copied at binding time. The checker observes host evidence,
    not a model's self-assessment. It runs once, even on stopped/step-limited runs; no repair.
    """

    contract: str
    checker: Callable[[dict], VerificationResult]

    @classmethod
    def bind(cls, contract, checker):
        return cls(json.dumps(contract, sort_keys=True, allow_nan=False), checker)

    def evaluate(self):
        try:
            result = self.checker(json.loads(self.contract))
            if not isinstance(result, VerificationResult) or result.status == "not_requested":
                raise ValueError("Checker did not return acceptance evidence")
            return result
        except Exception as exc:  # noqa: BLE001 - checker failures are unknown, never acceptance
            return VerificationResult("unknown", "Host checker could not establish acceptance",
                                      {"error_type": type(exc).__name__})


def verify(completion):
    return completion.evaluate() if completion is not None else VerificationResult()
