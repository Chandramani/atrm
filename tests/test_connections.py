import json
import sys
import tomllib

import httpx2
import pytest
from conftest import fake_client, response, text
from test_cli import project  # noqa: F401 - project is a fixture
from test_mcp import SERVER
from test_server import TOKEN, app_for, http, run

from son_of_anton import settings

pytest.importorskip("tomlkit")
NOTES = {"transport": "stdio", "command": sys.executable, "args": [str(SERVER)], "read_only_tools": ["list_notes"],
         "local_only": True}


def test_settings_are_checked_before_anything_is_saved():
    block, token = settings.clean("docs", {"transport": "http", "url": "https://mcp.example.com/mcp", "auth": "oauth",
                                           "allowed_hosts": ["example.com "], "trusted": True, "private": False})
    assert block == {"transport": "http", "url": "https://mcp.example.com/mcp", "auth": "oauth",
                     "allowed_hosts": ["example.com"], "trusted": True, "private": False} and token is None
    block, token = settings.clean("my-crm", {"transport": "http", "url": "http://localhost:9000/mcp", "auth": "token", "token": " s3cret "})
    assert block["headers"] == {"Authorization": "Bearer ${MCP_MY_CRM_TOKEN}"} and token == ("MCP_MY_CRM_TOKEN", "s3cret")
    assert "s3cret" not in json.dumps(block)
    assert settings.clean("x", {"transport": "http", "url": "https://a.example", "auth": "token", "keep_token": True})[1] is None
    block, _ = settings.clean("notes", {"transport": "stdio", "command": " python ", "args": ["server.py"], "local_only": True})
    assert block == {"transport": "stdio", "command": "python", "args": ["server.py"], "local_only": True}
    for name, given in [("bad name", NOTES), ("google", NOTES), ("", NOTES), ("a", {"transport": "carrier"}),
                        ("a", {"transport": "http", "url": "ftp://x"}), ("a", {"transport": "http", "url": "https://x", "auth": "token"}),
                        ("a", {"transport": "http", "url": "https://x", "auth": "magic"}), ("a", {"transport": "stdio", "command": ""}),
                        ("a", {"transport": "stdio", "command": "x", "args": "one two"}),
                        ("a", {"transport": "stdio", "command": "x", "read_only_tools": [1]})]:
        with pytest.raises(settings.SettingsError):
            settings.clean(name, given)


def test_the_settings_file_keeps_its_comments_and_secrets_go_to_the_private_file(tmp_path):
    path = tmp_path / "anton.toml"
    path.write_text('# my settings\nmodel = "m"   # the model\n\n[pricing]\ninput = 2.0\n')
    settings.save_server(path, "notes", NOTES)
    settings.save_server(path, "crm", {"transport": "http", "url": "https://crm.example/mcp",
                                       "headers": {"Authorization": "Bearer ${MCP_CRM_TOKEN}"}})
    written = path.read_text()
    assert written.startswith('# my settings\nmodel = "m"   # the model\n') and "[mcp_servers.notes]" in written
    loaded = tomllib.loads(written)
    assert loaded["mcp_servers"]["notes"] == NOTES and loaded["pricing"] == {"input": 2.0}
    assert loaded["mcp_servers"]["crm"]["headers"] == {"Authorization": "Bearer ${MCP_CRM_TOKEN}"}
    settings.save_server(path, "notes", {**NOTES, "read_only_tools": []})                     # saving again replaces
    assert tomllib.loads(path.read_text())["mcp_servers"]["notes"]["read_only_tools"] == []
    assert settings.remove_server(path, "notes") and not settings.remove_server(path, "notes")
    assert list(tomllib.loads(path.read_text())["mcp_servers"]) == ["crm"] and "# my settings" in path.read_text()

    env = tmp_path / ".env"
    env.write_text("ANTHROPIC_API_KEY=abc\nMCP_CRM_TOKEN=old\n")
    settings.set_secret(env, "MCP_CRM_TOKEN", "new-token")
    assert env.read_text() == "ANTHROPIC_API_KEY=abc\nMCP_CRM_TOKEN=new-token\n" and env.stat().st_mode & 0o777 == 0o600
    shown = settings.describe("crm", loaded["mcp_servers"]["crm"], connected={}, failed={"crm": "no answer"})
    assert shown["auth"] == "token" and shown["status"] == "failed" and "Bearer" not in json.dumps(shown)


async def test_a_connection_can_be_tested_added_used_and_removed_from_the_interface(project, monkeypatch):  # noqa: F811
    model = fake_client(response([text("hello")]), response([text("again")]), response([text("third")]))
    app = app_for(project, monkeypatch, model)
    async with http(app) as client:
        await run(client, "t", "hi")
        assert (await client.get("/api/connections")).json() == {"connections": []}

        tried = (await client.post("/api/connections/test", json={"name": "notes", "settings": NOTES})).json()
        assert tried["ok"] and [tool["name"] for tool in tried["tools"]] == ["list_notes", "add_note"]
        assert tried["tools"][0]["description"] == "List text notes."
        assert "mcp_servers" not in (project / "anton.toml").read_text()                    # testing saves nothing

        saved = (await client.post("/api/connections?thread=t", json={"name": "notes", "settings": NOTES})).json()
        assert saved["busy"] == []
        entry = saved["connections"][0]
        assert (entry["name"], entry["status"], entry["tools"]) == ("notes", "connected", ["list_notes", "add_note"])
        assert entry["read_only_tools"] == ["list_notes"] and entry["local_only"] and entry["target"].endswith("notes_server.py")
        assert tomllib.loads((project / "anton.toml").read_text())["mcp_servers"]["notes"]["command"] == sys.executable

        await run(client, "t", "what can you do now?", run_id="r2")                         # same conversation, new tools
        sent = model.messages.create.await_args.kwargs
        assert "notes__list_notes" in {tool["name"] for tool in sent["tools"]}
        assert "MCP servers connected now: notes (2 tools)." in sent["system"]
        assert [m["content"] for m in sent["messages"] if m["role"] == "user"] == ["hi", "what can you do now?"]
        info = (await client.get("/api/info", params={"thread": "t"})).json()
        assert info["connections"][0]["status"] == "connected" and info["mcp"]["connected"] == ["notes"]

        failing = (await client.post("/api/connections/test", json={"name": "gone", "settings": {
            "transport": "http", "url": "http://127.0.0.1:9/mcp"}})).json()
        assert not failing["ok"] and "Connect" in failing["reason"]

        removed = (await client.delete("/api/connections/notes?thread=t")).json()
        assert removed["connections"] == [] and "notes" not in (project / "anton.toml").read_text()
        await run(client, "t", "and now?", run_id="r3")
        assert "notes__list_notes" not in {tool["name"] for tool in model.messages.create.await_args.kwargs["tools"]}


async def test_tokens_are_kept_private_and_bad_requests_are_explained(project, monkeypatch):  # noqa: F811
    monkeypatch.delenv("MCP_CRM_TOKEN", raising=False)
    app = app_for(project, monkeypatch, fake_client(response([text("hi")])))
    async with http(app) as client:
        body = {"name": "crm", "settings": {"transport": "http", "url": "http://127.0.0.1:9/mcp", "auth": "token", "token": "tok-123"}}
        saved = await client.post("/api/connections", json=body)
        assert saved.status_code == 200 and "tok-123" not in saved.text
        assert saved.json()["connections"][0]["auth"] == "token"
        assert "tok-123" not in (project / "anton.toml").read_text()
        assert "MCP_CRM_TOKEN=tok-123" in (project / ".env").read_text()
        assert (project / ".env").stat().st_mode & 0o777 == 0o600
        body["settings"]["token"] = ""                                                       # editing without retyping the token
        assert (await client.post("/api/connections", json=body)).status_code == 200
        assert "MCP_CRM_TOKEN=tok-123" in (project / ".env").read_text()

        bad = await client.post("/api/connections", json={"name": "bad name", "settings": NOTES})
        assert bad.status_code == 400 and "letters, digits" in bad.json()["error"]
        assert (await client.delete("/api/connections/nope")).status_code == 400
        assert (await client.post("/api/connections/crm/login")).json()["error"].startswith("crm is not a saved connection that signs in")
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://127.0.0.1:8765") as stranger:
        for call in (stranger.get("/api/connections"), stranger.post("/api/connections", json={"name": "x", "settings": NOTES}),
                     stranger.post("/api/connections/test", json={"name": "x", "settings": NOTES}), stranger.delete("/api/connections/crm")):
            assert (await call).status_code == 403
        cross = {"x-soa-token": TOKEN, "origin": "https://evil.example"}
        assert (await stranger.post("/api/connections", json={"name": "x", "settings": NOTES}, headers=cross)).status_code == 403
