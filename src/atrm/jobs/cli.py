"""Job commands: local operations by default; source collection requires explicit --live."""

import argparse
import json
import tomllib
from pathlib import Path

from ..paths import state_dir
from .contracts import STAGES
from .workflow import Workflow


def positive_integer(text):
    """Strict count for argparse: ASCII digits only, at least 1 (no signs, spaces or underscores)."""
    if not (text.isascii() and text.isdigit()) or int(text) < 1:
        raise argparse.ArgumentTypeError(f"must be a positive integer, got {text!r}")
    return int(text)


def add_parser(sub):
    jobs = sub.add_parser("jobs", help="Job-search profile, collection plans, shortlist and local tracking")
    commands = jobs.add_subparsers(dest="jobs_command", required=True)
    demo = commands.add_parser("demo", help="Run the authored offline workflow in a new empty folder")
    demo.add_argument("--directory", type=Path, required=True)
    profile = commands.add_parser("profile", help="Read the career profile, or explicitly set it from a workspace file")
    profile.add_argument("--file")
    ingest = commands.add_parser("import", help="Import a source snapshot from a workspace JSON file")
    ingest.add_argument("path")
    show = commands.add_parser("shortlist", help="Explain literal evidence matches, constraints and unknowns")
    show.add_argument("--output", help="Also save the report to this workspace path")
    show.add_argument("--limit", type=positive_integer, metavar="N",
                      help="Show at most N jobs from the existing ranking; does not collect, rerank or change jobs")
    show.add_argument("--verify", action="store_true", help="Verify exact exported bytes and persist a snapshot receipt; requires --output")
    verify = commands.add_parser("verification", help="Inspect immutable historical proof and recheck current artifact bytes")
    verify.add_argument("receipt", help="Receipt ID returned by shortlist --verify")
    commands.add_parser("pipeline", help="Show local tracking and source history")
    collect = commands.add_parser("collect", help="Review a collection plan; source requests require --live")
    collect.add_argument("--plan", required=True, help="Collection-plan JSON file inside the workspace")
    collect.add_argument("--run", required=True, help="Stable run ID; completed/capped runs are not rerun")
    collect.add_argument("--resume", action="store_true", help="Explicitly resume an interrupted run without resetting limits")
    collect.add_argument("--live", action="store_true", help="Permit read-only source requests using existing access; never signs in")
    status = commands.add_parser("collection-status", help="Read a saved collection checkpoint without source access")
    status.add_argument("--run", required=True)
    mark = commands.add_parser("mark", help="Record your decision locally; never sends an application")
    mark.add_argument("job_id")
    mark.add_argument("stage", choices=STAGES)
    mark.add_argument("--reason", required=True)


def demo(directory):
    directory = directory.resolve()
    if directory.exists() and any(directory.iterdir()):
        raise ValueError("The demo requires a new or empty directory; existing work is not overwritten")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    workspace = directory / "workspace"
    workspace.mkdir(mode=0o700)
    packet = json.loads((Path(__file__).parent / "fixtures/demo.json").read_text())
    (directory / "atrm.toml").write_text('# Offline job demo; configure a model separately before agent use.\nworkspace = "workspace"\n')
    workflow = Workflow(state_dir(directory) / "jobs.sqlite", workspace)
    profile_path = workspace / "career.json"
    profile_path.write_text(json.dumps(packet["profile"], indent=2) + "\n")
    profile_path.chmod(0o600)
    workflow.set_profile("career.json")
    imports = []
    for index, source in enumerate(packet["sources"]):
        filename = f"source-{index+1}.json"
        path = workspace / filename
        path.write_text(json.dumps(source, indent=2) + "\n")
        path.chmod(0o600)
        imports.append(workflow.import_snapshot(filename))
    report = workflow.shortlist()
    saved = workflow.export("shortlist.json")
    return {"evidence_type": "authored_fixture; not a live discovery or model evaluation",
            "directory": str(directory), "imports": imports, "report": report, "export": saved}


async def run(args):
    if args.jobs_command == "shortlist" and args.verify and not args.output:
        raise ValueError("--verify requires --output")
    if args.jobs_command == "demo":
        result = demo(args.directory)
    else:
        path = Path(args.config).resolve()
        config = tomllib.loads(path.read_text()) if path.exists() else {}
        workflow = Workflow(state_dir(path.parent) / "jobs.sqlite", path.parent / config.get("workspace", "workspace"))
        if args.jobs_command == "collect":
            from .source_runtime import collect

            result = await collect(args, config, path.parent, workflow)
        elif args.jobs_command == "collection-status":
            from .collection import collection_status

            result = collection_status(workflow.database, args.run)
        elif args.jobs_command == "profile":
            result = workflow.set_profile(args.file) if args.file else workflow.profile()
        elif args.jobs_command == "import":
            result = workflow.import_snapshot(args.path)
        elif args.jobs_command == "verification":
            result = workflow.recheck_verification(args.receipt)
        elif args.jobs_command == "shortlist" and args.verify:
            result = workflow.verified_export(args.output, args.limit)
        elif args.jobs_command == "shortlist":
            # Compute once so the saved file is exactly the report shown (minus this receipt).
            target = workflow.file(args.output) if args.output else None
            result = workflow.shortlist(args.limit)
            if target:
                result["export"] = workflow._save(target, result)
        elif args.jobs_command == "mark":
            result = workflow.mark(args.job_id, args.stage, args.reason)
        else:
            result = workflow.pipeline()
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if args.jobs_command == "shortlist" and args.verify:
        return 0 if result["completion"]["verification"]["status"] == "verified" else 1
    if args.jobs_command == "verification":
        return 0 if result["current"]["status"] == "verified" else 1
    return 0
