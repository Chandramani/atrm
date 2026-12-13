# The antonAction/antonPayload remote properties are stable receipt protocol keys.
# Keep them unchanged so pending pre-rename actions can still reconcile safely.
"""Approved Google writes with persisted action identity and conservative recovery.

Creates recover by preallocated resource ID. Uncertain updates/deletions are never
silently retried. This module has no background autonomous retry worker.
"""

import hashlib
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager, nullcontext
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from jsonschema import validate

from .google import CALENDAR, DRIVE, GoogleError
from .tools import MAX_CHARS, Tool, object_schema

WRITE_TOOL_NAMES = ("calendar_create", "calendar_update", "calendar_cancel", "drive_create",
                    "drive_update", "drive_trash", "google_action_status")
GRANT_TOOL_NAMES = ("google_action_prepare", "google_action_reconcile")
TEXT_TYPES = ("text/plain", "text/markdown", "text/csv", "application/json")


def stable_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


class ActionStore:
    def __init__(self, path, clock=time.time, *, workspace=None, require_grants=False, operations=None):
        self.path, self.clock = Path(path), clock
        self.workspace = hashlib.sha256(str(Path(workspace).resolve() if workspace is not None else self.path.parent.resolve()).encode()).hexdigest()
        self.require_grants = require_grants
        self.operations = operations
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.tx() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS actions (
                id TEXT PRIMARY KEY, operation TEXT, account TEXT, payload TEXT,
                resource TEXT, state TEXT, lease REAL, token TEXT, result TEXT, error TEXT,
                created REAL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS action_grants (
                action_id TEXT PRIMARY KEY, binding TEXT, version INTEGER, decision TEXT, updated REAL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS grant_history (
                action_id TEXT, version INTEGER, decision TEXT, binding TEXT, updated REAL,
                PRIMARY KEY(action_id,version))""")
            db.execute("""CREATE TABLE IF NOT EXISTS action_admissions (
                action_id TEXT PRIMARY KEY, grant_version INTEGER, binding TEXT, token TEXT, admitted REAL)""")
        self.path.chmod(0o600)

    @contextmanager
    def tx(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def reserve(self, identifier, operation, account, payload, resource=None):
        body = stable_json({k: v for k, v in payload.items() if k != "action_id"})
        with self.tx() as db:
            row = db.execute("SELECT * FROM actions WHERE id=?", (identifier,)).fetchone()
            if row:
                if (row["operation"], row["account"], row["payload"]) != (operation, account, body):
                    raise GoogleError("action_id already belongs to different arguments or Google sign-in")
                return dict(row)
            duplicate = db.execute("""SELECT id FROM actions WHERE operation=? AND account=?
                AND payload=? AND state != 'rejected' AND created>?""",
                (operation, account, body, self.clock() - 86400)).fetchone()
            if duplicate:
                raise GoogleError(f"This exact action already exists as {duplicate['id']}. "
                                  "Inspect google_action_status and reuse that action_id.")
            db.execute("INSERT INTO actions VALUES (?,?,?,?,?,'prepared',NULL,NULL,NULL,NULL,?)",
                       (identifier, operation, account, body, resource, self.clock()))
            return dict(db.execute("SELECT * FROM actions WHERE id=?", (identifier,)).fetchone())

    def _binding(self, action):
        return hashlib.sha256(stable_json({'operation': action['operation'], 'account': action['account'],
                                          'payload': action['payload'], 'workspace': self.workspace}).encode()).hexdigest()

    def action(self, identifier):
        with self.tx() as db:
            row = db.execute('SELECT * FROM actions WHERE id=?', (identifier,)).fetchone()
            if row is None:
                raise GoogleError('No recorded action with this action_id')
            return dict(row)

    def reconciliation_action(self, identifier):
        # Expiry means uncertain/in-flight, never that a worker is dead or a retry is safe.
        with self.tx() as db:
            db.execute("UPDATE actions SET state='unknown' WHERE id=? AND state='executing' AND lease<=?",
                       (identifier, self.clock()))
        return self.action(identifier)

    def prepare_grant(self, identifier):
        with self.tx() as db:
            action = db.execute('SELECT * FROM actions WHERE id=?', (identifier,)).fetchone()
            if action is None:
                raise GoogleError('Prepare the exact action before requesting approval')
            binding = self._binding(action)
            existing = db.execute('SELECT * FROM action_grants WHERE action_id=?', (identifier,)).fetchone()
            if existing:
                if existing['binding'] != binding:
                    raise GoogleError('Approval belongs to a different workspace or action binding')
            else:
                if action['state'] != 'prepared':
                    raise GoogleError('An already admitted or uncertain action cannot gain a fresh grant')
                db.execute("INSERT INTO action_grants VALUES (?,?,1,'requested',?)",
                           (identifier, binding, self.clock()))
                db.execute("INSERT INTO grant_history VALUES (?,1,'requested',?,?)",
                           (identifier, binding, self.clock()))
        return self.grant_status(identifier)

    def grant_status(self, identifier):
        with self.tx() as db:
            row = db.execute('SELECT * FROM action_grants WHERE action_id=?', (identifier,)).fetchone()
            action = db.execute('SELECT * FROM actions WHERE id=?', (identifier,)).fetchone()
            if row is None or action is None:
                raise GoogleError('No exact approval request for this action_id')
            result = dict(row)
            result['matches_current_scope'] = row['binding'] == self._binding(action)
            result['operation'], result['account'], result['payload'] = action['operation'], action['account'], json.loads(action['payload'])
            result['history'] = [dict(r) for r in db.execute(
                'SELECT version,decision,binding,updated FROM grant_history WHERE action_id=? ORDER BY version', (identifier,))]
            result['admissions'] = [dict(r) for r in db.execute(
                'SELECT grant_version,binding,token,admitted FROM action_admissions WHERE action_id=?', (identifier,))]
            return result

    def decide_grant(self, identifier, expected_version, approve):
        if type(expected_version) is not int or expected_version < 1:
            raise GoogleError('An exact current approval version is required')
        with self.tx() as db:
            row = db.execute('SELECT * FROM action_grants WHERE action_id=?', (identifier,)).fetchone()
            action = db.execute('SELECT * FROM actions WHERE id=?', (identifier,)).fetchone()
            if row is None or row['version'] != expected_version:
                raise GoogleError('Stale approval version; inspect the exact request again')
            if approve and (action['state'] != 'prepared' or row['binding'] != self._binding(action)):
                raise GoogleError('Only an unadmitted exact action in this workspace can be approved')
            decision = 'approved' if approve else 'revoked'
            version = expected_version + 1
            db.execute('UPDATE action_grants SET version=?,decision=?,updated=? WHERE action_id=?',
                       (version, decision, self.clock(), identifier))
            db.execute('INSERT INTO grant_history VALUES (?,?,?,?,?)',
                       (identifier, version, decision, row['binding'], self.clock()))
        return self.grant_status(identifier)

    def claim(self, identifier):
        action = self.action(identifier)
        guard = (self.operations.admission('Google write')
                 if self.operations is not None and action['state'] == 'prepared' else nullcontext())
        with guard:
            return self._claim(identifier)

    def _claim(self, identifier):
        with self.tx() as db:
            row = dict(db.execute("SELECT * FROM actions WHERE id=?", (identifier,)).fetchone())
            if row["state"] == "executing" and row["lease"] <= self.clock():
                db.execute("UPDATE actions SET state='unknown' WHERE id=?", (identifier,))
                row["state"] = "unknown"
            if row["state"] != "prepared":
                return row, False
            grant = db.execute('SELECT * FROM action_grants WHERE action_id=?', (identifier,)).fetchone()
            if (self.require_grants or grant is not None) and (grant is None or grant['decision'] != 'approved' or grant['binding'] != self._binding(row)):
                raise GoogleError('Exact current action approval is required; use google_action_prepare then atrm grants')
            row.update(state="executing", token=uuid.uuid4().hex, lease=self.clock() + 120)
            if grant is not None:
                db.execute('INSERT INTO action_admissions VALUES (?,?,?,?,?)',
                           (identifier, grant['version'], grant['binding'], row['token'], self.clock()))
            db.execute("UPDATE actions SET state=?,token=?,lease=? WHERE id=?",
                       (row["state"], row["token"], row["lease"], identifier))
            return row, True

    def resource(self, action, resource):
        with self.tx() as db:
            changed = db.execute("UPDATE actions SET resource=? WHERE id=? AND token=? AND state='executing'",
                                 (resource, action["id"], action["token"])).rowcount
            if not changed:
                raise GoogleError("Action worker claim changed; no write attempted")

    def finish(self, action, state, result=None, error=None):
        with self.tx() as db:
            # Only the original execution claim may finish an active write. A recovery
            # read may resolve unknown, but cannot overwrite a concurrently active worker.
            if action["state"] == "executing":
                condition, params = "state='executing' AND token=?", (action["token"],)
            else:
                condition, params = "state IN ('unknown','needs_review')", ()
            db.execute(f"UPDATE actions SET state=?,result=?,error=?,lease=NULL WHERE id=? AND {condition}",
                       (state, stable_json(result) if result is not None else None, error, action["id"], *params))

    def status(self, identifier):
        with self.tx() as db:
            row = db.execute("SELECT id,state,resource,result,error,lease FROM actions WHERE id=?",
                             (identifier,)).fetchone()
            if not row:
                raise GoogleError("No recorded action with this action_id")
            value = dict(row)
            if value["state"] == "executing" and value["lease"] <= self.clock():
                value["state"] = "unknown"
            value["result"] = json.loads(value["result"]) if value["result"] else None
            value.pop("lease")
            return value


def public_grant(grant):
    return {**grant, 'admissions': [{key: value for key, value in admission.items() if key != 'token'}
                                   for admission in grant.get('admissions', [])]}


def validate_event(args):
    start, end = (datetime.fromisoformat(args[key].replace("Z", "+00:00")) for key in ("start", "end"))
    if start.utcoffset() is None or end.utcoffset() is None or end <= start:
        raise GoogleError("Use full start/end timestamps with timezone offsets; end must follow start")
    body = {"summary": args["title"], "start": {"dateTime": start.isoformat()},
            "end": {"dateTime": end.isoformat()},
            "description": args.get("description", ""), "location": args.get("location", ""),
            "attendees": [{"email": address} for address in sorted(set(args["attendees"]))]}
    return body


def google_write_tools(registry, google, path, services, folders=(), *, require_grants=False, workspace=None, operations=None):
    store = ActionStore(path, workspace=workspace, require_grants=require_grants, operations=operations)
    # Bind existing action IDs to this consented sign-in without storing the token.
    account = hashlib.sha256((google.saved().get("refresh_token") or "").encode()).hexdigest()
    string = {"type": "string", "minLength": 1, "maxLength": 1000}
    action_property = {"type": "string", "minLength": 1, "maxLength": 200,
                       "description": "Stable ID for this approved action. Reuse it after errors or restarts."}
    updates = {"type": "string", "enum": ["all", "none"],
               "description": "Explicitly choose whether Google should notify attendees."}

    async def recover(action, resource_url):
        try:
            if action["operation"].startswith("drive_"):
                item = await google.get(resource_url, {"fields": "id,name,mimeType,webViewLink,appProperties,trashed",
                                                       "supportsAllDrives": "true"})
                marker = item.get("appProperties", {})
                match = marker.get("antonAction") == action["resource"] and not item.get("trashed")
            else:
                item = await google.get(resource_url)
                marker = item.get("extendedProperties", {}).get("private", {})
                match = marker.get("antonAction") == action["resource"] and item.get("status") != "cancelled"
            expected_hash = hashlib.sha256(action["payload"].encode()).hexdigest()
            if match and marker.get("antonPayload") == expected_hash and item.get("id") == action["resource"]:
                store.finish(action, "succeeded", item)
            else:
                store.finish(action, "needs_review", error="Resource identity conflicts or resource was changed/deleted")
        except GoogleError as exc:
            # A 404 can hide propagation delay or a completed-then-deleted resource.
            # No blind resubmission, even when Drive permits same-ID retry.
            store.finish(action, "needs_review", error=f"Cannot confirm earlier create: {exc}")
        return store.status(action["id"])

    async def perform(name, args, body=None, method="POST", url=None, params=None, mime=None):
        if name.startswith("drive_") and folders:
            if name == "drive_create":
                if args.get("parent_id") not in folders:
                    raise GoogleError("Choose a parent_id listed in drive_folders")
            else:
                meta = await google.get(f"{DRIVE}/files/{quote(args['file_id'], safe='')}",
                                        {"fields": "parents", "supportsAllDrives": "true"})
                if not set(meta.get("parents", [])) & set(folders):
                    raise GoogleError("This file is outside drive_folders")
        resource = uuid.uuid4().hex if name == "calendar_create" else args.get("event_id") or args.get("file_id")
        action = store.reserve(args["action_id"], name, account, args, resource)
        resource = action["resource"] or resource
        action, claimed = store.claim(action["id"])
        create = name in ("calendar_create", "drive_create")
        if not claimed:
            if create and action["state"] in ("unknown", "needs_review") and action["resource"]:
                target = (f"{DRIVE}/files/{quote(action['resource'], safe='')}" if name == "drive_create"
                          else f"{url}/{action['resource']}")
                return await recover(action, target)
            return store.status(action["id"])
        try:
            if name == 'calendar_create' and not action['resource']:
                store.resource(action, resource)
                action['resource'] = resource
            if name == "drive_create":
                generated = await google.get(DRIVE + "/files/generateIds", {"count": 1, "space": "drive", "type": "files"})
                resource = generated["ids"][0]
                store.resource(action, resource)
                action["resource"] = resource
            if create:
                marker = {"antonAction": resource, "antonPayload": hashlib.sha256(action["payload"].encode()).hexdigest()}
                body["id"] = resource
                if name == "calendar_create":
                    body["extendedProperties"] = {"private": marker}
                else:
                    body["appProperties"] = marker
            headers = {"If-Match": args["etag"]} if args.get("etag") else {}
            if mime:
                boundary = "anton_" + uuid.uuid4().hex
                content = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
                           + json.dumps(body) + f"\r\n--{boundary}\r\nContent-Type: {mime}\r\n\r\n"
                           + args["content"] + f"\r\n--{boundary}--\r\n").encode()
                headers["Content-Type"] = f"multipart/related; boundary={boundary}"
                result = await google.request(method, url, params=params, content=content, headers=headers)
            else:
                result = await google.request(method, url, params=params, json=body, headers=headers)
            store.finish(action, "succeeded", result)
        except GoogleError as exc:
            status = getattr(exc, "status", None)
            if create and status == 409:
                action["state"] = "unknown"
                # End the active claim before recovery can resolve its unknown state.
                original = {**action, "state": "executing"}
                store.finish(original, "unknown", error=str(exc))
                target = (f"{DRIVE}/files/{quote(resource, safe='')}" if name == "drive_create"
                          else f"{url}/{resource}")
                return await recover(action, target)
            state = "rejected" if status and 400 <= status < 500 and status not in (408, 409, 429) else "unknown"
            store.finish(action, state, error=str(exc))
        except BaseException as exc:
            store.finish(action, "unknown", error=f"{type(exc).__name__}: outcome not confirmed; reuse action_id")
            if not isinstance(exc, Exception):
                raise
        return store.status(action["id"])

    def add(name, description, properties, required, handler):
        registry.add(Tool(name, description + " Reuse action_id after any error. Unknown outcomes require "
                          "review; never bypass them with another ID.",
                          object_schema({"action_id": action_property, **properties}, ["action_id", *required]),
                          handler, True, True, private=True, network=True))

    if "calendar" in services:
        fields = {"calendar_id": string, "title": string, "start": string, "end": string,
                  "attendees": {"type": "array", "items": {"type": "string", "format": "email"}, "maxItems": 50},
                  "send_updates": updates, "description": {"type": "string", "maxLength": MAX_CHARS},
                  "location": string}
        required = ["calendar_id", "title", "start", "end", "attendees", "send_updates"]

        async def create_event(args):
            body = validate_event(args)
            return await perform("calendar_create", args, body, url=f"{CALENDAR}/calendars/{quote(args['calendar_id'], safe='')}/events",
                                 params={"sendUpdates": args["send_updates"]})

        async def update_event(args):
            body = validate_event(args)
            for optional in ("description", "location"):
                if optional not in args:
                    body.pop(optional)
            return await perform("calendar_update", args, body, "PATCH",
                                 f"{CALENDAR}/calendars/{quote(args['calendar_id'], safe='')}/events/{quote(args['event_id'], safe='')}",
                                 {"sendUpdates": args["send_updates"]})

        async def cancel_event(args):
            return await perform("calendar_cancel", args, method="DELETE",
                                 url=f"{CALENDAR}/calendars/{quote(args['calendar_id'], safe='')}/events/{quote(args['event_id'], safe='')}",
                                 params={"sendUpdates": args["send_updates"]})

        add("calendar_create", "Create a timed calendar event after checking availability and confirming "
            "the exact calendar, timezone, attendees and notification choice.", fields, required, create_event)
        add("calendar_update", "Replace the listed event fields, including the complete attendee list. "
            "Read the event first and pass its exact etag to prevent lost updates.",
            {**fields, "event_id": string, "etag": string}, [*required, "event_id", "etag"], update_event)
        add("calendar_cancel", "Cancel an event, with explicit notification choice. Read its exact etag first.",
            {"calendar_id": string, "event_id": string, "etag": string, "send_updates": updates},
            ["calendar_id", "event_id", "etag", "send_updates"], cancel_event)

    if "drive" in services:
        text_fields = {"name": string, "content": {"type": "string", "maxLength": MAX_CHARS},
                       "mime_type": {"type": "string", "enum": list(TEXT_TYPES)}}

        async def create_file(args):
            folder = args.get("folder", False)
            if folder and args["content"]:
                raise GoogleError("Folder content must be empty")
            body = {"name": args["name"], "mimeType": "application/vnd.google-apps.folder" if folder else args["mime_type"]}
            if args.get("parent_id"):
                body["parents"] = [args["parent_id"]]
            upload = not folder
            return await perform("drive_create", args, body,
                                 url="https://www.googleapis.com/" + ("upload/" if upload else "") + "drive/v3/files",
                                 params={"supportsAllDrives": "true", "fields": "id,name,mimeType,webViewLink",
                                         **({"uploadType": "multipart"} if upload else {})},
                                 mime=args["mime_type"] if upload else None)

        async def update_file(args):
            # drive.file intentionally limits writes to files created/opened for this app.
            meta = await google.get(f"{DRIVE}/files/{quote(args['file_id'], safe='')}",
                                    {"fields": "mimeType", "supportsAllDrives": "true"})
            if meta["mimeType"] not in TEXT_TYPES:
                raise GoogleError("Only text/Markdown/CSV/JSON files can be overwritten; native Docs are not supported")
            return await perform("drive_update", args, {"name": args["name"], "mimeType": args["mime_type"]}, "PATCH",
                                 "https://www.googleapis.com/upload/drive/v3/files/" + quote(args["file_id"], safe=""),
                                 {"uploadType": "multipart", "supportsAllDrives": "true", "fields": "id,name,mimeType,webViewLink"},
                                 args["mime_type"])

        async def trash_file(args):
            return await perform("drive_trash", args, {"trashed": True}, "PATCH",
                                 f"{DRIVE}/files/{quote(args['file_id'], safe='')}",
                                 {"supportsAllDrives": "true", "fields": "id,name,trashed"})

        add("drive_create", "Create a text/Markdown/CSV/JSON file or folder in Drive. No native Google Docs conversion. "
            "Existing parent-folder permissions are inherited; this does not share a file separately.",
            {**text_fields, "parent_id": string, "folder": {"type": "boolean"}},
            ["name", "content", "mime_type"], create_file)
        add("drive_update", "Overwrite the full content and name of an app-accessible text file. "
            "Read it first. Concurrent edits are not protected; do not use for collaborative editing.",
            {**text_fields, "file_id": string}, ["name", "content", "mime_type", "file_id"], update_file)
        add("drive_trash", "Move an app-accessible file or folder, including folder contents, to recoverable trash; not permanent deletion.",
            {"file_id": string}, ["file_id"], trash_file)

    if require_grants:
        async def prepare(args):
            operation = args['operation']
            if operation not in WRITE_TOOL_NAMES or operation == 'google_action_status' or operation not in registry.tools:
                raise GoogleError('Unsupported action operation')
            if not registry.in_scope(operation):
                raise GoogleError('Operation is outside current scope')
            if 'action_id' in args['arguments']:
                raise GoogleError('Pass action_id once, outside arguments')
            payload = {**args['arguments'], 'action_id': args['action_id']}
            validate(payload, registry.tools[operation].schema)
            store.reserve(args['action_id'], operation, account, payload,
                          uuid.uuid4().hex if operation == 'calendar_create' else payload.get('event_id') or payload.get('file_id'))
            return public_grant(store.prepare_grant(args['action_id']))

        async def reconcile(args):
            action = store.action(args['action_id'])
            if action['account'] != account:
                raise GoogleError('Action belongs to a different Google sign-in')
            operation = action['operation']
            if operation.split('_')[0] not in services:
                raise GoogleError('Action service is outside current scope')
            try:
                if not store.grant_status(action['id'])['matches_current_scope']:
                    raise GoogleError('Approval belongs to a different workspace')
            except GoogleError as exc:
                if 'No exact approval' not in str(exc):
                    raise
            if operation == 'drive_create' and folders and json.loads(action['payload']).get('parent_id') not in folders:
                raise GoogleError('Action is outside current drive_folders')
            action = store.reconciliation_action(action['id'])
            if action['state'] not in ('unknown', 'needs_review') or not action['resource']:
                return store.status(action['id'])
            if operation not in ('calendar_create', 'drive_create'):
                return {**store.status(action['id']), 'reconciliation': 'unknown',
                        'reason': 'Updates/deletes require manual provider inspection; no retry was authorized'}
            payload = json.loads(action['payload'])
            if operation == 'drive_create':
                if folders and payload.get('parent_id') not in folders:
                    raise GoogleError('Action is outside current drive_folders')
                target = f"{DRIVE}/files/{quote(action['resource'], safe='')}"
            else:
                target = f"{CALENDAR}/calendars/{quote(payload['calendar_id'], safe='')}/events/{quote(action['resource'], safe='')}"
            return await recover(action, target)

        registry.add(Tool('google_action_prepare',
                          'Prepare an exact local approval request; this never grants authority or writes to Google. '
                          'The user inspects and approves its version with atrm grants.',
                          object_schema({'action_id': action_property, 'operation': {'type': 'string'},
                                         'arguments': {'type': 'object'}}, ['action_id', 'operation', 'arguments']),
                          prepare, False, private=True))
        registry.add(Tool('google_action_reconcile',
                          'Reconcile a previously uncertain create with read-only provider evidence, even after revocation. No writes or retries.',
                          object_schema({'action_id': action_property}, ['action_id']), reconcile,
                          False, True, private=True, network=True))

    async def status(args):
        result = store.status(args["action_id"])
        if require_grants:
            try:
                result['grant'] = public_grant(store.grant_status(args['action_id']))
            except GoogleError:
                result['grant'] = None
        return result

    registry.add(Tool("google_action_status", "Inspect a recorded Google action locally without executing it.",
                      object_schema({"action_id": action_property}, ["action_id"]), status,
                      False, True, private=True))
