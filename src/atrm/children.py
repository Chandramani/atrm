"""Durable records of read-only sub-agent jobs, kept in the session's run journal file.

Each delegate call writes an immutable job record (brief, model, read-only tool set, scope, parent
session/run/call, budget id, attempt bound) before its sub-agent makes any request. Each attempt is
claimed with a fresh token; the result is published only by a compare-and-set on that token and
attempt, so a second claimant or a late result from a superseded attempt cannot overwrite it.

This is local single-writer fencing under the session's lock. It says nothing about whether a worker
elsewhere has stopped: a timed-out or interrupted attempt is only marked interrupted, and its request
charges stay in its budget. Retrying is an explicit user action, bounded by the job's max_attempts.
"""

import hashlib
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

FINISHED = ("completed", "failed", "interrupted")
LIVE = ("admitted", "claimed", "running")


class ChildConflict(Exception):
    """A claim or a publication lost to the current claim of the job."""


class ChildJobs:
    def __init__(self, path, session, clock=time.time):
        self.path, self.session, self.clock = Path(path), session, clock
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.tx() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS child_jobs (
                job_id TEXT PRIMARY KEY, session TEXT, run TEXT, step INTEGER, call_id TEXT,
                brief TEXT, model TEXT, tools TEXT, scope TEXT, skill TEXT, budget_id TEXT,
                max_attempts INTEGER, attempt INTEGER, claim TEXT, state TEXT, receipt TEXT,
                status TEXT, outside INTEGER, taint_source TEXT, sources TEXT, note TEXT,
                created REAL, updated REAL)""")
            db.execute("CREATE INDEX IF NOT EXISTS child_jobs_call ON child_jobs (session, run, call_id)")
        self.path.chmod(0o600)

    @contextmanager
    def tx(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _row(row):
        if row is None:
            return None
        job = dict(row)
        for key in ("tools", "scope", "sources"):
            job[key] = json.loads(job[key]) if job[key] is not None else None
        return job

    def admit(self, run, step, call_id, brief, model, tools, scope, skill, budget_id, max_attempts):
        """Record a job's immutable inputs before its sub-agent starts. Returns the job id."""
        job_id = hashlib.sha256(json.dumps([self.session, run, step, call_id]).encode()).hexdigest()[:32]
        now = self.clock()
        with self.tx() as db:
            if db.execute("SELECT 1 FROM child_jobs WHERE job_id=?", (job_id,)).fetchone():
                raise ChildConflict(f"Sub-agent job {job_id} already exists; it is not started twice.")
            db.execute("INSERT INTO child_jobs (job_id, session, run, step, call_id, brief, model, tools, scope, skill, "
                       "budget_id, max_attempts, attempt, claim, state, outside, created, updated) "
                       "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,0,NULL,'admitted',0,?,?)",
                       (job_id, self.session, run, step, call_id, brief, model, json.dumps(sorted(tools)),
                        None if scope is None else json.dumps(sorted(scope)), skill, budget_id,
                        int(max_attempts), now, now))
        return job_id

    def get(self, job_id):
        with self.tx() as db:
            return self._row(db.execute("SELECT * FROM child_jobs WHERE job_id=?", (job_id,)).fetchone())

    def for_call(self, run, call_id):
        with self.tx() as db:
            return self._row(db.execute("SELECT * FROM child_jobs WHERE session=? AND run=? AND call_id=?",
                                        (self.session, run, call_id)).fetchone())

    def claim(self, job_id, retry=False):
        """Take the next attempt: (attempt, claim token). A first claim needs an admitted job; a
        retry needs one that failed or was interrupted and has attempts left."""
        token = uuid.uuid4().hex
        with self.tx() as db:
            job = db.execute("SELECT * FROM child_jobs WHERE job_id=? AND session=?", (job_id, self.session)).fetchone()
            if job is None:
                raise LookupError(f"No sub-agent job {job_id!r} in session {self.session!r}.")
            allowed = ("failed", "interrupted") if retry else ("admitted",)
            if job["state"] not in allowed:
                raise ChildConflict(f"Sub-agent job {job_id} is {job['state']}; it cannot be "
                                    + ("retried." if retry else "claimed again."))
            if job["attempt"] + 1 > job["max_attempts"]:
                raise ChildConflict(f"Sub-agent job {job_id} has used all {job['max_attempts']} attempts.")
            attempt = job["attempt"] + 1
            changed = db.execute("UPDATE child_jobs SET attempt=?, claim=?, state='running', note=NULL, updated=? "
                                 "WHERE job_id=? AND attempt=? AND state=?",
                                 (attempt, token, self.clock(), job_id, job["attempt"], job["state"])).rowcount
            if not changed:
                raise ChildConflict(f"Sub-agent job {job_id} was claimed by someone else.")
        return attempt, token

    def publish(self, job_id, attempt, token, receipt, status, outside, taint_source, sources):
        """Store an attempt's result, only if that attempt still holds the claim."""
        with self.tx() as db:
            changed = db.execute(
                "UPDATE child_jobs SET state='completed', receipt=?, status=?, outside=?, taint_source=?, sources=?, "
                "updated=? WHERE job_id=? AND attempt=? AND claim=? AND state='running'",
                (receipt, status, int(bool(outside)), taint_source, json.dumps(sources), self.clock(),
                 job_id, attempt, token)).rowcount
        if not changed:
            raise ChildConflict(f"Late result for sub-agent job {job_id} attempt {attempt} was rejected: "
                                "that attempt no longer holds the job's claim.")

    def end(self, job_id, attempt, token, state, note):
        """Mark an attempt failed or interrupted, if it still holds the claim. Charges are untouched."""
        with self.tx() as db:
            return bool(db.execute("UPDATE child_jobs SET state=?, note=?, updated=? WHERE job_id=? AND attempt=? "
                                   "AND claim=? AND state='running'",
                                   (state, note, self.clock(), job_id, attempt, token)).rowcount)

    def interrupt_unfinished(self):
        """Mark this session's unfinished jobs interrupted. Only called by the holder of the session's
        single-writer lock with no sub-agent of its own running: that is the whole basis for it, not
        any belief that a worker elsewhere has died."""
        with self.tx() as db:
            return db.execute("UPDATE child_jobs SET state='interrupted', note=COALESCE(note, "
                              "'unfinished when the session was next opened'), updated=? "
                              "WHERE session=? AND state IN ('admitted','claimed','running')",
                              (self.clock(), self.session)).rowcount

    def jobs(self, session=None):
        query, params = "SELECT * FROM child_jobs", []
        if session:
            query += " WHERE session=?"
            params.append(session)
        with self.tx() as db:
            return [self._row(r) for r in db.execute(query + " ORDER BY created", params)]


def read_children(path, session=None):
    path = Path(path)
    if not path.exists():
        return []
    with sqlite3.connect(path) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='child_jobs'").fetchone():
            return []
    return ChildJobs(path, session or "").jobs(session)


def source_kinds(sources):
    kinds = {}
    for source in sources or []:
        kind = source.get("kind", "unknown") if isinstance(source, dict) else "unknown"
        kinds[kind] = kinds.get(kind, 0) + 1
    return kinds


def describe(job):
    """Readable lines for one job."""
    lines = [f"[{job['session']}] sub-agent job {job['job_id']} {job['state']} "
             f"(attempt {job['attempt']} of {job['max_attempts']})",
             f"    run {job['run']}  call {job['call_id']}  model {job['model']}"
             + (f"  budget {job['budget_id']}" if job["budget_id"] else ""),
             f"    brief: {' '.join(job['brief'].split())[:100]}",
             f"    read-only tools: {', '.join(job['tools'])}"]
    if job["state"] == "completed":
        kinds = source_kinds(job["sources"])
        lines.append("    receipt kept" + (" · read outside content" if job["outside"] else "")
                     + (" · sources " + ", ".join(f"{n} {k}" for k, n in sorted(kinds.items())) if kinds else ""))
    if job["note"]:
        lines.append(f"    note: {job['note']}")
    return lines
