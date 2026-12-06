"""Bounded read collection with durable admissions, raw receipts and atomic checkpoints."""

import asyncio
import json
import math
import os
import re
import time
from contextlib import closing, contextmanager
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

from .contracts import digest, snapshot
from .sources import Himalayas, SourceFailure, failure
from .store import Store

DEFAULT_LIMITS = {"requests": 20, "pages": 4, "records": 50, "wait_seconds": 120, "request_timeout": 15}
COLLECTION_SCHEMA = """
CREATE TABLE IF NOT EXISTS collection_runs (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS collection_admissions (run_id TEXT NOT NULL, sequence INTEGER NOT NULL,
 source TEXT NOT NULL, operation TEXT NOT NULL, reserved_seconds REAL NOT NULL, outcome TEXT NOT NULL,
 PRIMARY KEY(run_id, sequence));
CREATE TABLE IF NOT EXISTS collection_receipts (run_id TEXT NOT NULL, sequence INTEGER NOT NULL,
 source TEXT NOT NULL, operation TEXT NOT NULL, raw TEXT, raw_sha256 TEXT, snapshot_id TEXT NOT NULL,
 PRIMARY KEY(run_id, sequence));
"""


def plan(value):
    if not isinstance(value, dict) or set(value) - {"version", "sources", "limits"} or type(value.get("version")) is not int or value.get("version") != 1:
        raise ValueError("Expected collection plan version 1")
    sources = value.get("sources")
    if not isinstance(sources, list) or not 1 <= len(sources) <= 10:
        raise ValueError("A collection plan needs 1 to 10 sources")
    checked, names = [], set()
    for source in sources:
        if not isinstance(source, dict) or set(source) != {"id", "adapter", "query"}:
            raise ValueError("Each source needs only id, adapter and query")
        name = source["id"]
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,60}", name) or name in names:
            raise ValueError("Collection source IDs must be unique simple names")
        if source["adapter"] not in ("himalayas", "gmail") or not isinstance(source["query"], dict):
            raise ValueError("Unsupported source adapter or query")
        names.add(name)
        source = deepcopy(source)
        if source["adapter"] == "himalayas":
            source["query"] = Himalayas(None, source["query"]).query
        else:
            from .contracts import strings

            if set(source["query"]) != {"label_ids"}:
                raise ValueError("Gmail plans allow only explicit label_ids; scope comes from settings")
            source["query"]["label_ids"] = strings(source["query"]["label_ids"], "Gmail label IDs")
            if not source["query"]["label_ids"]:
                raise ValueError("Select at least one Gmail label")
        checked.append(source)
    given = value.get("limits", {})
    if not isinstance(given, dict) or set(given) - set(DEFAULT_LIMITS):
        raise ValueError("Unknown collection limits")
    limits = DEFAULT_LIMITS | given
    for key, ceiling in (("requests", 200), ("pages", 20), ("records", 500)):
        if type(limits[key]) is not int or not 1 <= limits[key] <= ceiling:
            raise ValueError(f"{key} must be an integer from 1 to {ceiling}")
    for key, ceiling in (("wait_seconds", 3600), ("request_timeout", 60)):
        if type(limits[key]) not in (int, float) or not math.isfinite(limits[key]) or not 0 < limits[key] <= ceiling:
            raise ValueError(f"{key} must be positive and at most {ceiling}")
    return {"version": 1, "sources": checked, "limits": limits}


@contextmanager
def run_lock(database, run_id):
    """One local process per run; an OS lock releases on death, not on a guessed timeout."""
    directory = database.parent / "collection-locks"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = directory / (digest(run_id) + ".lock")
    with path.open("a+b") as file:
        path.chmod(0o600)
        if os.name == "nt":
            import msvcrt

            file.seek(0)
            file.write(b"0")
            file.flush()
            file.seek(0)
            try:
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise ValueError("This collection run is already active") from None
            try:
                yield
            finally:
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("This collection run is already active") from None
            try:
                yield
            finally:
                fcntl.flock(file, fcntl.LOCK_UN)


class Collector:
    def __init__(self, database, *, now=None, monotonic=time.monotonic, after_checkpoint=None):
        self.database = Path(database)
        self.now = now or (lambda: datetime.now(UTC).isoformat())
        self.monotonic = monotonic
        self.after_checkpoint = after_checkpoint or (lambda: None)

    @staticmethod
    def save(store, run):
        store.db.execute("INSERT OR REPLACE INTO collection_runs VALUES (?, ?)", (run["id"], json.dumps(run)))

    async def collect(self, value, adapters, run_id, *, resume=False):
        specification = plan(value)
        if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", run_id):
            raise ValueError("Use a simple collection run ID")
        if set(adapters) != {s["id"] for s in specification["sources"]}:
            raise ValueError("Adapters must match the plan's sources exactly")
        for source in specification["sources"]:
            adapter = adapters[source["id"]]
            expected = "himalayas" if source["adapter"] == "himalayas" else "linkedin_alerts"
            query = adapter.binding.get("query") if expected == "himalayas" else {"label_ids": adapter.binding.get("labels")}
            if adapter.kind != expected or query != source["query"]:
                raise ValueError("Adapter query does not match the collection plan")
        bindings = {k: v.binding for k, v in adapters.items()}
        binding = digest({"plan": specification, "adapters": bindings})
        with run_lock(self.database, run_id), Store(self.database) as store:
            store.db.executescript(COLLECTION_SCHEMA)
            saved = store.db.execute("SELECT payload FROM collection_runs WHERE id=?", (run_id,)).fetchone()
            if saved:
                run = json.loads(saved["payload"])
                if run["binding"] != binding:
                    raise ValueError("Run plan, limits, source scope, account or adapter changed; use a new run ID")
                if run["status"] in ("finished", "limited"):
                    return run
                if not resume:
                    raise ValueError("Existing interrupted run; explicitly use --resume")
                # An abandoned admission stays charged its reserved time and request allowance.
                if run["inflight"]:
                    with store.db:
                        store.db.execute("UPDATE collection_admissions SET outcome='response_unknown' WHERE run_id=? AND sequence=?",
                                         (run_id, run["inflight"]["sequence"]))
                run["inflight"] = None
                run["status"] = "running"
            else:
                if resume:
                    raise ValueError("Cannot resume an unknown collection run")
                run = {"id": run_id, "binding": binding, "adapter_bindings": bindings, "plan": specification, "status": "running",
                       "requests": 0, "pages": 0, "records": 0, "wait_seconds": 0.0, "inflight": None,
                       "sources": {s["id"]: {"cursor": {}, "done": False, "status": "pending", "warnings": [], "filters_dropped": [], "records": 0}
                                   for s in specification["sources"]}}
            with store.db:
                self.save(store, run)
            try:
                await self.execute(store, run, adapters)
            except BaseException:
                with store.db:
                    # A signal can arrive after commit but before the in-memory copy updates.
                    # Never overwrite that committed checkpoint with stale local state.
                    durable = json.loads(store.db.execute("SELECT payload FROM collection_runs WHERE id=?", (run_id,)).fetchone()[0])
                    if durable["status"] not in ("finished", "limited"):
                        durable["status"] = "interrupted"
                    self.save(store, durable)
                raise
            return run

    async def execute(self, store, run, adapters):
        limits = run["plan"]["limits"]
        while any(not s["done"] for s in run["sources"].values()):
            progressed = False
            for name, current in run["sources"].items():
                if current["done"]:
                    continue
                operation = adapters[name].operation(current["cursor"])
                if (run["requests"] >= limits["requests"] or run["records"] >= limits["records"]
                        or run["wait_seconds"] >= limits["wait_seconds"]):
                    break
                if operation.page and run["pages"] >= limits["pages"]:
                    continue  # another source may still have message details to finish
                progressed = True
                await self.step(store, run, name, adapters[name], operation)
            if not progressed or (run["requests"] >= limits["requests"] or run["records"] >= limits["records"]
                                  or run["wait_seconds"] >= limits["wait_seconds"]):
                break
        limited = any(not source["done"] for source in run["sources"].values())
        with store.db:
            for name, state in run["sources"].items():
                if not state["done"]:
                    state["status"] = "partial"
                    state["warnings"] = sorted(set(state["warnings"] + ["collection_limit_reached"]))
                    value = self.observation(run, name, adapters[name].kind, [], "partial", state["warnings"])
                    value["filters_dropped"] = state.get("filters_dropped", [])
                    store._ingest(value, snapshot(value))
            run["status"] = "limited" if limited else "finished"
            self.save(store, run)

    def observation(self, run, name, kind, rows, status, warnings, **metadata):
        return {"version": 1, "source": name, "kind": kind, "status": status,
                "retrieved_at": self.now(), "evidence_type": "imported_snapshot", "jobs": rows,
                "warnings": warnings, "provider_meta": {"collection": {"run_id": run["id"],
                    "sequence": run["requests"], "binding": run["binding"], **metadata}}}

    async def step(self, store, run, name, adapter, operation):
        limits, current = run["plan"]["limits"], run["sources"][name]
        timeout = min(limits["request_timeout"], limits["wait_seconds"] - run["wait_seconds"])
        prior_wait = run["wait_seconds"]
        with store.db:
            run["requests"] += 1
            run["pages"] += int(operation.page)
            run["wait_seconds"] += timeout  # conservative reservation survives a crash
            run["inflight"] = {"sequence": run["requests"], "source": name,
                               "kind": operation.kind, "arguments": operation.arguments}
            store.db.execute("INSERT INTO collection_admissions VALUES (?, ?, ?, ?, ?, 'admitted')",
                             (run["id"], run["requests"], name, json.dumps(run["inflight"]), timeout))
            self.save(store, run)
        raw, raw_json, raw_hash, error = None, None, None, None
        started = self.monotonic()
        try:
            async with asyncio.timeout(timeout):
                raw = await adapter.fetch(operation)
            raw_json = json.dumps(raw, ensure_ascii=False, allow_nan=False)
            if len(raw_json.encode()) > 5_000_000:
                raw_json = None
                raise SourceFailure(code="response_too_large")
            raw_hash = digest(raw)
            page = adapter.consume(current["cursor"], operation, raw, self.now())
        except Exception as exc:  # noqa: BLE001 - preserve source failures as observations
            error = (SourceFailure("unavailable", "request_timeout") if isinstance(exc, TimeoutError) else
                     SourceFailure("failed", "invalid_response") if isinstance(exc, (ValueError, TypeError, KeyError))
                     else failure(exc))
            page = adapter.recover(current["cursor"], operation, error) if hasattr(adapter, "recover") else None
            if page is None:
                page = {"jobs": [], "state": current["cursor"], "done": True, "warnings": [error.code]}
        rows = page["jobs"]
        available = limits["records"] - run["records"]
        overflow = len(rows) > available
        rows = rows[:available]
        warnings = sorted(set(current["warnings"] + page.get("warnings", []) + (["record_limit_reached"] if overflow else [])))
        if overflow:
            page["done"] = False
        dropped = sorted(set(current.get("filters_dropped", []) + page.get("filters_dropped", [])))
        status = error.status if error and not hasattr(adapter, "recover") else (
            "partial" if warnings or dropped or not page["done"] else "ok")
        if error and page["state"] == current["cursor"]:
            status = error.status
        value = self.observation(run, name, adapter.kind, rows, status, warnings,
                                 raw_sha256=raw_hash, error=error.metadata() if error else None)
        if page.get("pagination"):
            value["pagination"] = page["pagination"]
        value["filters_dropped"] = dropped
        checked = snapshot(value)
        # Roll back in-memory state too if commit fails; the durable admission remains unknown/charged.
        updated = deepcopy(run)
        updated["sources"][name].update(cursor=page["state"], done=page["done"], status=status,
                                        warnings=warnings, filters_dropped=dropped, records=current["records"] + len(rows))
        updated["records"] += len(rows)
        updated["wait_seconds"] = prior_wait + min(timeout, max(0, self.monotonic() - started))
        updated["inflight"] = None
        with store.db:
            store._ingest(value, checked)
            store.db.execute("INSERT INTO collection_receipts VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (run["id"], run["requests"], name, json.dumps(run["inflight"]), raw_json, raw_hash, checked["snapshot_id"]))
            store.db.execute("UPDATE collection_admissions SET outcome=? WHERE run_id=? AND sequence=?",
                             ("source_error" if error else "received", run["id"], run["requests"]))
            self.save(store, updated)
        self.after_checkpoint()  # trusted host fault seam; no user/model configuration
        run.clear()
        run.update(updated)


def collection_status(database, run_id):
    """Read a saved run without creating a store or touching credentials/transports."""
    import sqlite3

    path = Path(database).resolve()
    if not path.is_file():
        raise ValueError("Unknown collection run")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        try:
            row = db.execute("SELECT payload FROM collection_runs WHERE id=?", (run_id,)).fetchone()
        except sqlite3.OperationalError:
            row = None
        if row is None:
            raise ValueError("Unknown collection run")
        return json.loads(row[0])
