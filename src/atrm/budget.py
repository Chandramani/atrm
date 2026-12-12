"""An opt-in, local, conservative request budget shared by every model call of one task.

This is a spending guard kept on this machine, not a billing limit the provider enforces. Before a
request is sent, a charge is written down that reserves one request, the configured input-token
reserve, the request's `max_tokens` of output and, when caps on spend are set, the most that could
cost at the configured per-model rates. After the reply, the charge is settled from the usage the
provider reported. A charge whose usage was not reported, could not be priced, or whose request
raised or was cancelled after it may have been sent keeps its full reservation, and when the policy
needs that usage (token or spend caps) the budget stops: unknown usage is never counted as zero.

Nothing here knows current prices or model names. Rates and reserve bounds come only from the
`[budget]` block of atrm.toml. The input size of a request is not known before it is sent, so the
reserve is an assumption: a reply that reports more is recorded as an overrun and stops the budget.

Budgets live in the session's run journal file, behind its single-writer lock. Each accepted task
gets its own budget id; opening an existing budget again reads its stored policy and charges, so a
restart cannot refill it, and nothing a model sends can change its caps.
"""

import asyncio
import json
import math
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

CAPS = ("max_requests", "max_input_tokens", "max_output_tokens", "max_spend", "deadline_seconds")
RATES = ("input", "output", "cache_read", "cache_write", "web_search")  # dollars per million tokens; web_search per search
OPEN = ("reserved",)  # sent, or about to be, with no settlement yet: the whole reservation counts
NOTE = "a local conservative spending guard, not a provider-enforced billing limit"


class BudgetError(Exception):
    """A request was refused before it was sent, or the budget has stopped. Written for the user."""


def _number(value, name, integer=False):
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value) or value < 0:
        raise ValueError(f"budget: {name} must be a non-negative number")
    if integer and int(value) != value:
        raise ValueError(f"budget: {name} must be a whole number")
    return int(value) if integer else float(value)


class BudgetPolicy:
    """The caps and per-model rates from `[budget]`. Built only from configuration."""

    def __init__(self, caps, models):
        self.caps, self.models = caps, models

    @classmethod
    def from_config(cls, section):
        """The policy, or None when the budget is not enabled. Raises ValueError when it is
        enabled but cannot be enforced as written."""
        if not section:
            return None
        if not isinstance(section, dict):
            raise ValueError("budget must be a table")
        if section.get("enabled", False) is not True:
            return None
        unknown = set(section) - {"enabled", "models", *CAPS}
        if unknown:
            raise ValueError(f"budget: unknown setting {sorted(unknown)[0]!r}")
        caps = {}
        for name in CAPS:
            if section.get(name) is not None:
                caps[name] = _number(section[name], name, integer=name != "max_spend")
        if not caps:
            raise ValueError("budget: enabled with no cap; set at least one of " + ", ".join(CAPS))
        models = {}
        for model, entry in (section.get("models") or {}).items():
            if not isinstance(entry, dict):
                raise ValueError(f"budget.models.{model} must be a table")
            extra = set(entry) - {"reserve_input_tokens", *RATES}
            if extra:
                raise ValueError(f"budget.models.{model}: unknown setting {sorted(extra)[0]!r}")
            models[model] = {key: _number(value, f"models.{model}.{key}", integer=key == "reserve_input_tokens")
                             for key, value in entry.items()}
        return cls(caps, models)

    def as_dict(self):
        return {"caps": self.caps, "models": self.models}

    @classmethod
    def from_dict(cls, data):
        return cls(dict(data["caps"]), {k: dict(v) for k, v in data["models"].items()})

    @property
    def needs_usage(self):
        """Whether reported usage is needed to enforce the caps (tokens or spend)."""
        return any(cap in self.caps for cap in ("max_input_tokens", "max_output_tokens", "max_spend"))


def _int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def reported_usage(response, cache_requested, searches_requested):
    """(usage dict, None) from a reply, or (None, why it is unknown). Missing is never zero."""
    usage = getattr(response, "usage", None)
    if usage is None or getattr(usage, "reported", True) is False:
        return None, "the provider reported no usage"
    taken, output = getattr(usage, "input_tokens", None), getattr(usage, "output_tokens", None)
    if not (_int(taken) and _int(output)):
        return None, "the provider's usage was missing or malformed"
    found = {"input": taken, "output": output}
    for key, field in (("cache_read", "cache_read_input_tokens"), ("cache_write", "cache_creation_input_tokens")):
        value = getattr(usage, field, None)
        if value is None:
            if cache_requested:
                return None, f"the provider did not report {key.replace('_', ' ')} tokens"
            value = 0
        if not _int(value):
            return None, "the provider's usage was malformed"
        found[key] = value
    tool_use = getattr(usage, "server_tool_use", None)
    searches = getattr(tool_use, "web_search_requests", None)
    if searches_requested and getattr(tool_use, "authoritative", True) is False:
        searches = None  # derived by an adapter from the reply's content, not a billed count
    if searches is None and searches_requested:
        # Searches were allowed but the usage carries no search count, whether the field is empty or
        # absent. Billed searches are never inferred from the reply's content blocks: only a count the
        # provider adapter explicitly supplies is authoritative, so the usage is unknown.
        return None, "the provider did not report a web search count"
    if searches is None:
        searches = 0
    if not _int(searches):
        return None, "the provider's search count was malformed"
    found["searches"] = searches
    return found, None


class BudgetLedger:
    """The budgets of one session, in the run journal file. Used under the session's lock."""

    def __init__(self, path, session, policy, clock=time.time):
        self.path, self.session, self.policy, self.clock = Path(path), session, policy, clock
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.tx() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS budgets (
                budget_id TEXT PRIMARY KEY, session TEXT, run TEXT, label TEXT, policy TEXT,
                created REAL, deadline REAL, state TEXT, stop_reason TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS budget_charges (
                charge_id TEXT PRIMARY KEY, budget_id TEXT, kind TEXT, model TEXT, state TEXT,
                reserved_input INTEGER, reserved_output INTEGER, reserved_searches INTEGER,
                reserved_spend REAL, actual TEXT, actual_spend REAL, overrun INTEGER, note TEXT,
                created REAL, updated REAL)""")
            db.execute("CREATE INDEX IF NOT EXISTS budget_charges_budget ON budget_charges (budget_id)")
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

    def open(self, budget_id=None, run=None, label="task"):
        """A new budget for a newly accepted task, or an existing one of this ledger's session by id,
        with its stored policy and charges. Reopening never refills an allowance, and another
        session's budget id is refused as if it were not recorded: its allowance is not drawn on."""
        if budget_id is not None:
            with self.tx() as db:
                row = db.execute("SELECT 1 FROM budgets WHERE budget_id=? AND session=?",
                                 (budget_id, self.session)).fetchone()
            if row is None:
                raise BudgetError(f"No budget {budget_id!r} is recorded in session {self.session!r}.")
            return RequestBudget(self, budget_id)
        budget_id, now = uuid.uuid4().hex, self.clock()
        deadline = self.policy.caps.get("deadline_seconds")
        with self.tx() as db:
            db.execute("INSERT INTO budgets VALUES (?,?,?,?,?,?,?,'open',NULL)",
                       (budget_id, self.session, run, label, json.dumps(self.policy.as_dict()), now,
                        None if deadline is None else now + deadline))
        return RequestBudget(self, budget_id)

    def budgets(self, session=None):
        query, params = "SELECT budget_id FROM budgets", []
        if session:
            query += " WHERE session=?"
            params.append(session)
        with self.tx() as db:
            ids = [row[0] for row in db.execute(query + " ORDER BY created", params)]
        return [RequestBudget(self, budget_id).summary() for budget_id in ids]


def read_budgets(path, session=None):
    """Every recorded budget's summary, read-only, or [] when there are none."""
    path = Path(path)
    if not path.exists():
        return []
    with sqlite3.connect(path) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='budgets'").fetchone():
            return []
    return BudgetLedger(path, session or "", None).budgets(session)


class RequestBudget:
    """One task's budget. Every model call of that task goes through `create`."""

    def __init__(self, ledger, budget_id):
        self.ledger, self.id = ledger, budget_id

    # ----------------------------------------------------------------- reading

    def _load(self, db):
        row = db.execute("SELECT * FROM budgets WHERE budget_id=?", (self.id,)).fetchone()
        charges = [dict(c) for c in db.execute("SELECT * FROM budget_charges WHERE budget_id=? ORDER BY created",
                                               (self.id,))]
        return dict(row), BudgetPolicy.from_dict(json.loads(row["policy"])), charges

    def _owned(self, row):
        """Charging is bound to the session that owns the budget; summaries stay readable."""
        if row["session"] != self.ledger.session:
            raise BudgetError(f"Budget {self.id!r} belongs to another session; nothing is charged to it here.")

    def _charge(self, db, charge):
        row = db.execute("SELECT * FROM budget_charges WHERE charge_id=? AND budget_id=?", (charge, self.id)).fetchone()
        if row is None:
            raise BudgetError(f"No charge {charge!r} is recorded for budget {self.id!r}.")
        return row

    @staticmethod
    def _used(charges):
        used = {"requests": len(charges), "input_tokens": 0, "output_tokens": 0, "spend": 0.0, "searches": 0}
        for charge in charges:
            actual = json.loads(charge["actual"]) if charge["actual"] else None
            settled = charge["state"] == "settled" and actual is not None
            taken = (actual["input"] + actual["cache_read"] + actual["cache_write"]) if actual else 0
            used["input_tokens"] += taken if settled else max(charge["reserved_input"], taken)
            used["output_tokens"] += actual["output"] if settled else max(charge["reserved_output"],
                                                                         actual["output"] if actual else 0)
            used["searches"] += actual["searches"] if settled else max(charge["reserved_searches"],
                                                                      actual["searches"] if actual else 0)
            spend = charge["actual_spend"] if settled and charge["actual_spend"] is not None else None
            used["spend"] += spend if spend is not None else max(charge["reserved_spend"] or 0.0,
                                                                 charge["actual_spend"] or 0.0)
        return used

    def summary(self):
        with self.ledger.tx() as db:
            row, policy, charges = self._load(db)
        used = self._used(charges)
        states = {}
        for charge in charges:
            states[charge["state"]] = states.get(charge["state"], 0) + 1
        caps = policy.caps
        limits = {"requests": caps.get("max_requests"), "input_tokens": caps.get("max_input_tokens"),
                  "output_tokens": caps.get("max_output_tokens"), "spend": caps.get("max_spend")}
        return {"budget_id": self.id, "session": row["session"], "run": row["run"], "label": row["label"],
                "state": row["state"], "stop_reason": row["stop_reason"], "created": row["created"],
                "deadline": row["deadline"], "used": used, "limits": limits,
                "remaining": {key: (None if limit is None else max(limit - used[key], 0))
                              for key, limit in limits.items()},
                "charges": states, "overruns": sum(1 for c in charges if c["overrun"]), "note": NOTE}

    # ----------------------------------------------------------------- charging

    def reserve(self, kind, model, max_tokens, searches=0, cache=False):
        """Durably record a charge before a request is sent, or raise BudgetError."""
        with self.ledger.tx() as db:
            row, policy, charges = self._load(db)
            self._owned(row)
            if row["state"] != "open":
                raise BudgetError(f"The request budget for this task has stopped: {row['stop_reason']}. "
                                  f"No more model requests are sent for it ({NOTE}).")
            now = self.ledger.clock()
            if row["deadline"] is not None and now >= row["deadline"]:
                raise BudgetError(f"The request budget's deadline has passed, so the {kind} request was not sent.")
            caps = policy.caps
            rates = policy.models.get(model)
            if ("max_input_tokens" in caps or "max_spend" in caps) and rates is None:
                raise BudgetError(f"The request budget has no configured rates or reserve for model {model!r}, "
                                      f"so the {kind} request was not sent. Add [budget.models.\"{model}\"].")
            reserve_in = 0
            if "max_input_tokens" in caps or "max_spend" in caps:
                if "reserve_input_tokens" not in rates:
                    raise BudgetError(f"The request budget has no reserve_input_tokens for model {model!r}, "
                                      f"so the {kind} request was not sent.")
                reserve_in = rates["reserve_input_tokens"]
            spend = 0.0
            if "max_spend" in caps:
                needed = ["input", "output"] + (["cache_read", "cache_write"] if cache else []) \
                    + (["web_search"] if searches else [])
                missing = [name for name in needed if name not in rates]
                if missing:
                    raise BudgetError(f"The request budget cannot price {', '.join(missing)} for model {model!r}, "
                                      f"so the {kind} request was not sent. Configure that rate, or turn off the "
                                      "feature that needs it.")
                per_in = max(rates["input"], rates["cache_write"] if cache else 0, rates["cache_read"] if cache else 0)
                spend = (reserve_in * per_in + max_tokens * rates["output"]) / 1_000_000 \
                    + searches * rates.get("web_search", 0)
            used = self._used(charges)
            checks = (("max_requests", used["requests"] + 1, "requests"),
                      ("max_input_tokens", used["input_tokens"] + reserve_in, "input tokens"),
                      ("max_output_tokens", used["output_tokens"] + max_tokens, "output tokens"),
                      ("max_spend", used["spend"] + spend, "spend"))
            for cap, wanted, what in checks:
                if cap in caps and wanted > caps[cap] + 1e-12:
                    raise BudgetError(f"The request budget for this task is exhausted ({what}: cap {caps[cap]:g}), "
                                      f"so the {kind} request was not sent.")
            charge = uuid.uuid4().hex
            db.execute("INSERT INTO budget_charges VALUES (?,?,?,?,'reserved',?,?,?,?,NULL,NULL,0,NULL,?,?)",
                       (charge, self.id, kind, model, reserve_in, max_tokens, searches,
                        spend if "max_spend" in caps else None, now, now))
        return charge

    def _stop(self, db, reason):
        db.execute("UPDATE budgets SET state='stopped', stop_reason=COALESCE(stop_reason, ?) WHERE budget_id=?",
                   (reason, self.id))

    def settle(self, charge, response, cache=False, searches=0):
        """Record the usage the reply reported. Unknown or unpriceable usage keeps the reservation."""
        actual, why = reported_usage(response, cache, searches)
        with self.ledger.tx() as db:
            owner, policy, _ = self._load(db)
            self._owned(owner)
            row = self._charge(db, charge)
            model_rates = policy.models.get(row["model"]) or {}
            spend, overrun = None, 0
            if actual is not None and "max_spend" in policy.caps:
                missing = [name for name, count in (("cache_read", actual["cache_read"]),
                                                    ("cache_write", actual["cache_write"]),
                                                    ("web_search", actual["searches"]))
                           if count and name not in model_rates]
                if missing:
                    why = f"the reply used {', '.join(missing)}, which has no configured rate"
                else:
                    spend = (actual["input"] * model_rates["input"] + actual["output"] * model_rates["output"]
                             + actual["cache_read"] * model_rates.get("cache_read", 0)
                             + actual["cache_write"] * model_rates.get("cache_write", 0)) / 1_000_000 \
                        + actual["searches"] * model_rates.get("web_search", 0)
            if why is None:
                taken = actual["input"] + actual["cache_read"] + actual["cache_write"]
                overrun = int((("max_input_tokens" in policy.caps or "max_spend" in policy.caps)
                                and taken > row["reserved_input"])
                               or actual["output"] > row["reserved_output"]
                               or actual["searches"] > row["reserved_searches"]
                               or (spend is not None and spend > (row["reserved_spend"] or 0) + 1e-12))
                db.execute("UPDATE budget_charges SET state='settled', actual=?, actual_spend=?, overrun=?, "
                           "updated=? WHERE charge_id=?",
                           (json.dumps(actual), spend, overrun, self.ledger.clock(), charge))
                if overrun:
                    self._stop(db, f"a {row['kind']} request used more than its reservation")
                return actual
            db.execute("UPDATE budget_charges SET state='uncertain', actual=?, note=?, updated=? WHERE charge_id=?",
                       (json.dumps(actual) if actual else None, why, self.ledger.clock(), charge))
            if policy.needs_usage:
                self._stop(db, f"usage of a {row['kind']} request is unknown ({why})")
        return None

    def abandon(self, charge, state, note):
        """The request raised or was cancelled after it may have been sent: keep the reservation."""
        with self.ledger.tx() as db:
            owner, policy, _ = self._load(db)
            self._owned(owner)
            row = self._charge(db, charge)
            db.execute("UPDATE budget_charges SET state=?, note=?, updated=? WHERE charge_id=? AND state='reserved'",
                       (state, note, self.ledger.clock(), charge))
            if policy.needs_usage:
                self._stop(db, f"usage of a {row['kind']} request is unknown ({note})")

    async def create(self, client, kind, **request):
        """`client.messages.create(**request)`, reserved before and settled after."""
        retries = getattr(client, "max_retries", None)
        if isinstance(retries, int) and not isinstance(retries, bool) and retries > 0:
            raise BudgetError("The model client retries requests on its own, which the request budget cannot "
                              "count, so nothing was sent. Open the session with retries off (max_retries=0).")
        search_tools = [tool for tool in request.get("tools") or []
                        if isinstance(tool, dict) and str(tool.get("type", "")).startswith("web_search")]
        if any(not _int(tool.get("max_uses")) or not tool.get("max_uses") for tool in search_tools):
            raise BudgetError(f"The {kind} request allows an unbounded number of web searches, which the request "
                              "budget cannot reserve, so it was not sent.")
        searches = sum(tool["max_uses"] for tool in search_tools)
        cache = request.get("cache_control") is not None
        charge = self.reserve(kind, request["model"], request["max_tokens"], searches, cache)
        try:
            response = await client.messages.create(**request)
        except asyncio.CancelledError:
            self.abandon(charge, "uncertain", "cancelled after it may have been sent")
            raise
        except BaseException as error:
            self.abandon(charge, "failed", f"raised {type(error).__name__} after it may have been sent")
            raise
        self.settle(charge, response, cache, searches)
        return response


def describe(summary):
    """Readable lines for one budget's summary."""
    used, limits = summary["used"], summary["limits"]

    def part(key, label, money=False):
        value = f"${used[key]:.4f}" if money else f"{used[key]:,}"
        limit = limits[key]
        return f"{label} {value}" + ("" if limit is None else (f" of ${limit:.4f}" if money else f" of {limit:,}"))

    lines = [f"[{summary['session']}] budget {summary['budget_id']} ({summary['state']}"
             + (f": {summary['stop_reason']}" if summary["stop_reason"] else "") + ")",
             "    " + " · ".join([part("requests", "requests"), part("input_tokens", "input tokens"),
                                  part("output_tokens", "output tokens"), part("spend", "spend", money=True)])]
    if summary["deadline"] is not None:
        lines.append(f"    deadline {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(summary['deadline']))}")
    if summary["charges"]:
        lines.append("    charges " + ", ".join(f"{count} {state}" for state, count in sorted(summary["charges"].items()))
                     + (f", {summary['overruns']} over reservation" if summary["overruns"] else ""))
    return lines
