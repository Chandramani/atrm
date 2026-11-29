import json
from email import policy
from email.parser import BytesParser

import httpx2
import pytest

from son_of_anton.auth import LoginRequired, PrivateFile
from son_of_anton.google import (
    SCOPES,
    WRITE_SCOPES,
    GoogleClient,
    GoogleError,
    google_tools,
    wanted_scopes,
)
from son_of_anton.google_actions import WRITE_TOOL_NAMES, ActionStore
from son_of_anton.tools import Registry


class CalendarAndDrive:
    def __init__(self):
        self.requests, self.resources = [], {}
        self.lose_response = False
        self.fail = None
        self.generated = 0

    def __call__(self, request):
        self.requests.append(request)
        path = request.url.path
        if request.method == "GET" and path.endswith("generateIds"):
            self.generated += 1
            return httpx2.Response(200, json={"ids": [f"drive-{self.generated}"]})
        if request.method == "GET":
            identifier = path.rsplit("/", 1)[-1]
            if identifier not in self.resources:
                return httpx2.Response(404, json={"error": {"message": "not found"}})
            return httpx2.Response(200, json=self.resources[identifier])
        if self.fail:
            return httpx2.Response(self.fail, json={"error": {"message": "conflict"}})
        if request.headers.get("content-type", "").startswith("multipart/related"):
            message = BytesParser(policy=policy.default).parsebytes(
                b"Content-Type: " + request.headers["content-type"].encode() + b"\r\n\r\n" + request.content)
            parts = list(message.iter_parts())
            body = json.loads(parts[0].get_payload(decode=True))
            body["text"] = parts[1].get_payload(decode=True).decode()
        else:
            body = json.loads(request.content) if request.content else {}
        identifier = body.get("id") or path.rsplit("/", 1)[-1]
        item = {**self.resources.get(identifier, {}), **body, "id": identifier, "etag": '"v2"'}
        self.resources[identifier] = item
        if self.lose_response:
            self.lose_response = False
            raise httpx2.ReadTimeout("response lost after commit")
        return httpx2.Response(204) if request.method == "DELETE" else httpx2.Response(200, json=item)


async def approve(*args):
    return True


def setup(tmp_path, writes=("calendar", "drive"), approval=approve):
    fake = CalendarAndDrive()
    google = GoogleClient(PrivateFile(tmp_path), "client", "secret",
                          httpx2.AsyncClient(transport=httpx2.MockTransport(fake)), write_services=writes)
    google._keep({"access_token": "not-real", "refresh_token": "not-real-refresh", "expires_in": 3600,
                  "scope": " ".join([*SCOPES.values(), *(WRITE_SCOPES[s] for s in writes)])})
    registry = Registry(approval)
    google_tools(registry, google, list(SCOPES), action_path=tmp_path / ".anton/actions.sqlite")
    return registry, google, fake


def event(**extra):
    return {"action_id": "review-event", "calendar_id": "primary", "title": "Review chapter",
            "start": "2027-01-12T10:00:00+05:30", "end": "2027-01-12T10:30:00+05:30",
            "attendees": ["reviewer@example.test"], "send_updates": "all", **extra}


def file(**extra):
    return {"action_id": "chapter-file", "name": "chapter.md", "content": "# Chapter\nDraft",
            "mime_type": "text/markdown", **extra}


def writes(fake):
    return [request for request in fake.requests if request.method != "GET"]


def test_scopes_are_explicit_and_gmail_never_writable():
    assert wanted_scopes({}) == list(SCOPES.values())
    requested = wanted_scopes({"services": ["calendar", "drive"], "write_services": ["drive"]})
    assert WRITE_SCOPES["drive"] in requested and WRITE_SCOPES["calendar"] not in requested
    for value in (["gmail"], ["other"]):
        with pytest.raises(ValueError):
            wanted_scopes({"write_services": value})


async def test_write_tokens_require_explicit_configuration(tmp_path):
    google = GoogleClient(PrivateFile(tmp_path), "client", "secret")
    with pytest.raises(LoginRequired):
        google._keep({"access_token": "x", "scope": WRITE_SCOPES["calendar"]})
    assert google.saved() is None
    await google.http.aclose()


async def test_write_tools_require_approval_and_reads_still_work(tmp_path):
    registry, google, fake = setup(tmp_path)
    assert all(registry.tools[name].requires_approval for name in WRITE_TOOL_NAMES if name != "google_action_status")
    assert all(registry.tools[name].network for name in WRITE_TOOL_NAMES if name != "google_action_status")
    async def deny(*args):
        return False
    registry.approve = deny
    assert "denied" in (await registry.execute("calendar_create", event()))["error"]
    assert writes(fake) == []
    await google.http.aclose()


async def test_calendar_create_persists_and_recovers_without_second_post(tmp_path):
    registry, google, fake = setup(tmp_path)
    fake.lose_response = True
    assert (await registry.execute("calendar_create", event()))["state"] == "unknown"
    resumed = Registry(approve)
    google_tools(resumed, google, list(SCOPES), action_path=tmp_path / ".anton/actions.sqlite")
    recovered = await resumed.execute("calendar_create", event())
    assert recovered["state"] == "succeeded"
    assert recovered["result"]["summary"] == "Review chapter"
    assert len(writes(fake)) == 1 and len(fake.resources) == 1
    assert writes(fake)[0].url.params["sendUpdates"] == "all"
    assert (tmp_path / ".anton/actions.sqlite").stat().st_mode & 0o777 == 0o600
    await google.http.aclose()


async def test_changed_payload_and_fresh_duplicate_id_cannot_bypass_recovery(tmp_path):
    registry, google, fake = setup(tmp_path)
    await registry.execute("calendar_create", event())
    assert "different arguments" in (await registry.execute("calendar_create", event(title="Changed")))["error"]
    assert "already exists" in (await registry.execute("calendar_create", event(action_id="fresh-id")))["error"]
    assert len(writes(fake)) == 1
    await google.http.aclose()


async def test_calendar_invalid_time_never_writes(tmp_path):
    registry, google, fake = setup(tmp_path)
    assert "timezone" in (await registry.execute("calendar_create", event(start="2027-01-12T10:00:00")))["error"]
    assert writes(fake) == []
    await google.http.aclose()


async def test_calendar_edit_requires_etag_and_has_explicit_notification_choice(tmp_path):
    registry, google, fake = setup(tmp_path)
    args = event(event_id="existing", etag='"v1"', send_updates="none")
    result = await registry.execute("calendar_update", args)
    assert result["state"] == "succeeded"
    request = writes(fake)[0]
    assert request.method == "PATCH" and request.headers["if-match"] == '"v1"'
    assert request.url.params["sendUpdates"] == "none"
    fake.fail = 412
    assert (await registry.execute("calendar_cancel", {"action_id": "cancel", "calendar_id": "primary",
           "event_id": "existing", "etag": '"old"', "send_updates": "all"}))["state"] == "rejected"
    await google.http.aclose()


async def test_drive_file_uses_preallocated_id_and_recovers_lost_upload(tmp_path):
    registry, google, fake = setup(tmp_path)
    fake.lose_response = True
    assert (await registry.execute("drive_create", file()))["state"] == "unknown"
    recovered = await registry.execute("drive_create", file())
    assert recovered["state"] == "succeeded" and recovered["resource"] == "drive-1"
    assert recovered["result"]["text"] == "# Chapter\nDraft"
    assert fake.generated == 1 and len(writes(fake)) == 1
    await google.http.aclose()


async def test_drive_folder_create_and_scoped_text_update(tmp_path):
    registry, google, fake = setup(tmp_path)
    folder = await registry.execute("drive_create", file(action_id="folder", name="Book", content="", folder=True))
    assert folder["result"]["mimeType"] == "application/vnd.google-apps.folder"
    created = await registry.execute("drive_create", file())
    changed = await registry.execute("drive_update", file(action_id="edit", file_id=created["resource"], content="Revised"))
    assert changed["state"] == "succeeded" and changed["result"]["text"] == "Revised"
    trashed = await registry.execute("drive_trash", {"action_id": "trash", "file_id": created["resource"]})
    assert trashed["result"]["trashed"] is True
    await google.http.aclose()


async def test_uncertain_update_is_not_replayed(tmp_path):
    registry, google, fake = setup(tmp_path)
    fake.lose_response = True
    args = event(event_id="existing", etag='"v1"')
    assert (await registry.execute("calendar_update", args))["state"] == "unknown"
    assert (await registry.execute("calendar_update", args))["state"] == "unknown"
    assert len(writes(fake)) == 1
    await google.http.aclose()


async def test_unknown_create_with_404_requires_review(tmp_path):
    registry, google, fake = setup(tmp_path)
    fake.lose_response = True
    await registry.execute("calendar_create", event())
    fake.resources.clear()
    assert (await registry.execute("calendar_create", event()))["state"] == "needs_review"
    assert len(writes(fake)) == 1
    await google.http.aclose()


async def test_disabling_writes_immediately_blocks_transport(tmp_path):
    _, google, fake = setup(tmp_path)
    google.write_services.clear()
    assert google.writable() == [] and google.services() == list(SCOPES)
    with pytest.raises(GoogleError):
        await google.request("POST", "https://www.googleapis.com/drive/v3/files", json={})
    assert fake.requests == []
    await google.http.aclose()


async def test_no_gmail_write_or_external_host_even_with_write_consent(tmp_path):
    _, google, fake = setup(tmp_path)
    for url in ("https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                "https://evil.example/drive/v3/files", "https://www.googleapis.com/other"):
        with pytest.raises(GoogleError):
            await google.request("POST", url, json={})
    assert writes(fake) == []
    await google.http.aclose()


async def test_folder_restrictions_apply_to_writes(tmp_path):
    _, google, fake = setup(tmp_path)
    registry = Registry(approve)
    google_tools(registry, google, list(SCOPES), drive_folders=["allowed"],
                 action_path=tmp_path / ".anton/scoped.sqlite")
    assert "drive_folders" in (await registry.execute("drive_create", file(parent_id="elsewhere")))["error"]
    assert writes(fake) == []
    await google.http.aclose()


def test_crashed_worker_lease_and_account_binding(tmp_path):
    now = [0]
    store = ActionStore(tmp_path / "actions.sqlite", clock=lambda: now[0])
    store.reserve("action", "calendar_create", "account", {"title": "Review"}, "resource")
    claim, claimed = store.claim("action")
    assert claimed
    assert not store.claim("action")[1]
    now[0] = 121
    assert store.claim("action")[0]["state"] == "unknown"
    store.finish(claim, "succeeded", {"id": "late"})
    assert store.status("action")["state"] == "unknown"
    with pytest.raises(GoogleError, match="sign-in"):
        store.reserve("action", "calendar_create", "different-account", {"title": "Review"})


async def test_changed_permission_policy_blocks_an_already_open_client(tmp_path):
    _, google, fake = setup(tmp_path)
    allowed = ["calendar", "drive"]
    google.write_policy = lambda: allowed
    assert google.writable() == allowed
    allowed.clear()
    with pytest.raises(GoogleError):
        await google.request("POST", "https://www.googleapis.com/drive/v3/files", json={})
    assert not writes(fake)
    await google.http.aclose()


async def test_web_permission_endpoint_saves_only_explicit_writes(tmp_path, monkeypatch):
    import tomllib

    from conftest import fake_client, response, text
    from test_cli import Client
    from test_server import TOKEN, http

    from son_of_anton import cli
    from son_of_anton.server import create_app

    path = tmp_path / "anton.toml"
    path.write_text('model="m"\n[google]\nclient_id="id"\nclient_secret="s"\nservices=["calendar","drive"]\n')
    _, google, _ = setup(tmp_path, writes=())
    monkeypatch.setattr(cli, "google_client", lambda config, base: google)
    monkeypatch.setattr(cli.anthropic, "AsyncAnthropic", Client(fake_client(response([text("ok")]))))
    config, base = cli.load_config(path)
    async with http(create_app(config, base, token=TOKEN, config_path=path)) as client:
        assert (await client.post("/api/google/permissions", json={"write_services": ["gmail"]})).status_code == 400
        assert (await client.post("/api/google/permissions", headers={"x-soa-token": "bad"},
                                  json={"write_services": ["calendar"]})).status_code == 403
        result = await client.post("/api/google/permissions", json={"write_services": ["calendar"]})
        assert result.status_code == 200
        assert result.json()["configured_writes"] == ["calendar"]
        assert result.json()["write_services"] == []  # Saving settings alone does not grant scope.
        assert tomllib.loads(path.read_text())["google"]["write_services"] == ["calendar"]
    await google.http.aclose()


async def test_conflicting_resource_marker_cannot_confirm_success(tmp_path):
    registry, google, fake = setup(tmp_path)
    fake.lose_response = True
    await registry.execute("calendar_create", event())
    next(iter(fake.resources.values()))["extendedProperties"]["private"]["antonPayload"] = "changed"
    result = await registry.execute("calendar_create", event())
    assert result["state"] == "needs_review" and len(writes(fake)) == 1
    await google.http.aclose()


async def test_drive_native_doc_overwrite_is_refused(tmp_path):
    registry, google, fake = setup(tmp_path)
    fake.resources["native"] = {"id": "native", "mimeType": "application/vnd.google-apps.document"}
    result = await registry.execute("drive_update", file(file_id="native"))
    assert "native Docs" in result["error"] and not writes(fake)
    await google.http.aclose()
