"""Signed-in local coding agents (Claude Code, Codex) as ATRM's model engine, instead of an API key.

The engine only supplies the model. Every tool call comes back to ATRM, which checks, asks for
approval, runs and records it exactly as with an API key. The installed tool keeps its own sign-in:
ATRM never reads or copies its tokens.
"""
import asyncio
import json
import os
import shutil
from pathlib import Path

from .providers import ModelError

# "api" is the provider API with a key; the others are local tools that use their own sign-in.
ENGINES = {
    "api": {"name": "Model API (API key)"},
    "claude-code": {
        "name": "Claude Code", "account": "Claude", "command": "claude", "env": "ATRM_CLAUDE_PATH",
        "login": "claude auth login", "install": "https://claude.com/claude-code",
        "default_model": "sonnet", "models": ["sonnet", "opus", "haiku"],
        "places": ["~/.local/bin/claude", "~/.claude/local/claude", "/opt/homebrew/bin/claude", "/usr/local/bin/claude"],
    },
    "codex": {
        "name": "Codex", "account": "ChatGPT", "command": "codex", "env": "ATRM_CODEX_PATH",
        "login": "codex login", "install": "https://developers.openai.com/codex",
        "default_model": "gpt-6.2-astra", "models": ["gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.1-sol"],
        # The desktop apps carry the CLI inside the bundle without putting it on PATH.
        "places": ["/Applications/Codex.app/Contents/Resources/codex",
                   "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex",
                   "~/.codex/bin/codex", "/opt/homebrew/bin/codex", "/usr/local/bin/codex"],
    },
}
LOCAL = tuple(name for name in ENGINES if name != "api")


def engine_of(config):
    """The engine in atrm.toml: "api" unless a local one is chosen."""
    return config.get("engine", "api") or "api"


def is_local(config):
    return engine_of(config) != "api"


def check_engine(name):
    if name not in ENGINES:
        raise ModelError(f"engine must be one of: {', '.join(ENGINES)} (not {name!r}).")
    return name


def find_executable(engine, config=None):
    """Where the engine's command is: atrm.toml's engine_path, its environment variable, PATH,
    then the places installers and desktop apps put it."""
    entry = ENGINES[check_engine(engine)]
    chosen = (config or {}).get("engine_path") or os.environ.get(entry["env"])
    if chosen:
        path = Path(chosen).expanduser()
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
        raise ModelError(f"{entry['name']} was not found at {chosen}.")
    found = shutil.which(entry["command"])
    if found:
        return found
    for place in entry["places"]:
        path = Path(place).expanduser()
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    raise ModelError(f"{entry['name']} is not installed, or ATRM cannot find it. Install it from "
                     f"{entry['install']}, or set {entry['env']} to the `{entry['command']}` program.")


# Kept for callers written against the first version of this module.
check_executable = find_executable


def claude_environment():
    """Use the same account route for sign-in detection and execution; never inherit API routing."""
    excluded = {'ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_BASE_URL',
                'CLAUDE_CODE_USE_BEDROCK', 'CLAUDE_CODE_USE_VERTEX', 'CLAUDE_CODE_USE_FOUNDRY'}
    return {key: value for key, value in os.environ.items() if key not in excluded}


async def _output(*args, timeout=15, env=None):
    process = await asyncio.create_subprocess_exec(*args, stdin=asyncio.subprocess.DEVNULL,
                                                   stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env)
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout)
    except BaseException:
        process.kill()
        await process.wait()
        raise
    return process.returncode, (out or b"").decode(errors="replace"), (err or b"").decode(errors="replace")


async def status(engine, config=None):
    """Whether the engine is installed and signed in, without using any of its quota."""
    entry = ENGINES[check_engine(engine)]
    base = {"id": engine, "name": entry["name"], "default_model": entry["default_model"],
            "models": entry["models"], "login": entry["login"], "installed": False, "signed_in": False, "path": None}
    try:
        path = find_executable(engine, config)
    except ModelError as error:
        return {**base, "message": str(error)}
    base.update(installed=True, path=path)
    try:
        if engine == "claude-code":
            code, out, _ = await _output(path, "auth", "status", env=claude_environment())
            account = json.loads(out or "{}")
            signed_in = (code == 0 and account.get("loggedIn") is True
                         and account.get("authMethod") == "claude.ai"
                         and account.get("apiProvider", "firstParty") == "firstParty")
        else:
            code, out, err = await _output(path, "login", "status")
            signed_in = code == 0 and "chatgpt" in (out + err).lower()
    except (OSError, ValueError, TimeoutError):
        signed_in = False
    message = (f"Signed in. ATRM uses your {entry['account']} plan through {entry['name']}; no API key needed."
               if signed_in else f"{entry['name']} is installed but not signed in with {entry['account']}. "
                                 f"Run `{entry['login']}` in a terminal, then check again.")
    return {**base, "signed_in": signed_in, "message": message}


def client_for(config):
    engine = engine_of(config)
    path = find_executable(engine, config)
    timeout = int(config.get("engine_timeout_seconds", 1800))
    if engine == "codex":
        from .codex_engine import CodexClient
        return CodexClient(config["model"], timeout=timeout, executable=path)
    from .claude_engine import ClaudeClient
    return ClaudeClient(config["model"], timeout=timeout, executable=path)
