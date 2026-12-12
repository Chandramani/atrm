"""Shared local workflow for the offline CLI and approval-controlled agent tools."""

import json
import os
from datetime import UTC, datetime
from pathlib import Path

from ..tools import Taint
from .matching import shortlist
from .store import Store

MAX_BYTES = 5_000_000


def check_limit(limit):
    """A presentation limit is absent or a strictly positive int; bool is not a count."""
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError("Shortlist limit must be a positive integer")


class Workflow:
    def __init__(self, database, workspace):
        self.database, self.workspace = Path(database), Path(workspace).resolve()
        self.taint = Taint(self.database.parent / "taint.json")

    def file(self, name):
        candidate = self.workspace / name
        resolved = candidate.resolve()
        if (not resolved.is_relative_to(self.workspace) or candidate.is_symlink()
                or any(part.startswith(".") for part in resolved.relative_to(self.workspace).parts)):
            raise ValueError("Job input/output files must stay inside the workspace")
        return resolved

    def read(self, name):
        path = self.file(name)
        if path.stat().st_size > MAX_BYTES:
            raise ValueError("Job input exceeds 5 MB")
        return json.loads(path.read_text())

    def set_profile(self, name):
        value = self.read(name)
        with Store(self.database) as store:
            return store.set_profile(value)

    def import_snapshot(self, name):
        value = self.read(name)
        self.taint.mark(str(self.file(name).relative_to(self.workspace)), strict=True)
        with Store(self.database) as store:
            return store.ingest(value)

    def profile(self):
        with Store(self.database) as store:
            return store.get_profile()

    def shortlist(self, limit=None):
        """Full deterministic report, or its first `limit` jobs plus `selection` metadata.

        The limit only bounds presentation: ranking, inventory metadata and stored state are
        those of the complete report. Validation runs before the store is opened or created.
        """
        check_limit(limit)
        with Store(self.database) as store:
            result = shortlist(store)
        if limit is not None:
            total = len(result["jobs"])
            result["jobs"] = result["jobs"][:limit]
            result["selection"] = {"limit": limit, "total_jobs": total,
                                   "returned_jobs": len(result["jobs"]), "truncated": total > limit}
        return result

    def verified_export(self, name, limit=None):
        """Capture once, rank once, export once, then observe exact bytes and persist proof."""
        from .verification import Snapshot, save_receipt

        check_limit(limit)
        path = self.file(name)
        contract = {"requested_output": str(name), "workspace": str(self.workspace),
                    "output": str(path.relative_to(self.workspace)), "limit": limit}
        with Store(self.database) as store, store.db:
            store.db.execute("BEGIN")
            inputs = store.logical_inputs()
            as_of = datetime.now(UTC)
        report = shortlist(Snapshot(inputs), now=as_of)
        if limit is not None:
            total = len(report["jobs"])
            report["jobs"] = report["jobs"][:limit]
            report["selection"] = {"limit": limit, "total_jobs": total,
                                   "returned_jobs": len(report["jobs"]), "truncated": total > limit}
        # Preserve the generated snapshot before handing it to the writer.
        captured = json.loads(json.dumps(report, ensure_ascii=False))
        saved = self._save(path, report)
        receipt = save_receipt(self, contract, captured, inputs, as_of.isoformat())
        return {**report, "export": saved, "completion": receipt}

    def recheck_verification(self, identifier):
        from .verification import recheck

        return recheck(self, identifier)

    def pipeline(self):
        with Store(self.database) as store:
            return {"jobs": [{**{k: job[k] for k in ("id", "stage", "reason")},
                              "titles": sorted({o["job"]["title"] for o in job["observations"] if o["job"].get("title")}),
                              "companies": sorted({o["job"]["company"] for o in job["observations"] if o["job"].get("company")})}
                             for job in store.vacancies()],
                    "source_history": store.sources()}

    def mark(self, identifier, stage, reason):
        with Store(self.database) as store:
            return store.mark(identifier, stage, reason)

    def export(self, name, limit=None):
        check_limit(limit)
        path = self.file(name)
        return self._save(path, self.shortlist(limit))

    def _save(self, path, result):
        """Write an already computed report to a path previously checked by `file`."""
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.taint.mark(str(path.relative_to(self.workspace)), strict=True)
        path = self.file(str(path.relative_to(self.workspace)))
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            os.fchmod(output.fileno(), 0o600)
            output.truncate(0)
            output.write(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
        return {"saved": str(path), "jobs": len(result["jobs"])}
