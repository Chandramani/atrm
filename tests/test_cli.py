import json
import os
import sys
from pathlib import Path

import pytest
from conftest import call, fake_client, response, text

from atrm import cli

ROOT = Path(__file__).resolve().parents[1]


class Client:
    """Stands in for anthropic.AsyncAnthropic: an async context manager around a scripted client."""

    def __init__(self, scripted):
        self.scripted = scripted

    def __call__(self, **kwargs):
        return self

    async def __aenter__(self):
        return self.scripted

    async def __aexit__(self, *args):
        return False


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    with pytest.raises(SystemExit) as done:
        cli.main(["init"])
    assert done.value.code == 0
    return tmp_path


def atrm(monkeypatch, *argv, scripted=None):
    if scripted is not None:
        monkeypatch.setattr(cli.anthropic, "AsyncAnthropic", Client(scripted))
    with pytest.raises(SystemExit) as done:
        cli.main(list(argv))
    return done.value.code


def test_init_creates_a_working_folder_and_is_safe_to_repeat(project, capsys):
    assert (project / "atrm.toml").read_text() == cli.CONFIG_TEMPLATE == (ROOT / "atrm.example.toml").read_text()
    assert (project / ".env").stat().st_mode & 0o777 == 0o600
    assert "Northwind" in (project / "workspace/notes/sample.md").read_text()
    (project / "atrm.toml").write_text('model = "mine"\n')
    with pytest.raises(SystemExit):
        cli.main(["init"])
    assert (project / "atrm.toml").read_text() == 'model = "mine"\n'
    assert "already set up" in capsys.readouterr().out


def test_env_file_is_read_without_overriding_the_shell(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTON_T_SET", "shell")
    for name in ("ANTON_T_NEW", "ANTON_T_QUOTED", "ANTON_T_EMPTY"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / ".env").write_text("# note\nANTON_T_SET=file\nexport ANTON_T_NEW=abc\nANTON_T_QUOTED='x y'\nANTON_T_EMPTY=\n")
    cli.load_env(tmp_path / ".env")
    assert (os.environ["ANTON_T_SET"], os.environ["ANTON_T_NEW"], os.environ["ANTON_T_QUOTED"]) == ("shell", "abc", "x y")
    assert "ANTON_T_EMPTY" not in os.environ
    for name in ("ANTON_T_NEW", "ANTON_T_QUOTED"):
        monkeypatch.delenv(name)


def test_clear_messages_for_missing_setup(project, monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert atrm(monkeypatch, "run", "hi") == 1
    assert "No Anthropic API key found. Put ANTHROPIC_API_KEY=your-key in" in capsys.readouterr().err
    assert atrm(monkeypatch, "--config", "elsewhere.toml", "run", "hi") == 1
    assert "Run `atrm init` in this folder first" in capsys.readouterr().err
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    assert atrm(monkeypatch, "run", "hi", "--skill", "nope") == 1
    assert "Unknown skill: nope" in capsys.readouterr().err


def test_skills_lists_built_in_and_own(project, monkeypatch, capsys):
    (project / "skills/mine").mkdir()
    (project / "skills/mine/SKILL.md").write_text("---\nname: mine\ndescription: My skill\n---\nDo it.")
    assert atrm(monkeypatch, "skills") == 0
    out = capsys.readouterr().out
    assert "daily-brief:" in out and "mine: My skill (yours)" in out


def test_a_run_prints_only_the_answer_on_stdout_and_saves_the_session(project, monkeypatch, capsys):
    scripted = fake_client(
        response([call("search_files", {"query": "renewal"})], "tool_use", tokens=(1000, 50)),
        response([text("The renewal call is Thursday at 3pm.")], tokens=(200, 30), cache_read=1000),
    )
    assert atrm(monkeypatch, "run", "When is the renewal call?", "--session", "work", scripted=scripted) == 0
    captured = capsys.readouterr()
    assert captured.out == "The renewal call is Thursday at 3pm.\n"
    assert "→ search_files(query=renewal)" in captured.err and "✓" in captured.err
    assert "2 steps · 2,200 tokens in (1,000 from cache) · 80 out · $0.003" in captured.err
    saved = json.loads((project / ".atrm/sessions/work.json").read_text())
    assert saved["version"] == 2 and saved["context_tokens"] == 1230
    assert [m["role"] for m in saved["messages"]] == ["user", "assistant", "user", "assistant"]
    sent = scripted.messages.create.await_args_list[0].kwargs
    assert "Your workspace is a folder" in sent["system"] and "read_skill" in {t["name"] for t in sent["tools"]}
    assert "MCP servers connected now: none." in sent["system"] and "[mcp_servers.<name>]" in sent["system"]
    assert "present" not in {t["name"] for t in sent["tools"]} and "openui-lang" not in sent["system"]   # the command line writes text
    assert "Connected now: none." in sent["system"] and "what the user could switch on in the settings" in sent["system"]

    again = fake_client(response([text("Yes.")]))
    assert atrm(monkeypatch, "run", "Sure?", "--session", "work", "--quiet", scripted=again) == 0
    assert capsys.readouterr().err == ""
    assert again.messages.create.await_args.kwargs["messages"][4] == {"role": "user", "content": "Sure?"}


def test_writes_are_refused_without_a_terminal_unless_allowed(project, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    write = call("write_file", {"path": "briefs/today.md", "content": "Brief"})
    scripted = fake_client(response([write], "tool_use"), response([text("Could not save it.")]))
    assert atrm(monkeypatch, "run", "Brief me", "--skill", "daily-brief", scripted=scripted) == 0
    err = capsys.readouterr().err
    assert "✗ Action denied by user" in err
    assert "Refused because there is no terminal to ask in: write_file. Allow with --approve NAME" in err
    assert not (project / "workspace/briefs/today.md").exists()

    scripted = fake_client(response([write], "tool_use"), response([text("Saved.")]))
    assert atrm(monkeypatch, "run", "Brief me", "--approve", "write_file", "--new", scripted=scripted) == 0
    assert (project / "workspace/briefs/today.md").read_text() == "Brief"
    assert "Refused" not in capsys.readouterr().err
    assert len(list((project / ".atrm/sessions").glob("default.2*.json"))) == 1

    (project / "atrm.toml").write_text(cli.CONFIG_TEMPLATE.replace("auto_approve_tools = []", 'auto_approve_tools = ["append_file"]', 1))
    scripted = fake_client(response([call("append_file", {"path": "log.md", "content": "x"})], "tool_use"), response([text("ok")]))
    assert atrm(monkeypatch, "run", "Log it", "--no-skill", "--new", scripted=scripted) == 0
    assert (project / "workspace/log.md").read_text() == "x"


def test_exit_codes_for_step_limit_and_early_stop(project, monkeypatch):
    (project / "atrm.toml").write_text('model = "m"\nmax_steps = 1\n')
    looping = fake_client(repeat=response([call("list_files", {})], "tool_use"))
    assert atrm(monkeypatch, "run", "Loop", scripted=looping) == 2
    refused = fake_client(response([], "refusal"))
    assert atrm(monkeypatch, "run", "No", "--new", scripted=refused) == 3


def test_progress_survives_a_failure_part_way(project, monkeypatch, capsys):
    scripted = fake_client(response([call("list_files", {})], "tool_use"), RuntimeError("network down"))
    assert atrm(monkeypatch, "run", "Look around", scripted=scripted) == 1
    assert "RuntimeError: network down" in capsys.readouterr().err
    saved = json.loads((project / ".atrm/sessions/default.json").read_text())
    assert [m["role"] for m in saved["messages"]] == ["user", "assistant", "user"]
    resumed = fake_client(response([text("Back.")]))
    assert atrm(monkeypatch, "run", "Continue", "--no-skill", scripted=resumed) == 0
    assert resumed.messages.create.await_args.kwargs["messages"][3] == {"role": "user", "content": "Continue"}


def test_long_histories_are_summarised_and_the_transcript_kept(project, monkeypatch, capsys):
    sessions = project / ".atrm/sessions"
    sessions.mkdir(parents=True)
    old = [{"role": "user", "content": "Plan"}, {"role": "assistant", "content": [text("Planned")]}]
    (sessions / "default.json").write_text(json.dumps({"version": 2, "context_tokens": 200_000, "messages": old}))
    scripted = fake_client(response([text("Earlier: a plan was made.")]), response([text("Next step is X.")]))
    assert atrm(monkeypatch, "run", "What next?", scripted=scripted) == 0
    assert "History summarised" in capsys.readouterr().err
    sent = scripted.messages.create.await_args_list[1].kwargs["messages"]
    assert "Earlier: a plan was made." in sent[0]["content"] and sent[2]["content"] == "What next?"
    archives = list(sessions.glob("default.2*.json"))
    assert len(archives) == 1 and json.loads(archives[0].read_text())["messages"] == old


def test_old_session_files_still_load(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps([{"role": "user", "content": "hi"}]))
    assert cli.load_session(path) == ([{"role": "user", "content": "hi"}], 0)
    assert cli.load_session(tmp_path / "none.json") == ([], 0)


def test_doctor_reports_each_part_of_the_setup(project, monkeypatch, capsys):
    server = ROOT / "examples" / "notes_server.py"
    (project / "atrm.toml").write_text(
        f'model = "m"\n[mcp_servers.notes]\ncommand = "{sys.executable}"\nargs = ["{server}"]\n'
        'auto_approve_tools = ["list_notes"]\n[mcp_servers.broken]\ncommand = "atrm-no-such-program-xyz"\n')
    assert atrm(monkeypatch, "doctor") == 1
    out = capsys.readouterr().out
    assert "ok   key        found" in out and "ok   skills     10 built in, 0 of your own" in out
    assert "ok   mcp notes  2 tools, 1 run without asking" in out
    assert "FAIL mcp broken not connected" in out and "add --live" in out

    (project / "atrm.toml").write_text('model = "m"\n')
    assert atrm(monkeypatch, "doctor", "--live", scripted=fake_client(response([text("ready")]))) == 0
    assert "ok   model      m answered 'ready'" in capsys.readouterr().out
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert atrm(monkeypatch, "doctor") == 1
    assert "FAIL key" in capsys.readouterr().out
    assert atrm(monkeypatch, "doctor", "--live") == 1
    assert "not tried: there is no key to call it with" in capsys.readouterr().out


def test_memory_command_adds_lists_and_forgets(project, monkeypatch, capsys):
    assert atrm(monkeypatch, "memory") == 0
    assert "Nothing remembered yet." in capsys.readouterr().out
    assert atrm(monkeypatch, "memory", "add", "Reports to Sam", "--key", "manager") == 0
    assert atrm(monkeypatch, "memory", "add", "Reports to Priya", "--key", "manager") == 0
    assert atrm(monkeypatch, "memory", "add", "Briefs use British spelling", "--kind", "procedure") == 0
    out = capsys.readouterr().out
    assert out.count("add: ") == 2 and "update: " in out
    assert atrm(monkeypatch, "memory") == 0
    listed = capsys.readouterr().out
    assert "[manager] Reports to Priya" in listed and "Reports to Sam" not in listed and "procedure" in listed
    assert atrm(monkeypatch, "memory", "--all") == 0
    assert "Reports to Sam  (replaced)" in capsys.readouterr().out
    memory_id = next(line.split()[0] for line in listed.splitlines() if "Priya" in line)
    assert atrm(monkeypatch, "memory", "forget", memory_id) == 0
    assert atrm(monkeypatch, "memory", "forget", "nope") == 0
    out = capsys.readouterr().out
    assert "Forgotten." in out and "No memory has the id nope." in out
    assert "Priya" not in (project / ".atrm/memory.jsonl").read_text()
    assert (project / ".atrm/memory.jsonl").stat().st_mode & 0o777 == 0o600


def test_memory_reaches_the_next_session_and_each_run_leaves_a_record(project, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    remember = call("remember", {"kind": "procedure", "text": "Briefs use British spelling", "key": "spelling"})
    scripted = fake_client(response([remember], "tool_use"), response([text("Could not save that.")]))
    assert atrm(monkeypatch, "run", "Always use British spelling", "--session", "one", scripted=scripted) == 0
    assert "Refused because there is no terminal to ask in: remember." in capsys.readouterr().err
    scripted = fake_client(response([remember], "tool_use"), response([text("Noted.")]))
    assert atrm(monkeypatch, "run", "Always use British spelling", "--session", "one", "--approve", "remember",
                 scripted=scripted) == 0
    assert "British spelling" not in scripted.messages.create.await_args_list[0].kwargs["system"]

    other = fake_client(response([call("recall", {"query": "British spelling asked"})], "tool_use"), response([text("Yes.")]))
    assert atrm(monkeypatch, "run", "What do you know about me?", "--session", "two", scripted=other) == 0
    sent = other.messages.create.await_args_list[0].kwargs
    assert "- (procedure) Briefs use British spelling" in sent["system"]
    assert {"remember", "recall", "delegate", "read_scratch", "save_note"} <= {t["name"] for t in sent["tools"]}
    recalled = other.messages.create.await_args_list[1].kwargs["messages"][2]["content"][0]["content"]
    assert "[one] Asked: Always use British spelling Result: Noted." in recalled      # the record of the earlier run
    assert atrm(monkeypatch, "memory", "--episodes") == 0
    assert capsys.readouterr().out.count("episode") == 3

    (project / "atrm.toml").write_text('model = "m"\nmemory = false\nsubagents = false\n')
    plain = fake_client(response([text("ok")]))
    assert atrm(monkeypatch, "run", "hi", "--session", "three", scripted=plain) == 0
    sent = plain.messages.create.await_args.kwargs
    assert "British" not in sent["system"] and not {"remember", "delegate"} & {t["name"] for t in sent["tools"]}


def test_context_command_shows_what_would_be_sent_without_a_key(project, monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert atrm(monkeypatch, "memory", "add", "Reports to Priya") == 0
    capsys.readouterr()
    assert atrm(monkeypatch, "context", "Prepare today's brief", "--skill", "daily-brief") == 0
    out = capsys.readouterr().out
    for expected in ("System prompt sections:", "included", "Instructions", "Long-term memory", "Selected skill",
                     "Tools: 8 of 44 offered", "not offered for this task: append_file",
                     "Total before the conversation: about"):
        assert expected in out
    excluded = out.split("not offered for this task: ", 1)[1].splitlines()[0]
    assert {"append_file", "delegate", "edit_file"} <= set(excluded.split(", "))
    (project / "atrm.toml").write_text('model = "m"\nmax_tools = 0\n')
    assert atrm(monkeypatch, "context", "hi") == 0
    assert "Tools: 14 of 44 offered" in capsys.readouterr().out          # the built-in tools are always offered
