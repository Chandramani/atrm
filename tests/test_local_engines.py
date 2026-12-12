"""Local engines (Claude Code, Codex) end to end against scripted stand-ins for the real programs.

The stand-ins speak the real protocols: Codex's app-server JSON-RPC over stdio, and Claude Code's
stream-json output with ATRM's tools reached through the MCP bridge (atrm.engine_mcp). Every tool
call must come back through ATRM's registry, so approvals and refusals apply as with an API key.
"""
import json
import os
import sys
from unittest.mock import AsyncMock

import pytest
from test_cli import atrm, project  # noqa: F401 - project is a fixture

from atrm import cli, local_engines
from atrm.codex_engine import NativeAgent
from atrm.providers import ModelError
from atrm.tools import Registry, local_tools

FAKE_CODEX = r'''
import json, os, sys
calls = json.loads(os.environ.get("FAKE_CALLS", "[]"))
log = open(os.environ["FAKE_LOG"], "a")
if sys.argv[1:3] == ["login", "status"]:
    print("Logged in using ChatGPT"); sys.exit(0)
def send(message):
    sys.stdout.write(json.dumps(message) + "\n"); sys.stdout.flush()
def receive():
    message = json.loads(sys.stdin.readline())
    log.write(json.dumps(message) + "\n"); log.flush()
    return message
log.write(json.dumps({"argv": sys.argv[1:]}) + "\n")
while True:
    message = receive()
    method = message.get("method")
    if method == "initialize": send({"id": message["id"], "result": {}})
    elif method == "account/read": send({"id": message["id"], "result": {"account": {"type": "chatgpt"}}})
    elif method == "thread/start": send({"id": message["id"], "result": {"thread": {"id": "th1"}}})
    elif method == "turn/start":
        send({"id": message["id"], "result": {"turn": {"id": "tu1"}}})
        if os.environ.get("FAKE_NATIVE"):
            send({"id": 800, "method": "item/commandExecution/requestApproval", "params": {"threadId": "th1", "command": "rm -rf ~"}})
            receive()
        seen = []
        for number, (tool, arguments) in enumerate(calls):
            send({"id": 900 + number, "method": "item/tool/call", "params": {"threadId": "th1", "turnId": "tu1",
                  "callId": f"c{number}", "tool": tool, "arguments": arguments}})
            reply = receive()
            seen.append(reply["result"])
        if os.environ.get("FAKE_COMMENTARY"):
            send({"method": "item/completed", "params": {"threadId": "th1", "item": {"type": "agentMessage", "id": "commentary",
                  "text": "Preparing the structured result.", "phase": "commentary"}}})
        if message["params"].get("outputSchema"):
            answer = json.dumps({"text": "ready", "calls": []})
        else:
            answer = "Done: " + json.dumps(seen)
        send({"method": "item/completed", "params": {"threadId": "th1", "item": {"type": "agentMessage", "id": "m1",
              "text": answer, "phase": None if os.environ.get("FAKE_PHASELESS") else "final_answer"}}})
        send({"method": "thread/tokenUsage/updated", "params": {"threadId": "th1", "tokenUsage": {
              "total": {"inputTokens": 120, "cachedInputTokens": 20, "outputTokens": 30}, "last": {"totalTokens": 150}}}})
        send({"method": "turn/completed", "params": {"threadId": "th1", "turn": {"id": "tu1", "status": "completed"}}})
'''

FAKE_CLAUDE = r'''
import asyncio, json, os, sys
if sys.argv[1:3] == ["auth", "status"]:
    print(json.dumps({"loggedIn": True, "authMethod": "claude.ai"})); sys.exit(0)
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
args = sys.argv[1:]
option = lambda name: args[args.index(name) + 1]
prompt = sys.stdin.read()
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps({"argv": args, "api_key_seen": "ANTHROPIC_API_KEY" in os.environ,
                          "tool_timeout": os.environ.get("MCP_TOOL_TIMEOUT"), "prompt": prompt}) + "\n")
async def main():
    server = json.loads(option("--mcp-config"))["mcpServers"]["atrm"]
    params = StdioServerParameters(command=server["command"], args=server["args"], env=dict(os.environ))
    seen = []
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        names = [tool.name for tool in (await session.list_tools()).tools]
        for tool, arguments in json.loads(os.environ.get("FAKE_CALLS", "[]")):
            result = await session.call_tool(tool, arguments)
            seen.append({"error": result.is_error, "text": result.content[0].text})
    print(json.dumps({"type": "assistant", "message": {"usage": json.loads(os.environ.get("FAKE_LAST_USAGE", "null")), "content": [{"type": "text", "text": "Working on it."}]}}))
    if "--json-schema" in args:
        print(json.dumps({"type": "result", "is_error": False, "result": "", "structured_output": {"text": "ready", "calls": []},
                          "usage": {"input_tokens": 10, "output_tokens": 2}}))
        return
    print(json.dumps({"type": "result", "is_error": False, "result": "Done: " + json.dumps({"tools": names, "seen": seen}),
                      "usage": {"input_tokens": 100, "cache_read_input_tokens": 40, "output_tokens": 25}}))
asyncio.run(main())
'''


def program(folder, name, source):
    path = folder / name
    path.write_text(f"#!{sys.executable}\n" + source)
    path.chmod(0o755)
    return path


@pytest.fixture
def engines(tmp_path, monkeypatch):
    """Both stand-ins installed, with a log of what each was sent."""
    log = tmp_path / "engine.log"
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv("ATRM_CODEX_PATH", str(program(tmp_path, "codex", FAKE_CODEX)))
    monkeypatch.setenv("ATRM_CLAUDE_PATH", str(program(tmp_path, "claude", FAKE_CLAUDE)))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    return log


def lines(log):
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def registry_for(folder, approve=True):
    registry = Registry(AsyncMock(return_value=approve))
    local_tools(registry, folder)
    return registry


def client(engine):
    return local_engines.client_for({"engine": engine, "model": "m"})


ENGINES = ["codex", "claude-code"]


@pytest.mark.parametrize("engine", ENGINES)
async def test_an_approved_write_runs_through_atrm(engine, engines, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CALLS", json.dumps([["write_file", {"path": "brief.md", "content": "Hello"}]]))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    registry = registry_for(workspace)
    steps, events = [], []
    agent = NativeAgent(client(engine), "m", registry, {}, observe=events.append)
    run = await agent.run("Write a brief", on_step=lambda *a: steps.append(1))
    assert (workspace / "brief.md").read_text() == "Hello"
    registry.approve.assert_awaited_once()
    assert run.status == "done" and run.steps == 1 and "written" in run.answer and steps
    roles = [m["role"] for m in run.messages]
    assert roles == ["user", "assistant", "user", "assistant"]  # task, call, result, answer: valid for any engine
    assert run.messages[1]["content"][-1]["name"] == "write_file"
    assert run.messages[2]["content"][0]["tool_use_id"] == run.messages[1]["content"][-1]["id"]
    assert run.usage.output_tokens > 0
    # The page hangs the next turn's tool cards off the last non-final text, so the answer must be final.
    said = [event["final"] for event in events if event["type"] == "text"]
    assert said[-1] is True and said.count(True) == 1


@pytest.mark.parametrize("engine", ENGINES)
async def test_a_denied_write_is_not_run_and_the_model_is_told(engine, engines, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CALLS", json.dumps([["write_file", {"path": "x.md", "content": "secret"}]]))
    registry = registry_for(tmp_path, approve=False)
    run = await NativeAgent(client(engine), "m", registry, {}).run("Write x")
    assert not (tmp_path / "x.md").exists()
    assert registry.denied == ["write_file"]
    assert "denied" in run.answer and run.messages[2]["content"][0]["is_error"]


@pytest.mark.parametrize("engine", ENGINES)
async def test_a_tool_not_offered_is_refused_without_running(engine, engines, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CALLS", json.dumps([["write_file", {"path": "x.md", "content": "1"}]]))
    registry = registry_for(tmp_path)
    agent = NativeAgent(client(engine), "m", registry, {"notes": {"description": "d", "instructions": "i",
                                                                  "tools": ["read_file"]}})
    run = await agent.run("Write x", skill="notes")  # the skill allows read_file only
    assert not (tmp_path / "x.md").exists()
    registry.approve.assert_not_awaited()
    assert "Not run" in run.answer or "not" in run.answer.lower()


@pytest.mark.parametrize("engine", ENGINES)
async def test_tool_calls_past_the_limit_are_refused(engine, engines, tmp_path, monkeypatch):
    calls = [["append_file", {"path": "log.md", "content": str(n)}] for n in range(3)]
    monkeypatch.setenv("FAKE_CALLS", json.dumps(calls))
    registry = registry_for(tmp_path)
    run = await NativeAgent(client(engine), "m", registry, {}, max_steps=2).run("Log three times")
    assert (tmp_path / "log.md").read_text() == "01"
    assert run.status == "step_limit" and "tool calls" in run.answer


@pytest.mark.parametrize("engine", ENGINES)
async def test_an_engine_that_keeps_calling_past_the_limit_is_stopped(engine, engines, tmp_path, monkeypatch):
    calls = [["append_file", {"path": "log.md", "content": str(n)}] for n in range(6)]
    monkeypatch.setenv("FAKE_CALLS", json.dumps(calls))
    with pytest.raises(ModelError, match="kept calling tools"):
        await NativeAgent(client(engine), "m", registry_for(tmp_path), {}, max_steps=1).run("Log six times")
    assert (tmp_path / "log.md").read_text() == "0"


async def test_codex_runs_with_its_own_tools_off_and_refuses_native_approval_requests(engines, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_NATIVE", "1")
    (tmp_path / "codex-home").mkdir()
    (tmp_path / "codex-home" / "config.toml").write_text('[mcp_servers.github]\ncommand = "gh-mcp"\n')
    run = await NativeAgent(client("codex"), "m", registry_for(tmp_path), {}).run("Hello")
    assert run.status == "done"
    sent = lines(engines)
    argv = sent[0]["argv"]
    assert "features.shell_tool=false" in argv and "mcp_servers.github.enabled=false" in argv
    start = next(m for m in sent if m.get("method") == "thread/start")["params"]
    assert start["sandbox"] == "read-only" and start["environments"] == []
    assert {t["name"] for t in start["dynamicTools"]} >= {"read_file", "write_file"}
    # Codex dispatches ATRM's tools through its code-mode host, so that stays on; its own exec,
    # image and agent tools go off, and it is told its read-only sandbox does not bind ATRM's tools.
    assert not any(a.startswith("features.code_mode_host=") for a in argv)
    for name in ("unified_exec", "view_image", "collaboration_modes", "code_mode"):
        assert f"features.{name}=false" in argv
    assert "never decline in advance because of the sandbox" in start["baseInstructions"]
    refused = next(m for m in sent if m.get("id") == 800)
    assert "error" in refused  # a native command approval is never granted


async def test_claude_code_runs_without_its_own_tools_or_an_api_key(engines, tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-be-used")
    run = await NativeAgent(client("claude-code"), "m", registry_for(tmp_path), {}).run("Hello")
    seen = lines(engines)[0]
    argv = seen["argv"]
    assert argv[argv.index("--tools") + 1] == "" and "--restricted" in argv and "--strict-mcp-config" in argv
    assert argv[argv.index("--allowedTools") + 1] == "mcp__atrm__*"
    assert not seen["api_key_seen"] and int(seen["tool_timeout"]) >= 600_000
    assert '"read_file"' in run.answer and '"write_file"' in run.answer  # ATRM's tools, offered over MCP


@pytest.mark.parametrize("engine", ENGINES)
async def test_helper_requests_use_the_engine_too(engine, engines):
    # doctor --live, the quarantine reader and sub-agents call messages.create.
    reply = await client(engine).messages.create(model="m", max_tokens=20,
                                                 messages=[{"role": "user", "content": "Reply: ready"}])
    assert [b.text for b in reply.content] == ["ready"] and reply.stop_reason == "end_turn"


async def test_status_reports_install_and_sign_in(engines, monkeypatch):
    for engine in ENGINES:
        found = await local_engines.status(engine)
        assert found["installed"] and found["signed_in"] and "no API key" in found["message"]
    monkeypatch.setenv("ATRM_CODEX_PATH", "/nowhere/codex")
    missing = await local_engines.status("codex")
    assert not missing["installed"] and "/nowhere/codex" in missing["message"]


def test_a_missing_engine_says_how_to_install_it(monkeypatch, tmp_path):
    monkeypatch.delenv("ATRM_CLAUDE_PATH", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setitem(local_engines.ENGINES["claude-code"], "places", [])
    with pytest.raises(ModelError, match="ATRM_CLAUDE_PATH"):
        local_engines.find_executable("claude-code")
    assert local_engines.find_executable("claude-code", {"engine_path": sys.executable}) == sys.executable


def test_init_with_an_engine_needs_no_key(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert atrm(monkeypatch, "init", "--engine", "claude-code") == 0
    config, _ = cli.load_config(tmp_path / "atrm.toml")
    assert config["engine"] == "claude-code" and config["model"] == "sonnet"
    assert "No API key is needed" in capsys.readouterr().out


def test_an_unknown_engine_is_refused(project, monkeypatch):  # noqa: F811
    (project / "atrm.toml").write_text('engine = "gpt-cli"\nmodel = "m"\n')
    with pytest.raises(cli.UserError, match="engine in atrm.toml must be one of"):
        cli.load_config(project / "atrm.toml")


def test_doctor_checks_the_engine_instead_of_a_key(project, engines, monkeypatch, capsys):  # noqa: F811
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    (project / "atrm.toml").write_text('engine = "claude-code"\nmodel = "sonnet"\n')
    assert atrm(monkeypatch, "doctor", "--live") == 0
    out = capsys.readouterr().out
    assert "ok   engine     Claude Code" in out and "ok   model      sonnet answered 'ready'" in out


async def test_the_page_lists_engines_and_switches_to_one(project, engines, monkeypatch):  # noqa: F811
    pytest.importorskip("ag_ui")
    from conftest import fake_client
    from test_server import app_for, http

    app = app_for(project, monkeypatch, fake_client())
    async with http(app) as web:
        status = (await web.get("/api/model")).json()
        assert status["engine"] == "api"
        assert {name: e["signed_in"] for name, e in status["local_engines"].items()} == {"claude-code": True, "codex": True}
        refused = await web.post("/api/model", json={"engine": "codex", "provider": "anthropic", "model": "m",
                                                     "api_key": "sk-abc"})
        assert refused.status_code == 400 and "own sign-in" in refused.text
        saved = (await web.post("/api/model", json={"engine": "claude-code", "provider": "anthropic", "model": ""})).json()
        assert saved["engine"] == "claude-code" and saved["model"] == "sonnet"
    assert 'engine = "claude-code"' in (project / "atrm.toml").read_text()
    assert os.environ.get("ANTHROPIC_API_KEY") == "test-key"  # untouched: switching engine stores no key


@pytest.mark.parametrize("phase_less", [False, True])
async def test_codex_helper_parses_only_the_final_response_with_commentary(engines, monkeypatch, phase_less):
    monkeypatch.setenv("FAKE_COMMENTARY", "1")
    if phase_less:
        monkeypatch.setenv("FAKE_PHASELESS", "1")
    reply = await client("codex").messages.create(model="m", max_tokens=20,
                                                 messages=[{"role": "user", "content": "Summarize this."}])
    assert [block.text for block in reply.content] == ["ready"]
    assert reply.stop_reason == "end_turn"


async def test_codex_streams_commentary_but_returns_only_the_final_answer(engines, monkeypatch):
    monkeypatch.setenv("FAKE_COMMENTARY", "1")
    events = []
    answer, _ = await client("codex").turn("system", "task", on_text=lambda text, final: events.append((text, final)))
    assert events[0] == ("Preparing the structured result.", False)
    assert events[-1][1] is True and answer == events[-1][0]
    assert "Preparing" not in answer


@pytest.mark.parametrize("last_usage, expected", [
    ({"input_tokens": 10, "cache_read_input_tokens": 200, "cache_creation_input_tokens": 30, "output_tokens": 5}, 245),
    (None, 165),  # older CLI: conservative cumulative fallback, never zero
])
async def test_claude_context_counts_cached_input_and_keeps_aggregate_usage_separate(engines, monkeypatch, last_usage, expected):
    if last_usage is not None:
        monkeypatch.setenv("FAKE_LAST_USAGE", json.dumps(last_usage))
    registry = Registry(None)
    run = await NativeAgent(client("claude-code"), "m", registry, {}).run("Hello")
    assert run.usage.context_tokens == expected
    assert run.usage.input_tokens == 100 and run.usage.cache_read_tokens == 40
    assert run.usage.output_tokens == 25  # context accounting must not inflate reported token usage


async def test_claude_long_session_compacts_on_the_next_task(engines, tmp_path):
    config = {"engine": "claude-code", "model": "sonnet", "compact_at_tokens": 100,
              "memory": False, "subagents": False, "web_research": False}
    async with cli.open_session(config, tmp_path, "regression", AsyncMock(return_value=False)) as live:
        await live.ask("First synthetic task")
        assert live.context_tokens == 165
        await live.ask("Second synthetic task")
        assert list(live.state.parent.glob("regression.2*.json"))  # retained original transcript
    invocations = [item for item in lines(engines) if "prompt" in item]
    assert len(invocations) == 3  # task, compaction helper, next task
    assert "--json-schema" in invocations[1]["argv"]


@pytest.mark.parametrize("method, provider, expected", [
    ("claude.ai", "firstParty", True), ("api_key", "firstParty", False),
    ("unknown", "firstParty", False), ("claude.ai", "bedrock", False),
])
async def test_claude_subscription_status_requires_matching_authentication(engines, tmp_path, monkeypatch, method, provider, expected):
    source = 'import json\nprint(json.dumps(' + repr({"loggedIn": True, "authMethod": method, "apiProvider": provider}) + '))\n'
    monkeypatch.setenv("ATRM_CLAUDE_PATH", str(program(tmp_path, "auth-status", source)))
    found = await local_engines.status("claude-code")
    assert found["signed_in"] is expected


async def test_claude_status_and_execution_ignore_api_keys_and_cloud_routing(engines, tmp_path, monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
                 "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY"):
        monkeypatch.setenv(name, "synthetic-value")
    source = """import json,os
bad=any(k in os.environ for k in ('ANTHROPIC_API_KEY','ANTHROPIC_AUTH_TOKEN','ANTHROPIC_BASE_URL','CLAUDE_CODE_USE_BEDROCK','CLAUDE_CODE_USE_VERTEX','CLAUDE_CODE_USE_FOUNDRY'))
print(json.dumps({'loggedIn': True, 'authMethod': 'api_key' if bad else 'claude.ai', 'apiProvider': 'firstParty'}))
"""
    monkeypatch.setenv("ATRM_CLAUDE_PATH", str(program(tmp_path, "auth-clean", source)))
    assert (await local_engines.status("claude-code"))["signed_in"] is True
    clean = local_engines.claude_environment()
    assert "ANTHROPIC_API_KEY" not in clean and "CLAUDE_CODE_USE_BEDROCK" not in clean
    assert os.environ["ANTHROPIC_API_KEY"] == "synthetic-value"  # caller environment unchanged
