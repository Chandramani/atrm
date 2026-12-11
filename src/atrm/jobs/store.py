"""Local job/source history. Replay is idempotent; imports never reset decisions."""

import json
import sqlite3
from pathlib import Path

from .contracts import STAGES, aliases, canonical, digest, profile, snapshot, string

SCHEMA = """
CREATE TABLE IF NOT EXISTS verification_receipts (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS profiles (revision TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS current_profile (singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, stage TEXT NOT NULL DEFAULT 'new', reason TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS aliases (alias TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id));
CREATE TABLE IF NOT EXISTS snapshots (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS observations (snapshot_id TEXT NOT NULL REFERENCES snapshots(id),
 job_id TEXT NOT NULL REFERENCES jobs(id), payload TEXT NOT NULL,
 PRIMARY KEY(snapshot_id, job_id, payload));
CREATE TABLE IF NOT EXISTS decisions (sequence INTEGER PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id),
 stage TEXT NOT NULL, reason TEXT NOT NULL);
"""


class Store:
    def __init__(self, path):
        self.path = Path(path)
        if self.path.is_symlink():
            raise ValueError("Job store cannot be a symbolic link")
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(self.path)
        self.path.chmod(0o600)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def set_profile(self, value):
        checked = profile(value)
        revision = digest(checked)
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO profiles VALUES (?, ?)", (revision, json.dumps(checked)))
            self.db.execute("INSERT OR REPLACE INTO current_profile VALUES (1, ?)", (revision,))
        return {"revision": revision, "profile": checked}

    def get_profile(self):
        row = self.db.execute("SELECT p.* FROM profiles p JOIN current_profile c USING(revision)").fetchone()
        if row is None:
            raise ValueError("No career profile. Set one with atrm jobs profile --file first.")
        return {"revision": row["revision"], "profile": json.loads(row["payload"])}

    def ingest(self, value):
        checked = snapshot(value)
        with self.db:
            return self._ingest(value, checked)

    def _ingest(self, value, checked):
        """Caller owns the transaction; collection checkpoints commit with observations."""
        identifier = checked["snapshot_id"]
        if self.db.execute("SELECT 1 FROM snapshots WHERE id=?", (identifier,)).fetchone():
            return {"snapshot_id": identifier, "replayed": True, "new_jobs": 0}
        # Keep the original snapshot, not just a lossy canonical representation.
        self.db.execute("INSERT INTO snapshots VALUES (?, ?)", (identifier, json.dumps(value)))
        created = 0
        for job in checked["jobs"]:
            keys = aliases(job)
            known = {row[0] for key in keys for row in self.db.execute("SELECT job_id FROM aliases WHERE alias=?", (key,))}
            if len(known) > 1:
                raise ValueError("Snapshot bridges existing vacancy records; manual reconciliation required")
            primary = next((key for key in keys if key.startswith(("linkedin:", "himalayas:"))),
                           "url:" + canonical(job.get("employer_url", job["url"])))
            job_id = next(iter(known)) if known else "job-" + digest(primary)[:20]
            if not known:
                self.db.execute("INSERT INTO jobs(id) VALUES (?)", (job_id,))
                created += 1
            for key in keys:
                self.db.execute("INSERT OR IGNORE INTO aliases VALUES (?, ?)", (key, job_id))
            self.db.execute("INSERT OR IGNORE INTO observations VALUES (?, ?, ?)",
                            (identifier, job_id, json.dumps(job, sort_keys=True)))
        return {"snapshot_id": identifier, "replayed": False, "new_jobs": created,
                "observations": len(checked["jobs"]), "source_status": checked["status"]}

    def sources(self):
        result = []
        for row in self.db.execute("SELECT id, payload FROM snapshots ORDER BY rowid"):
            raw = json.loads(row["payload"])
            checked = snapshot(raw)
            result.append({k: v for k, v in checked.items() if k != "jobs"})
        return result

    def vacancies(self):
        result = []
        for row in self.db.execute("SELECT * FROM jobs ORDER BY id"):
            observations = []
            for observed in self.db.execute("SELECT o.*, s.payload AS snapshot FROM observations o JOIN snapshots s ON s.id=o.snapshot_id WHERE job_id=? ORDER BY o.rowid", (row["id"],)):
                source = json.loads(observed["snapshot"])
                observations.append({"snapshot_id": observed["snapshot_id"], "source": source["source"],
                                     "kind": source["kind"], "retrieved_at": source["retrieved_at"],
                                     "evidence_type": source["evidence_type"], "job": json.loads(observed["payload"])})
            result.append({**dict(row), "observations": observations})
        return result

    def mark(self, job_id, stage, reason):
        if stage not in STAGES:
            raise ValueError("Unknown pipeline stage")
        reason = string(reason, "decision reason", 2000)
        with self.db:
            if not self.db.execute("SELECT 1 FROM jobs WHERE id=?", (job_id,)).fetchone():
                raise ValueError("Unknown job ID")
            self.db.execute("UPDATE jobs SET stage=?, reason=? WHERE id=?", (stage, reason, job_id))
            self.db.execute("INSERT INTO decisions(job_id, stage, reason) VALUES (?, ?, ?)", (job_id, stage, reason))
        return {"job_id": job_id, "stage": stage, "reason": reason,
                "effect": "local tracking only; no application, message or external account change"}

    def save_verification(self, identifier, receipt):
        """Append-only historical proof; never replace earlier evidence."""
        with self.db:
            self.db.execute("INSERT INTO verification_receipts VALUES (?, ?)",
                            (identifier, json.dumps(receipt, ensure_ascii=False)))

    def verification(self, identifier):
        row = self.db.execute("SELECT payload FROM verification_receipts WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise ValueError("Unknown verification receipt")
        return json.loads(row[0])

    def logical_inputs(self):
        return {"career": self.get_profile(), "sources": self.sources(), "inventory": self.vacancies()}
