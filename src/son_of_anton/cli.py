import argparse
import asyncio
import json
import os
import re
import sys
import tomllib
from pathlib import Path

from anthropic import AsyncAnthropic

from .agent import Agent
from .mcp import MCPConnections
from .skills import load_skills
from .tools import Registry, Tool, local_tools, object_schema


async def run(args):
    config_path = Path(args.config).resolve()
    config = tomllib.loads(config_path.read_text())
    base = config_path.parent
    skills = load_skills(base / config.get("skills_dir", "skills"))
    if args.command == "skills":
        for name, data in skills.items():
            print(f"{name}: {data['description']}")
        return
    if args.skill and args.skill not in skills:
        raise ValueError(f"Unknown skill: {args.skill}")
    if not 1 <= config.get("max_steps", 20) <= 100:
        raise ValueError("max_steps must be between 1 and 100")

    async def approve(name, arguments):
        if not sys.stdin.isatty():
            return False
        print(f"\nApprove {name}: {json.dumps(arguments, indent=2)}")
        return input("Execute this action? [y/N] ").strip().lower() == "y"

    registry = Registry(approve)
    local_tools(registry, base / config.get("workspace", "workspace"))

    async def read_skill(name):
        return skills[name]["instructions"]

    registry.add(
        Tool(
            "read_skill",
            "Read workflow instructions for an available skill",
            object_schema({"name": {"type": "string", "enum": list(skills)}}, ["name"]),
            read_skill,
            False,
        )
    )
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", args.session):
        raise ValueError("Session name must contain only letters, digits, underscores or hyphens")
    state = base / ".anton" / "sessions" / f"{args.session}.json"
    messages = json.loads(state.read_text()) if state.exists() else []
    async with (
        MCPConnections(config.get("mcp_servers", {}), registry),
        AsyncAnthropic(
            api_key=os.environ["ANTHROPIC_API_KEY"], timeout=60, max_retries=2
        ) as client,
    ):
        agent = Agent(client, config["model"], registry, skills, config.get("max_steps", 20))
        while True:
            task = args.task if args.command == "run" else input("You> ").strip()
            if task in ("/exit", "/quit"):
                break
            if not task:
                continue
            answer, messages = await agent.run(task, messages, args.skill)
            state.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            temporary = state.with_suffix(".tmp")
            temporary.write_text(json.dumps(messages, indent=2))
            temporary.chmod(0o600)
            temporary.replace(state)
            print(f"\nAnton> {answer}\n")
            if args.command == "run":
                break


def main():
    parser = argparse.ArgumentParser(description="Son of Anton personal agent")
    parser.add_argument("--config", default="anton.toml")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("skills", help="List installed skills")
    for name in ("run", "chat"):
        p = sub.add_parser(name)
        if name == "run":
            p.add_argument("task")
        p.add_argument("--skill")
        p.add_argument("--session", default="default")
    try:
        asyncio.run(run(parser.parse_args()))
    except (KeyboardInterrupt, EOFError):
        print("\nGoodbye.")
    except Exception as exc:  # noqa: BLE001 - CLI error boundary
        print(f"Anton: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
