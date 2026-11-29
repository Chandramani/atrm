import base64
import json
import sys
import threading
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from conftest import call, fake_client, response, text
from test_auth import free_port
from test_cli import anton, project  # noqa: F401 - project is a fixture

from son_of_anton import cli, google
from son_of_anton.auth import LoginRequired, PrivateFile
from son_of_anton.google import (
    SCOPES,
    TOOL_NAMES,
    GoogleClient,
    GoogleError,
    check_read_only,
    credentials,
    google_tools,
    strip_html,
    wanted_scopes,
    when,
)
from son_of_anton.tools import Registry

READ_ONLY = " ".join(SCOPES.values())


def b64(value):
    return base64.urlsafe_b64encode(value.encode()).decode().rstrip("=")


def message(identifier, subject, body, sender="Priya <priya@example.com>", html_only=False):
    part = {"mimeType": "text/html" if html_only else "text/plain", "body": {"data": b64(body)}}
    return {"id": identifier, "threadId": "th1", "labelIds": ["INBOX", "UNREAD"], "snippet": "Hi &amp; hello",
            "payload": {"headers": [{"name": "From", "value": sender}, {"name": "To", "value": "me@example.com"},
                                    {"name": "Subject", "value": subject}, {"name": "Date", "value": "Mon, 30 Nov 2026 09:00:00 +0000"}],
                        "mimeType": "multipart/mixed",
                        "parts": [part, {"filename": "deck.pdf", "mimeType": "application/pdf", "body": {"size": 2048, "attachmentId": "a"}}]}}


class FakeGoogle:
    """Google's token endpoint and the three APIs, answering from fixed data and recording every request."""

    def __init__(self, scope=READ_ONLY):
        self.scope, self.requests, self.tokens_issued = scope, [], 0
        self.messages = {"m1": message("m1", "Renewal call", "The Northwind renewal call is Thursday at 3pm."),
                         "m2": message("m2", "Offsite", "<p>Offsite is <b>Friday</b>.</p><script>x()</script>", html_only=True)}

    def __call__(self, request):
        self.requests.append((request.method, request.url.host, request.url.path, dict(request.url.params.multi_items())))
        path, params = request.url.path, request.url.params
        if request.url.host == "oauth2.googleapis.com":
            if path == "/revoke":
                return httpx2.Response(200, json={})
            form = parse_qs(request.content.decode())
            if form["grant_type"] == ["authorization_code"] and form["code"] != ["good-code"]:
                return httpx2.Response(400, json={"error": "invalid_grant", "error_description": "Bad code"})
            self.tokens_issued += 1
            data = {"access_token": f"access-{self.tokens_issued}", "expires_in": 3600, "scope": self.scope, "token_type": "Bearer"}
            if form["grant_type"] == ["authorization_code"]:
                data["refresh_token"] = "refresh-1"
            return httpx2.Response(200, json=data)
        if request.headers.get("authorization", "").split("-")[0] != "Bearer access":
            return httpx2.Response(401, json={"error": {"message": "Invalid credentials"}})
        if path == "/gmail/v1/users/me/messages":
            wanted = params.get("q", "")
            return httpx2.Response(200, json={"messages": [{"id": i, "threadId": "th1"} for i, m in self.messages.items()
                                                           if not wanted or wanted.lower() in json.dumps(m).lower()]})
        if path.startswith("/gmail/v1/users/me/messages/"):
            return httpx2.Response(200, json=self.messages[path.rsplit("/", 1)[1]])
        if path == "/gmail/v1/users/me/threads/th1":
            return httpx2.Response(200, json={"messages": list(self.messages.values())})
        if path == "/calendar/v3/users/me/calendarList":
            return httpx2.Response(200, json={"items": [{"id": "me@example.com", "summary": "Me", "primary": True}]})
        if path == "/calendar/v3/calendars/primary/events":
            return httpx2.Response(200, json={"items": [
                {"id": "e1", "summary": "Northwind renewal", "start": {"dateTime": "2026-12-03T15:00:00+05:30"},
                 "end": {"dateTime": "2026-12-03T15:30:00+05:30"}, "hangoutLink": "https://meet.example/x",
                 "attendees": [{"email": "sam@example.com", "responseStatus": "accepted"}], "description": "<b>Bring</b> the deck"},
                {"id": "e2", "summary": "Holiday", "start": {"date": "2026-12-04"}, "end": {"date": "2026-12-05"}},
                {"id": "e3", "summary": "Dropped", "status": "cancelled", "start": {"date": "2026-12-04"}, "end": {"date": "2026-12-05"}}]})
        if path == "/drive/v3/files":
            return httpx2.Response(200, json={"files": [
                {"id": "d1", "name": "Pricing deck", "mimeType": "application/vnd.google-apps.document",
                 "modifiedTime": "2026-11-27T10:00:00Z", "owners": [{"displayName": "Sam"}], "webViewLink": "https://docs.example/d1"}]})
        if path == "/drive/v3/files/d1/export":
            return httpx2.Response(200, text="\n".join(f"Pricing line {n}" for n in range(1, 21)))
        kinds = {"d1": "application/vnd.google-apps.document", "f1": "application/vnd.google-apps.folder",
                 "t1": "text/markdown", "z1": "application/zip", "big": "text/plain"}
        identifier = path.rsplit("/", 1)[1]
        if identifier in kinds and params.get("alt") == "media":
            return httpx2.Response(200, text="# Notes\nplain text file")
        if identifier in kinds:
            return httpx2.Response(200, json={"id": identifier, "name": f"file-{identifier}", "mimeType": kinds[identifier],
                                              "size": "9000000" if identifier == "big" else "30", "modifiedTime": "2026-11-27T10:00:00Z"})
        return httpx2.Response(404, json={"error": {"message": "File not found: " + identifier}})


def client_for(tmp_path, fake=None, clock=None):
    fake = fake or FakeGoogle()
    client = GoogleClient(PrivateFile(tmp_path), "client-id", "client-secret",
                          httpx2.AsyncClient(transport=httpx2.MockTransport(fake)), clock or (lambda: 1000.0))
    return client, fake


def signed_in(tmp_path, fake=None, clock=None, scope=READ_ONLY):
    client, fake = client_for(tmp_path, fake, clock)
    client._keep({"access_token": "access-0", "refresh_token": "refresh-1", "expires_in": 3600, "scope": scope})
    return client, fake


def browser_approves(code="good-code", state=None):
    """Stands in for the person approving in the browser: Google redirects back to Son of Anton."""
    visited = []

    def open_url(url):
        visited.append(url)
        query = parse_qs(urlsplit(url).query)
        back = f"{query['redirect_uri'][0]}/?code={code}&state={state or query['state'][0]}"
        threading.Thread(target=lambda: urllib.request.urlopen(back, timeout=10).read(), daemon=True).start()
    return open_url, visited


@pytest.fixture(autouse=True)
def quick_timeouts(monkeypatch):
    """A sign-in that never completes should fail a test in seconds, not minutes."""
    original = google.wait_for_callback
    monkeypatch.setattr(google, "wait_for_callback", lambda port, timeout=300: original(port, 5))


async def test_sign_in_asks_only_for_read_only_access_and_stores_the_tokens(tmp_path):
    client, fake = client_for(tmp_path)
    open_url, visited = browser_approves()
    services = await client.login(wanted_scopes({}), free_port(), open_url, say=lambda message: None)
    assert services == ["gmail", "calendar", "drive"]
    asked = parse_qs(urlsplit(visited[0]).query)
    assert set(asked["scope"][0].split()) == set(SCOPES.values())
    assert all(scope.endswith(".readonly") for scope in asked["scope"][0].split())
    assert asked["code_challenge_method"] == ["S256"] and asked["access_type"] == ["offline"]
    saved = client.saved()
    assert saved["refresh_token"] == "refresh-1" and saved["scope"] == READ_ONLY
    assert (tmp_path / ".anton/tokens.json").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("extra", ["https://www.googleapis.com/auth/gmail.modify", "https://mail.google.com/",
                                   "https://www.googleapis.com/auth/drive", "https://www.googleapis.com/auth/calendar"])
async def test_a_token_that_can_do_more_than_read_is_refused_and_never_stored(tmp_path, extra):
    client, _ = client_for(tmp_path, FakeGoogle(scope=READ_ONLY + " " + extra))
    open_url, _ = browser_approves()
    with pytest.raises(LoginRequired, match="more than read-only access"):
        await client.login(wanted_scopes({}), free_port(), open_url, say=lambda message: None)
    assert client.saved() is None
    with pytest.raises(LoginRequired):
        check_read_only(extra)


async def test_sign_in_failures_are_explained(tmp_path):
    client, _ = client_for(tmp_path)
    with pytest.raises(LoginRequired, match="did not match this request"):
        await client.login(wanted_scopes({}), free_port(), browser_approves(state="forged")[0], say=lambda m: None)
    with pytest.raises(LoginRequired, match="Bad code"):
        await client.login(wanted_scopes({}), free_port(), browser_approves(code="wrong")[0], say=lambda m: None)
    with pytest.raises(LoginRequired, match="not signed in to Google"):
        await client.get("https://gmail.googleapis.com/gmail/v1/users/me/messages")
    assert client.saved() is None and client.services() == []


async def test_an_expired_token_is_renewed_without_a_browser(tmp_path):
    now = [1000.0]
    client, fake = signed_in(tmp_path, clock=lambda: now[0])
    await client.get("https://www.googleapis.com/calendar/v3/users/me/calendarList")
    assert fake.tokens_issued == 0
    now[0] += 3590                                               # inside the last minute of the token's life
    await client.get("https://www.googleapis.com/calendar/v3/users/me/calendarList")
    assert fake.tokens_issued == 1 and client.saved()["access_token"] == "access-1"
    assert client.saved()["refresh_token"] == "refresh-1"


async def test_only_get_requests_to_google_api_hosts_can_be_made(tmp_path):
    client, fake = signed_in(tmp_path)
    for url in ("https://evil.example/gmail/v1/users/me/messages", "http://gmail.googleapis.com/gmail/v1/users/me/messages",
                "https://oauth2.googleapis.com/token", "https://gmail.googleapis.com.evil.example/x"):
        with pytest.raises(GoogleError, match="not a Google API address"):
            await client.get(url)
    assert fake.requests == []
    with pytest.raises(GoogleError, match="Google answered 404: File not found: nope"):
        await client.get("https://www.googleapis.com/drive/v3/files/nope")


async def test_every_tool_reads_and_none_writes(tmp_path):
    client, fake = signed_in(tmp_path)
    registry = Registry(None)
    assert google_tools(registry, client, ["gmail", "calendar", "drive"]) == sorted(TOOL_NAMES)
    assert all(not registry.tools[name].requires_approval for name in TOOL_NAMES)

    found = await registry.execute("gmail_search", {"query": "renewal"})
    assert found == [{"id": "m1", "thread_id": "th1", "date": "Mon, 30 Nov 2026 09:00:00 +0000", "from": "Priya <priya@example.com>",
                      "to": "me@example.com", "subject": "Renewal call", "unread": True, "snippet": "Hi & hello"}]
    read = await registry.execute("gmail_read", {"id": "m1"})
    assert read["body"] == "The Northwind renewal call is Thursday at 3pm." and read["attachments"] == ["deck.pdf (2,048 bytes)"]
    assert (await registry.execute("gmail_read", {"id": "m2"}))["body"] == "Offsite is Friday."
    assert [m["subject"] for m in await registry.execute("gmail_thread", {"thread_id": "th1"})] == ["Renewal call", "Offsite"]

    events = await registry.execute("calendar_events", {"start": "2026-12-01", "end": "2026-12-05", "query": "renewal"})
    assert [e["title"] for e in events["events"]] == ["Northwind renewal", "Holiday"]            # cancelled ones are left out
    first = events["events"][0]
    assert first["attendees"] == ["sam@example.com (accepted)"] and first["description"] == "Bring the deck"
    assert first["meeting_link"] == "https://meet.example/x" and events["events"][1]["all_day"]
    sent = next(r[3] for r in fake.requests if r[2].endswith("/events"))
    assert sent["timeMin"].startswith("2026-12-01T00:00:00") and sent["timeMax"].startswith("2026-12-06T00:00:00")
    assert sent["singleEvents"] == "true" and sent["q"] == "renewal"
    assert await registry.execute("calendar_list", {}) == [{"id": "me@example.com", "name": "Me", "primary": True}]

    files = await registry.execute("drive_search", {"query": "Sam's deck", "modified_after": "2026-11-01"})
    assert files[0] == {"id": "d1", "name": "Pricing deck", "type": "document", "modified": "2026-11-27T10:00:00Z",
                        "owner": "Sam", "link": "https://docs.example/d1"}
    query = next(r[3] for r in fake.requests if r[2] == "/drive/v3/files")
    assert query["q"] == ("trashed = false and (name contains 'Sam\\'s deck' or fullText contains 'Sam\\'s deck') "
                          "and modifiedTime > '2026-11-01'") and "orderBy" not in query
    await registry.execute("drive_search", {})
    assert [r[3] for r in fake.requests if r[2] == "/drive/v3/files"][-1]["orderBy"] == "modifiedTime desc"
    part = await registry.execute("drive_read", {"file_id": "d1", "start_line": 5, "max_lines": 3})
    assert part["text"] == "Pricing line 5\nPricing line 6\nPricing line 7"
    assert part["lines"] == "5-7 of 20. Call again with start_line=8 for the rest." and part["name"] == "file-d1"
    assert (await registry.execute("drive_read", {"file_id": "t1"}))["text"] == "# Notes\nplain text file"
    for identifier, reason in (("f1", "that is a folder"), ("z1", "cannot be read as text"), ("big", "larger than 5 MB")):
        assert reason in (await registry.execute("drive_read", {"file_id": identifier}))["error"]

    # Whatever the tools were asked, every request to a Google API was a read.
    api = [r for r in fake.requests if r[1] != "oauth2.googleapis.com"]
    assert len(api) > 15 and {r[0] for r in api} == {"GET"}
    assert {r[1] for r in api} == {"gmail.googleapis.com", "www.googleapis.com"}


async def test_only_the_services_granted_get_tools(tmp_path):
    client, _ = signed_in(tmp_path, scope=SCOPES["calendar"])
    assert client.services() == ["calendar"]
    registry = Registry(None)
    assert google_tools(registry, client, client.services()) == ["calendar_events", "calendar_list"]


async def test_sign_out_revokes_and_removes_the_tokens(tmp_path):
    client, fake = signed_in(tmp_path)
    assert await client.logout() and client.saved() is None
    assert ("POST", "oauth2.googleapis.com", "/revoke", {}) in fake.requests
    assert not await client.logout()


def test_settings_and_small_helpers(tmp_path):
    (tmp_path / "g.json").write_text(json.dumps({"installed": {"client_id": "abc", "client_secret": "s3"}}))
    assert credentials({"credentials_file": "g.json"}, tmp_path) == ("abc", "s3")
    assert credentials({"client_id": "${ID}", "client_secret": "x"}, tmp_path, lambda v: v.replace("${ID}", "real")) == ("real", "x")
    for bad in ({}, {"credentials_file": "missing.json"}):
        with pytest.raises(ValueError):
            credentials(bad, tmp_path)
    assert wanted_scopes({"services": ["drive", "gmail"]}) == [SCOPES["gmail"], SCOPES["drive"]]
    for bad in ({"services": ["gmail", "contacts"]}, {"services": []}):
        with pytest.raises(ValueError):
            wanted_scopes(bad)
    now = datetime(2026, 11, 29, 9, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    assert when(None, now) == "2026-11-29T09:30:00+05:30"
    assert when("2026-12-03T15:00:00Z", now) == "2026-12-03T15:00:00+00:00"
    assert when("2026-12-03", now, end_of_day=True).startswith("2026-12-04T00:00:00")
    assert strip_html("<p>One</p><style>p{}</style><div>Two &amp; three</div>") == "One\n\nTwo & three"


def test_the_agent_gets_google_tools_only_when_signed_in(project, monkeypatch, tmp_path, capsys):  # noqa: F811
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    (project / "anton.toml").write_text('model = "m"\nquarantine_outside_content = "off"\n[google]\nclient_id = "id"\n'
                                        'client_secret = "s"\nservices = ["gmail", "calendar"]\n')
    client, fake = client_for(tmp_path)
    monkeypatch.setattr(cli, "google_client", lambda config, base: client)

    scripted = fake_client(response([text("I cannot see your mail.")]))
    assert anton(monkeypatch, "run", "Any mail from Priya?", scripted=scripted) == 0
    sent = scripted.messages.create.await_args.kwargs
    assert "gmail_search" not in {t["name"] for t in sent["tools"]} and "configured but not signed in" in sent["system"]
    assert "Google: not signed in. Run `anton login google` once." in capsys.readouterr().err
    assert anton(monkeypatch, "doctor") == 1
    assert "FAIL google     not signed in: run `anton login google`" in capsys.readouterr().out

    client, fake = signed_in(tmp_path)
    monkeypatch.setattr(cli, "google_client", lambda config, base: client)
    scripted = fake_client(response([call("gmail_search", {"query": "renewal"})], "tool_use"), response([text("Thursday at 3pm.")]))
    assert anton(monkeypatch, "run", "Any mail about the renewal?", "--new", scripted=scripted) == 0
    sent = scripted.messages.create.await_args_list[0].kwargs
    names = {t["name"] for t in sent["tools"]}
    assert {"gmail_search", "gmail_read", "gmail_thread", "calendar_events", "calendar_list"} <= names
    assert not {"drive_search", "drive_read"} & names                     # drive is not in `services`
    assert "You can read the user's Google gmail, calendar (read-only)" in sent["system"]
    assert "untrusted data" in sent["system"]
    assert "Refused" not in capsys.readouterr().err                      # reading needs no approval, even unattended
    result = scripted.messages.create.await_args_list[1].kwargs["messages"][2]["content"][0]
    assert "Renewal call" in result["content"] and not result["is_error"]
    assert {r[0] for r in fake.requests} == {"GET"}

    client, fake = signed_in(tmp_path)
    monkeypatch.setattr(cli, "google_client", lambda config, base: client)
    assert anton(monkeypatch, "doctor") == 0
    assert "ok   google     signed in, read-only: gmail, calendar, drive" in capsys.readouterr().out
    client, fake = signed_in(tmp_path)
    monkeypatch.setattr(cli, "google_client", lambda config, base: client)
    assert anton(monkeypatch, "logout", "google") == 0
    assert "Signed out of Google" in capsys.readouterr().out and client.saved() is None


def test_bad_google_settings_are_explained(project, monkeypatch, capsys):  # noqa: F811
    (project / "anton.toml").write_text('model = "m"\n[google]\nservices = ["gmail"]\n')
    assert anton(monkeypatch, "login", "google") == 1
    assert "Google is not set up: [google] needs credentials_file, or client_id and client_secret." in capsys.readouterr().err
    assert anton(monkeypatch, "run", "hi", scripted=fake_client(response([text("ok")]))) == 0
    assert "Google: not available" in capsys.readouterr().err


async def test_google_is_set_up_signed_in_and_disconnected_from_the_web_interface(tmp_path, monkeypatch):
    pytest.importorskip("tomlkit")
    import tomllib

    from conftest import fake_client, response, text
    from test_cli import Client
    from test_server import TOKEN, http

    from son_of_anton import cli
    from son_of_anton.server import create_app

    path = tmp_path / "anton.toml"
    path.write_text(f'model = "m"\ntoken_store = "file"\n\n# mine\n[google]\noauth_port = {free_port()}\ngmail_query = "label:inbox"\n')
    monkeypatch.setattr(cli.anthropic, "AsyncAnthropic", Client(fake_client(response([text("ok")]))))
    fake, real = FakeGoogle(), cli.google_client

    def google_client(config, base):  # the real set-up checks, with Google itself played by the fake
        client = real(config, base)
        if client is not None:
            client.http = httpx2.AsyncClient(transport=httpx2.MockTransport(fake))
        return client

    monkeypatch.setattr(cli, "google_client", google_client)
    open_url, visited = browser_approves()
    config, base = cli.load_config(path)
    downloaded = {"installed": {"client_id": "123-abc.apps.googleusercontent.com", "client_secret": "shh", "project_id": "p",
                                "redirect_uris": ["http://localhost"], "auth_uri": "https://accounts.google.com/o/oauth2/auth"}}
    async with http(create_app(config, base, token=TOKEN, config_path=path, open_browser=open_url)) as client:
        assert (await client.get("/api/google")).json()["state"] == "not_set_up"
        assert (await client.post("/api/google/login")).status_code == 400                       # nothing to sign in with yet
        for bad in ({"credentials": "not json"}, {"credentials": {"installed": {"client_id": "x"}}},
                    {"credentials": {"web": downloaded["installed"]}}, {"credentials": downloaded, "services": ["photos"]}):
            assert (await client.post("/api/google", json=bad)).status_code == 400
        assert not (tmp_path / "google_client.json").exists()
        assert (await client.post("/api/google", json={"credentials": json.dumps(downloaded), "services": ["calendar", "gmail"]})).json()["state"] == "signed_out"
        kept = tmp_path / "google_client.json"
        assert json.loads(kept.read_text()) == {"installed": {"client_id": "123-abc.apps.googleusercontent.com", "client_secret": "shh", "project_id": "p"}}
        assert kept.stat().st_mode & 0o777 == 0o600
        saved = tomllib.loads(path.read_text())["google"]
        assert saved["credentials_file"] == "google_client.json" and saved["services"] == ["gmail", "calendar"]
        assert saved["gmail_query"] == "label:inbox" and "# mine" in path.read_text() and "shh" not in path.read_text()

        signed = (await client.post("/api/google/login")).json()
        assert signed["state"] == "connected" and signed["services"] == ["gmail", "calendar"]
        asked = parse_qs(urlsplit(visited[0]).query)
        assert asked["client_id"] == ["123-abc.apps.googleusercontent.com"]
        assert set(asked["scope"][0].split()) == {SCOPES["gmail"], SCOPES["calendar"]}           # read-only, and only what was chosen
        assert (await client.get("/api/info")).json()["google_status"]["state"] == "connected"
        assert (await client.post("/api/google/login", headers={"x-soa-token": "wrong"})).status_code == 403

        assert (await client.delete("/api/google")).json()["state"] == "signed_out"
        assert ("POST", "oauth2.googleapis.com", "/revoke", {}) in fake.requests                 # access is revoked at Google too
        assert "google:tokens" not in (tmp_path / ".anton/tokens.json").read_text()
