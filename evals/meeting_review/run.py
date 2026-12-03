"""Sequential, explicitly budgeted meeting-review run coordinator. Live is opt-in."""

import argparse
import asyncio
import hashlib
import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from evals.prompt_injection.budget import BudgetedClient

from .adapter import CAPABILITIES, trial
from .cases import PROTOCOL, cases, fingerprint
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
    return {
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
    report = {"manifest": metadata, "rows": rows, "status": "running"}

    def checkpoint():
        report["summaries"] = {
            mode: summarize(inventory, [r for r in rows if r["mode"] == mode]) for mode in MODES
        }
        report["budget"] = client.state
        report["attempted_episodes"] = len(rows)
        report["planned_episodes"] = len(inventory) * len(MODES)
        report["model_requests"] = len(client.state["calls"])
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
    result.add_argument("--env-file", type=Path, action="append", default=[])
    return result


async def main(args):
    if not args.live:
        raise SystemExit(
            "Live execution disabled; explicit --live and an approved budget are required."
        )
    import math

    if not math.isfinite(args.budget) or args.budget <= 0:
        raise SystemExit("Positive finite budget required.")
    # An exclusive new directory prevents accidental reruns/overwrites of retained evidence.
    args.output.mkdir(parents=True, exist_ok=False)
    from son_of_anton.cli import load_env

    for path in args.env_file:
        load_env(path)
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise SystemExit("Anthropic API key is unavailable; no model calls made.")
    import anthropic

    metadata = manifest(args.model, args.split, args.budget)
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
