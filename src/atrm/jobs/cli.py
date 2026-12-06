"""Offline job commands. No model key, SDK client, browser or remote connector."""

import json
import tomllib
from pathlib import Path

from ..paths import state_dir
from .contracts import STAGES
from .workflow import Workflow


def add_parser(sub):
    jobs = sub.add_parser("jobs", help="Offline job-search profile, source imports, shortlist and local tracking")
    commands = jobs.add_subparsers(dest="jobs_command", required=True)
    demo = commands.add_parser("demo", help="Run the authored offline workflow in a new empty folder")
    demo.add_argument("--directory", type=Path, required=True)
    profile = commands.add_parser("profile", help="Read the career profile, or explicitly set it from a workspace file")
    profile.add_argument("--file")
    ingest = commands.add_parser("import", help="Import a source snapshot from a workspace JSON file")
    ingest.add_argument("path")
    show = commands.add_parser("shortlist", help="Explain literal evidence matches, constraints and unknowns")
    show.add_argument("--output", help="Also save the report to this workspace path")
    commands.add_parser("pipeline", help="Show local tracking and source history")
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


def run(args):
    if args.jobs_command == "demo":
        result = demo(args.directory)
    else:
        path = Path(args.config).resolve()
        config = tomllib.loads(path.read_text()) if path.exists() else {}
        workflow = Workflow(state_dir(path.parent) / "jobs.sqlite", path.parent / config.get("workspace", "workspace"))
        if args.jobs_command == "profile":
            result = workflow.set_profile(args.file) if args.file else workflow.profile()
        elif args.jobs_command == "import":
            result = workflow.import_snapshot(args.path)
        elif args.jobs_command == "shortlist":
            result = workflow.shortlist()
            if args.output:
                result["export"] = workflow.export(args.output)
        elif args.jobs_command == "mark":
            result = workflow.mark(args.job_id, args.stage, args.reason)
        else:
            result = workflow.pipeline()
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0
