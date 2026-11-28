import argparse
import asyncio
import json
import os
import re
import sys
import time
import tomllib
from datetime import datetime
from pathlib import Path

import anthropic

from .agent import Agent, compact
from .mcp import MCPConnections
from .skills import load_skills
from .tools import Registry, Tool, local_tools, object_schema

CONFIG_TEMPLATE = """\
# Son of Anton settings. Paths are relative to this file.
model = "claude-sonnet-5-5"        # any model your Anthropic account can use
workspace = "workspace"            # the only folder the built-in file tools can touch
skills_dir = "skills"              # your own skills; three are built in
max_steps = 20                     # model turns per task, 1 to 100
max_tokens = 16000                 # longest single reply

# Actions that run without asking. Everything else that changes something asks first, and is
# refused when there is no terminal to ask in (cron, pipes). Reading never asks.
auto_approve_tools = []            # for example ["write_file", "append_file"]

# Summarise the history when a session's context passes this many tokens.
compact_at_tokens = 150000

# Prices per million tokens, used only to print what a run cost. These are Claude Sonnet 5.5's;
# change them with the model, or delete the block to hide the cost.
[pricing]
input = 2.0
output = 10.0
cache_read = 0.10

# MCP servers add sources and actions. Local servers are programs that run with your
# permissions: review one before enabling it.
# [mcp_servers.notes]
# transport = "stdio"
# command = "python"
# args = ["examples/notes_server.py"]
# auto_approve_tools = ["list_notes"]

# A server from npm, here the reference filesystem server pointed at one more folder.
# Secrets a server needs go in `env`, as ${NAME} references to variables in .env or your shell.
# [mcp_servers.documents]
# transport = "stdio"
# command = "npx"
# args = ["-y", "@modelcontextprotocol/server-filesystem", "/absolute/path/to/Documents"]
# env = {}
# auto_approve_tools = []

# A remote server with a fixed token.
# [mcp_servers.remote]
# transport = "http"
# url = "https://your-server.example/mcp"
# headers = { Authorization = "Bearer ${MCP_ACCESS_TOKEN}" }
# auto_approve_tools = []

# A remote server you sign in to. Run `anton login hosted` once; the tokens go in your
# system keychain and renew by themselves.
# [mcp_servers.hosted]
# transport = "http"
# url = "https://mcp.example.com/mcp"
# auth = "oauth"
# scope = "read write"             # optional: ask for these scopes
# oauth_port = 8976                # optional: local port that receives the sign-in redirect
# auto_approve_tools = []
"""

SAMPLE_NOTE = """\
# Sample notes (replace with your own)

- Renewal call with Northwind on Thursday at 3pm. Need the updated pricing deck before then.
- Blocked: the security questionnaire for Acme is still waiting on legal.
- Promised Priya feedback on the onboarding course outline by Wednesday.
- Idea: write a short post on evaluating agents.
"""


class UserError(Exception):
    """A problem the user can fix. Printed without a traceback."""


def load_env(path):
    """Read KEY=VALUE lines from a file into the environment. Existing variables win."""
    path = Path(path)
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip().removeprefix("export ").strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if value:
            os.environ.setdefault(key.strip(), value)


def load_session(path):
    """(messages, context_tokens). Older session files were a bare list of messages."""
    if not path.exists():
        return [], 0
    data = json.loads(path.read_text())
    if isinstance(data, list):
        return data, 0
    return data.get("messages", []), data.get("context_tokens", 0)


def save_session(path, messages, context_tokens=0):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"version": 2, "context_tokens": context_tokens,
                                     "messages": messages}, indent=1))
    temporary.chmod(0o600)
    temporary.replace(path)


def brief(value, limit=70):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def tracer(quiet, out=None):
    """Prints each tool call and its outcome as the agent works."""
    def show(kind, name, payload):
        if quiet:
            return
        stream = out or sys.stderr
        if kind == "call":
            arguments = ", ".join(f"{k}={brief(v, 50)}" for k, v in payload.items())
            print(f"  → {name}({arguments})", file=stream, flush=True)
        elif isinstance(payload, dict) and "error" in payload:
            print(f"    ✗ {brief(payload['error'], 160)}", file=stream, flush=True)
        else:
            size = len(payload) if isinstance(payload, str | list) else len(json.dumps(payload, default=str))
            unit = "items" if isinstance(payload, list) else "chars"
            print(f"    ✓ {size:,} {unit}", file=stream, flush=True)
    return show


def usage_line(run, pricing):
    used = run.usage
    total_in = used.input_tokens + used.cache_read_tokens + used.cache_write_tokens
    line = (f"{run.steps} step{'s' if run.steps != 1 else ''} · {total_in:,} tokens in "
            f"({used.cache_read_tokens:,} from cache) · {used.output_tokens:,} out")
    cost = used.cost(pricing)
    return line + (f" · ${cost:.3f}" if cost is not None else "")


def init(folder):
    folder = Path(folder)
    created = []
    config = folder / "anton.toml"
    if not config.exists():
        config.write_text(CONFIG_TEMPLATE)
        created.append("anton.toml")
    env = folder / ".env"
    if not env.exists():
        env.write_text("# Your Anthropic API key. This file stays on your machine.\nANTHROPIC_API_KEY=\n")
        env.chmod(0o600)
        created.append(".env")
    notes = folder / "workspace" / "notes"
    if not (folder / "workspace").exists():
        notes.mkdir(parents=True)
        (notes / "sample.md").write_text(SAMPLE_NOTE)
        created.append("workspace/notes/sample.md")
    (folder / "skills").mkdir(exist_ok=True)
    print("Created: " + ", ".join(created) if created else "Nothing to create: already set up.")
    print("Next: put your key in .env, then run `anton doctor --live`.")


def load_config(path):
    path = Path(path).resolve()
    if not path.is_file():
        raise UserError(f"No settings file at {path}. Run `anton init` in this folder first, "
                        "or pass --config.")
    config = tomllib.loads(path.read_text())
    if "model" not in config:
        raise UserError(f"{path.name} has no `model`. Add one, for example model = \"claude-sonnet-5-5\".")
    if not 1 <= config.get("max_steps", 20) <= 100:
        raise UserError("max_steps must be between 1 and 100")
    load_env(path.parent / ".env")
    return config, path.parent


def need_key(base):
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        raise UserError("No Anthropic API key found. Put ANTHROPIC_API_KEY=your-key in "
                        f"{base / '.env'}, or export it in your shell.")


def make_approver(yes):
    async def approve(name, arguments):
        if yes:
            return True
        if not sys.stdin.isatty():
            return False
        print(f"\nAnton wants to run {name}:")
        for key, value in arguments.items():
            text = value if isinstance(value, str) else json.dumps(value, indent=2)
            if len(text) > 1500:
                text = text[:1500] + f"\n… ({len(text) - 1500:,} more characters)"
            print(f"  {key}: " + text.replace("\n", "\n    "))
        answer = input("Run it? [y]es / [a]lways this session / [N]o: ").strip().lower()
        return "always" if answer in ("a", "always") else answer in ("y", "yes")
    return approve


def oauth_server(config, name):
    servers = config.get("mcp_servers", {})
    if name not in servers:
        raise UserError(f"No MCP server called {name!r} in anton.toml. Configured: {', '.join(servers) or 'none'}.")
    if servers[name].get("auth") != "oauth":
        raise UserError(f'{name} does not use OAuth. Add auth = "oauth" to its block in anton.toml.')
    return servers[name]


async def login(args):
    """Sign in to one OAuth server through the browser, and keep the tokens for later runs."""
    config, base = load_config(args.config)
    server = oauth_server(config, args.server)
    registry = Registry(make_approver(False))
    connections = MCPConnections({args.server: server}, registry, base, connect_timeout=330,
                                 warn=lambda message: None, interactive=True,
                                 token_store=config.get("token_store", "keychain"))
    async with connections:
        if args.server in connections.failed:
            raise UserError(f"Could not sign in to {args.server}: {connections.failed[args.server]}")
        print(f"Signed in to {args.server}: {len(connections.connected[args.server])} tools available. "
              "The tokens are stored in your keychain and renewed automatically.")
    return 0


def logout(args):
    from .auth import TokenStore, secret_store

    config, base = load_config(args.config)
    server = oauth_server(config, args.server)
    TokenStore(secret_store(config.get("token_store", "keychain"), base), args.server, server["url"]).forget()
    print(f"Signed out of {args.server}: its stored tokens and registration were removed.")
    return 0


async def doctor(args):
    config, base = load_config(args.config)
    problems = 0

    def report(label, ok, text):
        nonlocal problems
        problems += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {label:<10} {text}")

    report("config", True, str(base / Path(args.config).name))
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))
    report("key", has_key, "found" if has_key else f"not set: add ANTHROPIC_API_KEY to {base / '.env'}")
    workspace = base / config.get("workspace", "workspace")
    files = sum(1 for p in workspace.rglob("*") if p.is_file()) if workspace.is_dir() else 0
    report("workspace", True, f"{workspace} ({files} files)")
    skills = load_skills(base / config.get("skills_dir", "skills"))
    own = sum(not s["builtin"] for s in skills.values())
    report("skills", True, f"{len(skills) - own} built in, {own} of your own")
    registry = Registry(make_approver(False))
    servers = config.get("mcp_servers", {})
    async with MCPConnections(servers, registry, base, warn=lambda message: None,
                              token_store=config.get("token_store", "keychain")) as connections:
        for name in servers:
            if name in connections.failed:
                report(f"mcp {name}", False, f"not connected: {connections.failed[name]}")
            else:
                tools = connections.connected[name]
                free = sum(not registry.tools[t].requires_approval for t in tools)
                report(f"mcp {name}", True, f"{len(tools)} tools, {free} run without asking")
    if args.live and has_key:
        started = time.monotonic()
        try:
            async with anthropic.AsyncAnthropic(max_retries=1) as client:
                reply = await client.messages.create(
                    model=config["model"], max_tokens=200,
                    messages=[{"role": "user", "content": "Reply with the single word: ready"}])
            text = " ".join(b.text for b in reply.content if b.type == "text").strip()
            report("model", bool(text), f"{config['model']} answered {text!r} in "
                                        f"{time.monotonic() - started:.1f}s")
        except anthropic.APIError as error:
            report("model", False, f"{config['model']}: {explain(error)}")
    else:
        print(f"skip model      {config['model']} (add --live to make one small call)")
    return 1 if problems else 0


def explain(error):
    if isinstance(error, anthropic.AuthenticationError):
        return "the API key was rejected. Check ANTHROPIC_API_KEY."
    if isinstance(error, anthropic.NotFoundError):
        return "the model was not found. Set `model` in anton.toml to one your account can use."
    if isinstance(error, anthropic.RateLimitError):
        return "rate limited. Wait a moment and run it again."
    if isinstance(error, anthropic.APIConnectionError):
        return "could not reach the Anthropic API. Check your connection."
    return str(error)


async def run(args):
    if args.command == "init":
        return init(Path.cwd())
    if args.command == "doctor":
        return await doctor(args)
    if args.command == "login":
        return await login(args)
    if args.command == "logout":
        return logout(args)
    config, base = load_config(args.config)
    skills = load_skills(base / config.get("skills_dir", "skills"))
    if args.command == "skills":
        for name, data in skills.items():
            print(f"{name}: {data['description']}{'' if data['builtin'] else ' (yours)'}")
        return 0
    if args.skill and args.skill not in skills:
        raise UserError(f"Unknown skill: {args.skill}. Run `anton skills` to see the list.")
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", args.session):
        raise UserError("Session name must contain only letters, digits, underscores or hyphens")
    need_key(base)

    allowed = set(config.get("auto_approve_tools", [])) | set(args.approve or [])
    registry = Registry(make_approver(args.yes), auto_approve=allowed)
    local_tools(registry, base / config.get("workspace", "workspace"))
    if skills:
        async def read_skill(arguments):
            return skills[arguments["name"]]["instructions"]

        registry.add(Tool(
            "read_skill", "Read workflow instructions for an available skill",
            object_schema({"name": {"type": "string", "enum": list(skills)}}, ["name"]),
            read_skill, False,
        ))

    state = base / ".anton" / "sessions" / f"{args.session}.json"
    if args.new and state.exists():
        state.replace(state.with_name(f"{args.session}.{datetime.now():%Y%m%d-%H%M%S}.json"))
    messages, context_tokens = load_session(state)
    pricing, status = config.get("pricing"), "done"
    note = (lambda text: None) if args.quiet else (lambda text: print(text, file=sys.stderr))

    async with (
        MCPConnections(config.get("mcp_servers", {}), registry, base,
                       token_store=config.get("token_store", "keychain")) as connections,
        anthropic.AsyncAnthropic(max_retries=2) as client,
    ):
        context = "Your workspace is a folder of the user's files. Paths are relative to it."
        if connections.failed:
            context += (" These configured sources could not be reached this run, so say so if "
                        "the task needed them: " + ", ".join(connections.failed) + ".")
        agent = Agent(client, config["model"], registry, skills, config.get("max_steps", 20),
                      config.get("max_tokens", 16000), context, tracer(args.quiet))
        while True:
            task = args.task if args.command == "run" else input("You> ").strip()
            if task in ("/exit", "/quit"):
                break
            if not task:
                continue
            if messages and (args.compact or context_tokens > config.get("compact_at_tokens", 150000)):
                archive = state.with_name(f"{args.session}.{datetime.now():%Y%m%d-%H%M%S}.json")
                save_session(archive, messages, context_tokens)
                messages = await compact(client, config["model"], messages)
                context_tokens = 0
                save_session(state, messages)
                note(f"History summarised to save space. The full transcript is in {archive.name}.")

            def checkpoint(history, usage):
                save_session(state, history, usage.context_tokens)

            try:
                result = await agent.run(task, messages, args.skill, on_step=checkpoint)
            except anthropic.APIError as error:
                raise UserError(f"{explain(error)} Progress up to the last finished step is saved "
                                f"in session {args.session!r}.") from None
            messages, context_tokens, status = result.messages, result.usage.context_tokens, result.status
            save_session(state, messages, context_tokens)
            note(usage_line(result, pricing))
            print(result.answer if args.command == "run" else f"\nAnton> {result.answer}\n")
            if registry.denied and not sys.stdin.isatty() and not args.yes:
                note("Refused because there is no terminal to ask in: "
                     + ", ".join(sorted(set(registry.denied)))
                     + ". Allow with --approve NAME, or auto_approve_tools in anton.toml.")
            if args.command == "run":
                break
    return {"done": 0, "step_limit": 2, "stopped": 3}[status]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Son of Anton personal agent")
    parser.add_argument("--config", default="anton.toml")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="Create anton.toml, .env and a sample workspace in this folder")
    check = sub.add_parser("doctor", help="Check the setup: settings, key, skills and MCP servers")
    check.add_argument("--live", action="store_true", help="also make one small call to the model")
    sub.add_parser("skills", help="List available skills")
    for name, text in (("login", "Sign in to an OAuth MCP server through your browser"),
                       ("logout", "Remove the stored sign-in for an OAuth MCP server")):
        sub.add_parser(name, help=text).add_argument("server", help="its name in anton.toml")
    for name in ("run", "chat"):
        p = sub.add_parser(name, help="Do one task" if name == "run" else "Talk back and forth")
        if name == "run":
            p.add_argument("task")
        p.add_argument("--skill", help="follow this skill's workflow")
        p.add_argument("--session", default="default", help="conversation to continue")
        p.add_argument("--new", action="store_true", help="start the session afresh, keeping the old file")
        p.add_argument("--compact", action="store_true", help="summarise the history before starting")
        p.add_argument("--approve", action="append", metavar="TOOL",
                       help="run this tool without asking; repeat for more")
        p.add_argument("--yes", action="store_true", help="run every action without asking")
        p.add_argument("--quiet", action="store_true", help="print only the answer")
    try:
        code = asyncio.run(run(parser.parse_args(argv)))
    except (KeyboardInterrupt, EOFError):
        print("\nStopped. Finished steps are saved in the session.", file=sys.stderr)
        code = 130
    except UserError as exc:
        print(f"Anton: {exc}", file=sys.stderr)
        code = 1
    except Exception as exc:  # noqa: BLE001 - CLI error boundary
        print(f"Anton: {type(exc).__name__}: {exc}", file=sys.stderr)
        code = 1
    raise SystemExit(code or 0)
