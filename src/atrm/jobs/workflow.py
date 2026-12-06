"""Shared local workflow for the offline CLI and approval-controlled agent tools."""

import json
from pathlib import Path

from ..tools import Taint
from .matching import shortlist
from .store import Store

MAX_BYTES = 5_000_000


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

    def shortlist(self):
        with Store(self.database) as store:
            return shortlist(store)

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

    def export(self, name):
        path = self.file(name)
        result = self.shortlist()
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.taint.mark(str(path.relative_to(self.workspace)), strict=True)
        path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
        path.chmod(0o600)
        return {"saved": str(path), "jobs": len(result["jobs"])}
