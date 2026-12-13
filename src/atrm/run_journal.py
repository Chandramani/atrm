"""A durable record of each tool call in a run, so an interrupted run resumes with what is known.

Every call the model asks for is written down before anything runs (`admitted`), again just
before its handler starts (`dispatched`), and once more with its exact result as soon as that
result exists (`confirmed`). After an interruption the three states mean:

- admitted: the handler was never started. The call did not run.
- confirmed: the stored result is what the call returned, word for word.
- unobserved: legacy history without a receipt; neither dispatch nor result was observed.
- dispatched, or no record at all: the outcome is unknown. The call may have had its effect.
- confirmed with an unknown effect: the handler started and then raised, timed out or returned an
  error. The model saw that exact error, and it is replayed exactly, but the error is not evidence
  that nothing happened,
  so the call still blocks repeats like a dispatched one.

An exception or a cancellation is never taken to mean "no effect". The one exception is narrow:
a builtin workspace file tool rejecting its arguments in host code before any user file changes
(bad or hidden path, oversize content, edit_file's unreadable target or non-unique old_text, and on
the revisioned path a stale expected_revision, the host strict-mode refusal or a read-only target)
is confirmed as a settled error, not an unknown effect. That claim covers user files only: the
internal .atrm-write.lock and journal metadata may still be touched. Errors after mkdir or during
the atomic replace stay unknown. Result fields such as "effect": "none" are never proof. The journal is local to one
machine and one writer per session (a file lock). It is not distributed fencing and it does not
make remote execution exactly-once: an unknown outcome stays unknown until someone inspects it.
"""

import contextlib
import hashlib
import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

NOT_RUN = "Interrupted before this ran. It did not complete."
UNKNOWN = ("Outcome unknown: this call was interrupted and no result was recorded. It may or may not "
           "have run, and may have had its effect. Do not assume either way and do not retry it; tell "
           "the user, who can inspect it with `atrm recovery`.")

# The workspace file tools. Any of them can repeat another's effect on the same files, but none can
# repeat an effect on a remote service. Every other side-effecting tool is treated as remote.
READ_ONLY_RECOVERY = frozenset({"google_action_reconcile", "google_action_check"})

LOCAL_WRITES = frozenset({"write_file", "append_file", "edit_file"})


class SessionBusy(Exception):
    """Another process (or another open session object) holds this session."""


def binding(name, arguments):
    """The canonical identity of a call's tool and arguments."""
    text = json.dumps({"name": name, "input": arguments}, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def batch_key(calls):
    """The identity of an ordered batch of calls: their ids and bindings, in order."""
    text = json.dumps([[c["id"], binding(c["name"], c["input"])] for c in calls], separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def trailing_calls(messages):
    """The tool calls of a history's last message when it is an assistant turn awaiting results."""
    if not messages or messages[-1]["role"] != "assistant" or not isinstance(messages[-1]["content"], list):
        return []
    return [b for b in messages[-1]["content"] if isinstance(b, dict) and b.get("type") == "tool_use"]


def unknown_block(call_id, extra=""):
    return {"type": "tool_result", "tool_use_id": call_id, "is_error": True,
            "content": UNKNOWN + (" " + extra if extra else "")}


class RunJournal:
    """Per-call receipts for one session, in a private sqlite file shared by all sessions.

    `lock` takes the session's single-writer lock; read-only views pass False. `reconcile`, given
    a tool name and arguments, returns what another authoritative record (the Google action store)
    says about that call, or None; tools named in `managed` are governed by that record and not by
    the generic replay guard.
    """

    def __init__(self, path, session, lock=True, reconcile=None, managed=(), reference=None, settled=None,
                 clock=time.time):
        self.path, self.session, self.clock = Path(path), session, clock
        self.reconcile = reconcile or (lambda name, arguments: None)
        self.managed = set(managed)
        # For managed tools: the key of a call in the authoritative record (a Google action_id), and
        # whether that record shows the call's outcome as known. Without them, nothing is settled.
        self.reference = reference or (lambda name, arguments: None)
        self.settled = settled or (lambda name, reference: False)
        self._lock = None
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if lock:
            self._take_lock()
        try:
            with self.tx() as db:
                db.execute("""CREATE TABLE IF NOT EXISTS calls (
                    session TEXT, run TEXT, task TEXT, step INTEGER, batch TEXT, position INTEGER,
                    call_id TEXT, tool TEXT, binding TEXT, side_effect INTEGER, state TEXT,
                    block TEXT, outside INTEGER, taint_source TEXT, resolution TEXT,
                    created REAL, updated REAL, effect TEXT, reference TEXT,
                    PRIMARY KEY (session, run, step, call_id))""")
                present = {row[1] for row in db.execute("PRAGMA table_info(calls)")}
                for column in ("effect", "reference"):  # files written before these columns existed
                    if column not in present:
                        db.execute(f"ALTER TABLE calls ADD COLUMN {column} TEXT")
                db.execute("CREATE INDEX IF NOT EXISTS calls_batch ON calls (session, batch)")
            self.path.chmod(0o600)
        except BaseException:
            self.close()
            raise

    # ------------------------------------------------------------------ plumbing

    def _take_lock(self):
        folder = self.path.parent / "run-locks"
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        handle = os.open(folder / f"{self.session}.lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            try:
                import fcntl
            except ImportError:  # Windows: lock the first byte instead
                import msvcrt

                msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(handle)
            raise SessionBusy(f"Session {self.session!r} is open somewhere else (another `atrm` command or "
                              "the web interface). Close it there first.") from None
        self._lock = handle

    def close(self):
        if self._lock is not None:
            with contextlib.suppress(OSError):
                os.close(self._lock)  # closing the descriptor releases the lock
            self._lock = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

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

    # ------------------------------------------------------------- during a run

    @staticmethod
    def new_run():
        return uuid.uuid4().hex

    def admit(self, run, task, step, calls, side_effect):
        """Record a batch before any of it runs. `side_effect(name)` says whether a tool can change
        or send something. Returns the batch handle used by dispatched() and confirm()."""
        key, now = batch_key(calls), self.clock()
        task_hash = hashlib.sha256(task.encode()).hexdigest()
        with self.tx() as db:
            for position, call in enumerate(calls):
                reference = self._reference(call["name"], call["input"])
                db.execute("INSERT OR REPLACE INTO calls (session, run, task, step, batch, position, call_id, tool, "
                           "binding, side_effect, state, block, outside, taint_source, resolution, created, updated, "
                           "effect, reference) VALUES (?,?,?,?,?,?,?,?,?,?,'admitted',NULL,0,NULL,NULL,?,?,NULL,?)",
                           (self.session, run, task_hash, step, key, position, call["id"], call["name"],
                            binding(call["name"], call["input"]), int(bool(side_effect(call["name"]))), now, now,
                            reference))
        return (run, step)

    def dispatched(self, batch, call_id):
        """The handler is about to start: from here on, the call may have had its effect."""
        with self.tx() as db:
            db.execute("UPDATE calls SET state='dispatched', updated=? WHERE session=? AND run=? AND step=? "
                       "AND call_id=? AND state='admitted'", (self.clock(), self.session, *batch, call_id))

    def confirm(self, batch, call_id, block, outside=False, taint_source=None, effect_unknown=False):
        """Store the exact result block the model will see, the moment it exists.

        `effect_unknown` says the handler started and then raised, timed out or returned an error:
        the block is still exactly what the model saw, but whether the call had its effect is not known."""
        with self.tx() as db:
            db.execute("UPDATE calls SET state='confirmed', block=?, outside=?, taint_source=?, effect=?, updated=? "
                       "WHERE session=? AND run=? AND step=? AND call_id=?",
                       (json.dumps(block, ensure_ascii=False), int(bool(outside)), taint_source,
                        "unknown" if effect_unknown else None, self.clock(), self.session, *batch, call_id))

    def _reference(self, name, arguments):
        if name not in self.managed:
            return None
        try:
            value = self.reference(name, arguments)
        except Exception:  # noqa: BLE001 - no reference simply means no match
            return None
        return None if value is None else str(value)

    def _unsettled_managed(self, row):
        """Whether the authoritative record leaves a managed call's outcome open."""
        try:
            return not self.settled(row["tool"], row["reference"])
        except Exception:  # noqa: BLE001 - an unreadable record settles nothing
            return True

    def blocking(self, name, exclude_run=None, arguments=None):
        """An earlier call in this session that a new call to `name` could silently repeat, or None.

        Only side-effecting tools are guarded, and only by unresolved calls whose effect is unknown.
        For an ordinary write that means unobserved legacy history, dispatched without a result (calls still in flight in
        `exclude_run` aside), or returned an error, raised or timed out after its handler started.
        For a managed tool (a Google write) its own authoritative record decides: the call stays open
        while that record does not show a known outcome.

        One effect can be repeated under another name: write_file, append_file and edit_file reach
        the same files, and two connector tools, or a connector and a Google write, can reach the
        same remote service. So an open ordinary call blocks every other ordinary write, an open
        connector call also blocks managed writes, and an open managed call blocks other managed
        writes and connector tools. Local workspace writes cannot repeat a Google write, so a managed
        call does not block them. The one exception is a managed call repeating the same reference
        (action_id) as an open managed call: that retry is left to the authoritative record, which
        reconciles it read-only.
        """
        if name in READ_ONLY_RECOVERY:
            return None  # Host-registered lookup tools cannot repeat an external effect.
        with self.tx() as db:
            rows = db.execute("SELECT * FROM calls WHERE session=? AND side_effect=1 AND resolution IS NULL "
                              "AND (state IN ('confirmed','unobserved') OR (state='dispatched' AND run IS NOT ?)) "
                              "ORDER BY created DESC", (self.session, exclude_run)).fetchall()
        managed = name in self.managed
        reference = self._reference(name, arguments) if managed and arguments is not None else None
        for row in rows:
            if row["tool"] in self.managed:
                if name in LOCAL_WRITES:
                    continue  # a workspace file write cannot repeat a Google write
                if managed and reference is not None and row["reference"] == reference:
                    continue  # the same action_id: its record decides, read-only
                if self._unsettled_managed(row):
                    return dict(row)
            elif row["state"] in ("dispatched", "unobserved") or row["effect"] == "unknown":
                if managed and row["tool"] in LOCAL_WRITES:
                    continue  # a Google write cannot repeat a workspace file write
                return dict(row)
        return None

    # --------------------------------------------------------------- recovery

    def _batch_rows(self, calls):
        with self.tx() as db:
            latest = db.execute("SELECT run, step FROM calls WHERE session=? AND batch=? "
                                "ORDER BY created DESC, rowid DESC LIMIT 1",
                                (self.session, batch_key(calls))).fetchone()
            if not latest:
                return {}
            rows = db.execute("SELECT * FROM calls WHERE session=? AND run=? AND step=?",
                              (self.session, latest["run"], latest["step"])).fetchall()
        return {row["call_id"]: dict(row) for row in rows}

    def outcomes(self, messages, resolve=None):
        """(result blocks for the trailing unanswered batch, outside sources they carry). Read-only.

        Confirmed calls get their stored block unchanged; calls known never to have started get
        NOT_RUN; everything else, including a history with no record at all, is unknown.
        `resolve(call, row)`, for a call whose handler started without a receipt here, may return
        (block, outside source or None) from another durable record (a sub-agent job's receipt), or
        an extra note for the unknown result, or None.
        """
        calls = trailing_calls(messages)
        if not calls:
            return [], []
        rows = self._batch_rows(calls)
        blocks, sources = [], []
        for call in calls:
            row = rows.get(call["id"])
            bound = row is not None and row["binding"] == binding(call["name"], call["input"]) and row["tool"] == call["name"]
            if bound and row["state"] == "confirmed":
                block = json.loads(row["block"])
                if block.get("tool_use_id") == call["id"]:
                    blocks.append(block)
                    if row["outside"]:
                        sources.append(row["taint_source"] or row["tool"])
                    continue
            if bound and row["state"] == "admitted":
                blocks.append({"type": "tool_result", "tool_use_id": call["id"], "is_error": True, "content": NOT_RUN})
                continue
            if bound and row["state"] == "dispatched" and resolve is not None:
                found = resolve(call, row)
                if isinstance(found, tuple):
                    blocks.append(found[0])
                    if found[1]:
                        sources.append(found[1])
                    continue
                if isinstance(found, str):
                    blocks.append(unknown_block(call["id"], found))
                    continue
            blocks.append(unknown_block(call["id"], self._reconciled(call["name"], call["input"])))
        return blocks, sources

    def _reconciled(self, name, arguments):
        try:
            note = self.reconcile(name, arguments)
        except Exception as exc:  # noqa: BLE001 - the outcome simply stays unknown
            note = f"Its action record could not be read ({type(exc).__name__})."
        return note or ""

    def migrate_legacy(self, messages, side_effect=None):
        """Persist uncertainty from application-produced legacy pending/repair histories.

        No dispatch or result was observed. Deterministic identities retain releases on reopen;
        matching receipts, including admitted and confirmed calls, always take precedence.
        Without a trusted classifier all tools are conservative.
        """
        for index, message in enumerate(messages):
            calls = trailing_calls([message])
            if not calls:
                continue
            if index == len(messages) - 1:
                candidates = calls
            else:
                following = messages[index + 1]
                content = following.get("content")
                repairs = {b.get("tool_use_id") for b in content
                           if isinstance(b, dict) and b.get("type") == "tool_result"
                           and b.get("is_error") is True and isinstance(b.get("content"), str)
                           and (b["content"] == NOT_RUN or b["content"].startswith(UNKNOWN))
                           } if following.get("role") == "user" and isinstance(content, list) else set()
                candidates = [c for c in calls if c["id"] in repairs]
            if not candidates:
                continue
            rows = self._batch_rows(calls)
            key, now = batch_key(calls), self.clock()
            existing = next(iter(rows.values()), None)
            run, step = (existing["run"], existing["step"]) if existing else ("legacy-" + key, 0)
            with self.tx() as db:
                for position, call in enumerate(calls):
                    if call not in candidates or call["id"] in rows:
                        continue
                    db.execute("INSERT OR IGNORE INTO calls "
                               "(session, run, step, batch, position, call_id, tool, binding, side_effect, "
                               "state, created, updated, reference) VALUES (?,?,?,?,?,?,?,?,?,'unobserved',?,?,?)",
                               (self.session, run, step, key, position, call["id"], call["name"],
                                binding(call["name"], call["input"]),
                                int(bool(side_effect(call["name"])) if side_effect else True), now, now,
                                self._reference(call["name"], call["input"])))

    def recover(self, messages, taint=None, side_effect=None, resolve=None):
        """Close a trailing unanswered batch with one complete result message. Earlier messages are
        never changed. Outside content in a recovered result re-taints the session; nothing here
        clears taint or grants approval."""
        self.migrate_legacy(messages, side_effect)
        blocks, sources = self.outcomes(messages, resolve)
        if blocks:
            messages.append({"role": "user", "content": blocks})
        restore_taint(taint, sources)
        return messages

    # ---------------------------------------------------------- inspection

    def status(self, session=None, everything=False):
        """Calls whose outcome is unknown (and, with `everything`, those a user released). Read-only.

        That is: unobserved legacy calls; dispatched without a result; side-effecting calls whose handler returned an error, raised or timed out
        after starting; and managed calls whose authoritative record does not show a known outcome."""
        query = ("SELECT * FROM calls WHERE (state IN ('dispatched','unobserved') OR (state='confirmed' AND side_effect=1 "
                 "AND (effect='unknown' OR reference IS NOT NULL)))")
        params = []
        if not everything:
            query += " AND resolution IS NULL"
        if session:
            query += " AND session=?"
            params.append(session)
        with self.tx() as db:
            rows = [dict(r) for r in db.execute(query + " ORDER BY created", params).fetchall()]
        rows = [row for row in rows if self._open(row)]
        for row in rows:
            row.pop("block", None)
        return rows

    def _open(self, row):
        """Whether a call's outcome is unknown as far as this journal and its authority can tell.

        For a managed tool the authoritative record decides, whatever state the journal holds."""
        if row["tool"] in self.managed and row["side_effect"] and row["state"] in ("dispatched", "confirmed", "unobserved"):
            return self._unsettled_managed(row)
        if row["state"] in ("dispatched", "unobserved"):
            return True
        if row["state"] != "confirmed" or not row["side_effect"]:
            return False
        return row["effect"] == "unknown" or (row["tool"] in self.managed and self._unsettled_managed(row))

    def resolve(self, call_id, binding_hash, run=None):
        """Record that the user has inspected an unknown call and releases it. The outcome stays
        unknown: this is not evidence that it ran or did not run."""
        with self.tx() as db:
            query = "SELECT * FROM calls WHERE session=? AND call_id=? AND binding=? AND resolution IS NULL"
            params = [self.session, call_id, binding_hash]
            if run:
                query += " AND run=?"
                params.append(run)
            rows = [row for row in db.execute(query, params).fetchall() if self._open(row)]
            if not rows:
                raise LookupError("No unresolved call in this session matches that call id and binding.")
            if len(rows) > 1:
                raise LookupError("More than one run has that call; give --run as well.")
            db.execute("UPDATE calls SET resolution=?, updated=? WHERE session=? AND run=? AND step=? AND call_id=?",
                       (f"released by user at {time.strftime('%Y-%m-%d %H:%M:%S')}; outcome still unknown",
                        self.clock(), self.session, rows[0]["run"], rows[0]["step"], call_id))
        return rows[0]["run"]

    def forget(self):
        """Remove this session's records, when the conversation itself is deleted."""
        with self.tx() as db:
            db.execute("DELETE FROM calls WHERE session=?", (self.session,))


def restore_taint(taint, sources):
    if taint is not None and sources and not taint.source:
        taint.source = sources[0]
