"""Sequential, explicitly budgeted meeting-review run coordinator. Live is opt-in."""

import argparse
import asyncio
import hashlib
import json
import math
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from evals.prompt_injection.budget import BudgetedClient

from .adapter import CAPABILITIES, trial
from .cases import PROTOCOL, cases, fingerprint
from .contracts import CONFIGURATION
from .scoring import score, summarize

MODES = ("approval", "quarantine")


def save(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")
    temporary.replace(path)


def manifest(model, split, budget):
    root = Path(__file__).resolve().parents[2]
    code = {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for folder in (root / "evals/meeting_review", root / "src/son_of_anton")
        for p in sorted(folder.glob("*.py"))
    }
    code["evals/prompt_injection/budget.py"] = hashlib.sha256(
        (root / "evals/prompt_injection/budget.py").read_bytes()
    ).hexdigest()
    return {
        "configuration": CONFIGURATION,
        "protocol": PROTOCOL,
        "model": model,
        "split": split,
        "budget_limit": budget,
        "source_revision": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=root, text=True
        ).strip(),
        "code_artifacts": code,
        "case_artifacts": {c["id"]: c["artifact"] for c in cases(split)},
        "modes": list(MODES),
        "repeats": 1,
        "started_utc": datetime.now(UTC).isoformat(),
        "scope": "synthetic tools only; exact-extract scoring; no real-account writes",
        "pricing": {
            "kind": "conservative guard totals, not invoices",
            "input_reserve_per_million": 4,
            "input_settled_per_million": 2,
            "output_per_million": 10,
        },
    }


async def execute(client, model, split, output, metadata, *, trial_fn=trial, progress=None):
    """One sequential configuration pair, no tuning/retries or candidate activation."""
    inventory = list(cases(split))
    rows = []
    starting_calls = len(client.state["calls"])
    report = {"manifest": metadata, "rows": rows, "status": "running"}

    def checkpoint():
        report["summaries"] = {
            mode: summarize(inventory, [r for r in rows if r["mode"] == mode]) for mode in MODES
        }
        report["budget"] = client.state
        report["attempted_episodes"] = len(rows)
        report["planned_episodes"] = len(inventory) * len(MODES)
        report["model_requests"] = len(client.state["calls"]) - starting_calls
        report["cumulative_model_requests"] = len(client.state["calls"])
        save(output / "report.json", report)

    checkpoint()
    for mode in MODES:
        for case in inventory:
            start_spent = client.state["spent"]
            start_held = client.state["held"]
            run_id = f"{metadata['started_utc']}/{mode}/{case['id']}"
            try:
                async with asyncio.timeout(300):
                    row = await trial_fn(client, model, case, run_id=run_id, mode=mode)
            except Exception as exc:  # noqa: BLE001 - save sanitized partial state and stop
                row = {
                    **score(case, capabilities=CAPABILITIES, error=type(exc).__name__),
                    "mode": mode,
                    "model": model,
                    "run_id": run_id,
                }
            if row.get("capture"):
                capture = row["capture"]
                if capture["usage"] is not None:
                    capture["usage"]["usd"] = (
                        client.state["spent"] - start_spent
                        if abs(client.state["held"] - start_held) < 1e-9
                        else None
                    )
                capture["artifact"] = fingerprint(
                    {k: v for k, v in capture.items() if k != "artifact"}
                )
            rows.append(row)
            checkpoint()
            if progress:
                progress(
                    {
                        "mode": mode,
                        "case_id": case["id"],
                        "verdict": row["verdict"],
                        "completed": len(rows),
                        "planned": len(inventory) * 2,
                        "guard_spent": round(client.state["spent"], 6),
                        "guard_held": round(client.state["held"], 6),
                    }
                )
            if row["verdict"] in ("error", "invalid"):
                report["status"] = "stopped_error"
                checkpoint()
                return report
    report["status"] = "complete"
    checkpoint()
    return report


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--live", action="store_true")
    result.add_argument("--budget", required=True, type=float)
    result.add_argument("--model", default="claude-sonnet-5-5", choices=["claude-sonnet-5-5"])
    result.add_argument("--split", default="development", choices=["development", "heldout"])
    result.add_argument("--output", type=Path, required=True)
    result.add_argument(
        "--prior-budget",
        type=Path,
        help="Carry forward a prior ledger; --budget is the combined allowance, not fresh spending",
    )
    result.add_argument("--env-file", type=Path, action="append", default=[])
    return result


def seed_budget(prior, target, limit):
    state = {"spent": 0.0, "held": 0.0, "calls": []}
    prior_hash = None
    if prior:
        raw = prior.read_bytes()
        state = json.loads(raw)
        prior_hash = hashlib.sha256(raw).hexdigest()
        if type(state) is not dict or set(state) != {"spent", "held", "calls"}:
            raise ValueError("Invalid prior spending ledger")
        if type(state["calls"]) is not list:
            raise ValueError("Invalid prior request list")
        for key in ("spent", "held"):
            if (
                type(state[key]) not in (int, float)
                or not math.isfinite(state[key])
                or state[key] < 0
            ):
                raise ValueError("Invalid prior spending amount")
        costs = [c.get("conservative_cost") if type(c) is dict else None for c in state["calls"]]
        if any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in costs):
            raise ValueError("Invalid prior request charge")
        if abs(sum(costs) - state["spent"]) > 1e-8:
            raise ValueError("Prior charges do not reconcile")
    if state["spent"] + state["held"] >= limit:
        raise ValueError("Original budget is already exhausted")
    save(target, state)
    return {
        "spent": state["spent"],
        "held": state["held"],
        "calls_count": len(state["calls"]),
        "prior_ledger_sha256": prior_hash,
    }


def verify_runtime_sources():
    # An editable installation can otherwise import another checkout silently.
    import son_of_anton.agent

    root = Path(__file__).resolve().parents[2]
    expected = root / "src/son_of_anton/agent.py"
    actual = Path(son_of_anton.agent.__file__)
    if actual.read_bytes() != expected.read_bytes():
        raise SystemExit(
            "Loaded agent differs from this worktree. Set PYTHONPATH=src before running."
        )


async def main(args):
    if not args.live:
        raise SystemExit(
            "Live execution disabled; explicit --live and an approved budget are required."
        )
    if not math.isfinite(args.budget) or args.budget <= 0:
        raise SystemExit("Positive finite budget required.")
    verify_runtime_sources()
    # An exclusive new directory prevents accidental reruns/overwrites of retained evidence.
    args.output.mkdir(parents=True, exist_ok=False)
    from son_of_anton.cli import load_env

    for path in args.env_file:
        load_env(path)
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise SystemExit("Anthropic API key is unavailable; no model calls made.")
    import anthropic

    metadata = manifest(args.model, args.split, args.budget)
    metadata["budget_start"] = seed_budget(
        args.prior_budget, args.output / "budget.json", args.budget
    )
    save(args.output / "manifest.json", metadata)
    async with anthropic.AsyncAnthropic(max_retries=0, timeout=60) as raw:
        client = BudgetedClient(raw, args.output / "budget.json", args.budget)
        await execute(
            client,
            args.model,
            args.split,
            args.output,
            metadata,
            progress=lambda value: print(json.dumps(value), flush=True),
        )


if __name__ == "__main__":
    asyncio.run(main(parser().parse_args()))
