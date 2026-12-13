"""Agent-led exact actions over the existing Google ledger and provider handlers."""
import hashlib
import json
import time
import uuid

from jsonschema import validate

from .google import GoogleError
from .google_actions import (
    WRITE_TOOL_NAMES,
    ActionStore,
    google_write_tools,
    stable_json,
    validate_event,
)
from .paths import state_dir
from .tools import Registry, Tool, object_schema

OPERATIONS = tuple(name for name in WRITE_TOOL_NAMES if name != 'google_action_status')


class AgentActions:
    def __init__(self, registry, google, config, base, operations=None):
        self.registry, self.google, self.config, self.base, self.operations = registry, google, config, base, operations
        self.path = state_dir(base) / 'google-actions.sqlite'
        self.workspace = base / config.get('workspace', 'workspace')

    def store(self):
        return ActionStore(self.path, workspace=self.workspace, require_grants=True, operations=self.operations)

    def backend(self, write=False):
        if self.google is None:
            raise GoogleError('Google is not connected in this session; review Connections. No automatic sign-in.')
        section = self.config.get('google', {})
        services = [service for service in self.google.services()
                    if service in section.get('services', ['gmail', 'calendar', 'drive']) and service in ('calendar', 'drive')]
        if write:
            services = [service for service in services if service in self.google.writable() and service in section.get('write_services', [])]
        inner = Registry(None)
        google_write_tools(inner, self.google, self.path, services, section.get('drive_folders', []),
                           require_grants=True, workspace=self.workspace, operations=self.operations)
        return inner

    def view(self, identifier):
        store = self.store()
        record = store.action(identifier)
        try:
            grant = store.grant_status(identifier)
        except GoogleError:
            grant = {'version': None, 'decision': 'not_prepared'}
        payload = json.loads(record['payload'])
        status = store.status(identifier)
        outcome_note = status.pop('error', None)
        return {'action_id': identifier, 'review': {'operation': record['operation'], 'payload': payload,
                                                   'grant_version': grant['version'], 'grant_decision': grant['decision']},
                **status, 'outcome_note': outcome_note, 'grant_decision': grant['decision'],
                'limitations': 'Identity-marker reconciliation is not verification of every current content field. Drive overwrites have no concurrent-edit precondition.'}

    def listed(self):
        available = []
        for name in OPERATIONS:
            if name in self.registry.tools:
                tool = self.registry.tools[name]
                schema = tool.schema
                available.append({'operation': name, 'description': tool.description,
                                  'arguments_schema': {**schema, 'properties': {key: value for key, value in schema['properties'].items() if key != 'action_id'},
                                                       'required': [key for key in schema.get('required', []) if key != 'action_id']}})
        if not self.path.exists():
            return {'actions': [], 'available_operations': available}
        store = self.store()
        with store.tx() as db:
            ids = [row[0] for row in db.execute('SELECT id FROM actions ORDER BY created DESC LIMIT 50')]
        rows = []
        for identifier in ids:
            try:
                rows.append(self.view(identifier))
            except GoogleError:  # Legacy actions without exact grants remain inspectable.
                record = store.action(identifier)
                rows.append({'action_id': identifier, 'operation': record['operation'],
                             'payload': json.loads(record['payload']), **store.status(identifier),
                             'grant_decision': 'not_prepared', 'note': 'Legacy action; inspect before preparing any replacement.'})
        return {'actions': rows, 'available_operations': available}

    async def plan(self, operation, arguments):
        backend = self.backend(write=True)
        if operation not in OPERATIONS or operation not in backend.tools:
            raise GoogleError('This write operation is unavailable. Review configured services/write consent in Connections.')
        if 'action_id' in arguments:
            raise GoogleError('Action identity is generated internally; do not provide action_id')
        identifier = uuid.uuid4().hex
        validate({**arguments, 'action_id': identifier}, backend.tools[operation].schema)
        if operation in ('calendar_create', 'calendar_update'):
            validate_event(arguments)
        if operation == 'drive_create' and arguments.get('folder') and arguments.get('content'):
            raise GoogleError('Folder content must be empty')
        account = hashlib.sha256((self.google.saved().get('refresh_token') or '').encode()).hexdigest()
        body = stable_json(arguments)
        store = self.store()
        with store.tx() as db:
            prior = db.execute("SELECT id FROM actions WHERE operation=? AND account=? AND payload=? AND state!='rejected' AND created>? ORDER BY created DESC LIMIT 1",
                               (operation, account, body, time.time() - 86400)).fetchone()
        if prior:
            identifier = prior['id']
            if store.status(identifier)['state'] == 'prepared':
                store.prepare_grant(identifier)
        else:
            await backend.tools['google_action_prepare'].handler({'action_id': identifier, 'operation': operation, 'arguments': arguments})
        # Never silently grant/regrant an already existing action.
        return {**self.view(identifier), 'effects': 'Exact action recorded/reused locally; no Google request. Inspect its state before executing.'}

    async def execute(self, identifier, review):
        if not isinstance(review, dict) or set(review) != {'operation', 'payload', 'grant_version', 'grant_decision'}:
            raise GoogleError('Repeat the exact saved review; no added or missing fields')
        store = self.store()
        record = store.action(identifier)
        if (review.get('operation'), review.get('payload')) != (record['operation'], json.loads(record['payload'])):
            raise GoogleError('Approved operation/payload differs from the saved action; prepare a new review')
        backend = self.backend(write=True)
        account = hashlib.sha256((self.google.saved().get('refresh_token') or '').encode()).hexdigest()
        grant = store.grant_status(identifier)
        if record['account'] != account or not grant['matches_current_scope']:
            raise GoogleError('Action belongs to a different account/workspace; inspect it without executing')
        state = store.status(identifier)['state']
        if state != 'prepared':
            return {**self.view(identifier), 'effects': 'No write dispatched; succeeded is replayed, uncertainty needs a separate read-only check.'}
        if record['operation'] not in backend.tools:
            raise GoogleError('Write service/consent unavailable; no new grant or provider request')
        if type(review.get('grant_version')) is not int or grant['version'] != review.get('grant_version') or grant['decision'] != review.get('grant_decision'):
            raise GoogleError('Approval version changed; inspect the exact action again')
        if grant['decision'] == 'revoked':
            raise GoogleError('This action is revoked. No automatic restoration; inspect direct approval controls.')
        if grant['decision'] == 'requested':
            store.decide_grant(identifier, grant['version'], True)
        await backend.tools[record['operation']].handler({**review['payload'], 'action_id': identifier})
        return self.view(identifier)

    async def check(self, identifier):
        backend = self.backend(write=False)
        observed = await backend.tools['google_action_reconcile'].handler({'action_id': identifier})
        return {**self.view(identifier), 'reconciliation': observed.get('reconciliation'),
                'reason': observed.get('reason', 'Create lookup checks identity markers only. Missing resource identity cannot confirm an effect.'), 'effects': 'Read-only reconciliation only; no create, update, delete, retry or permission restoration.'}


def action_chat_tools(registry, google, config, base, operations=None):
    actions = AgentActions(registry, google, config, base, operations)
    async def listed(a):
        return actions.listed()
    async def plan(a):
        return await actions.plan(a['operation'], a['arguments'])
    async def execute(a):
        return await actions.execute(a['action_id'], a['review'])
    async def check(a):
        return await actions.check(a['action_id'])
    for name, description, schema, handler, approval, network in (
        ('google_actions', 'Inspect local saved Calendar/Drive actions, exact payloads and outcomes. Resolve references internally; never ask users for action IDs. No provider calls.',
         object_schema({}, []), listed, False, False),
        ('google_action_plan', 'Prepare the user-requested exact Calendar/Drive effect locally with a host-generated identity. Resolve destinations using read tools first; clarify ambiguity. arguments omit action_id and match the underlying write tool fields. Reuse existing exact actions; never use new IDs to bypass uncertainty.',
         object_schema({'operation': {'type': 'string', 'enum': list(OPERATIONS)}, 'arguments': {'type': 'object'}}, ['operation', 'arguments']), plan, False, False),
        ('google_action_execute', 'Execute the EXACT saved review after approval of its destination/content, attendees/notifications or destructive effects. Repeat action_id and review from plan/list. Does not retry uncertain actions or restore revoked authority. Changed grant versions need reinspection.',
         object_schema({'action_id': {'type': 'string'}, 'review': {'type': 'object'}}, ['action_id', 'review']), execute, True, True),
        ('google_action_check', 'Only when the user requests it, inspect provider evidence for a saved uncertain create. Read-only, even after revocation. Updates/deletes remain manual; missing/conflicting evidence is not permission to retry.',
         object_schema({'action_id': {'type': 'string'}}, ['action_id']), check, False, True),
    ):
        registry.add(Tool(name, description, schema, handler, requires_approval=approval,
                          network=network, private=True, untrusted=True))
