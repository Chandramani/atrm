"""Host-invoked workspace features. No shell commands or model-controlled approvals."""

from types import SimpleNamespace

from . import cli
from .budget import read_budgets
from .children import read_children
from .google import GoogleError
from .google_actions import ActionStore, google_write_tools, public_grant
from .jobs.collection import collection_status
from .jobs.contracts import STAGES
from .jobs.source_runtime import collect, collect_plan
from .jobs.store import Store
from .jobs.workflow import Workflow
from .local_ops import LocalOperations
from .memory import KINDS, MemoryStore
from .paths import state_dir
from .runtime_contracts import run_contracts
from .tools import Registry


def field(body, name):
    value = body.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{name.replace("_", " ")} is required')
    return value.strip()


async def dispatch(area, body, config, base):
    state = state_dir(base)
    action = body.get('action', 'status')
    ops = LocalOperations(state / 'operations.json', config.get('max_steps', 20))
    workspace = base / config.get('workspace', 'workspace')
    if area == 'memory':
        store = MemoryStore(state / 'memory.jsonl')
        if action == 'remember':
            store.remember(field(body, 'kind'), field(body, 'text'), body.get('key'), 'web interface',
                           origin='user', expires_at=body.get('expires_at'))
        elif action == 'correct':
            store.correct(field(body, 'id'), field(body, 'text'), expires_at=body.get('expires_at'), expected=body.get('expected_memory'))
        elif action == 'forget':
            store.forget(field(body, 'id'), expected=body.get('expected_memory'))
        elif action == 'history':
            return {'items': store.history(field(body, 'key'))}
        elif action != 'status':
            raise ValueError('Unsupported memory action')
        return {'items': store.active(), 'kinds': list(KINDS)}
    if area == 'jobs':
        workflow = Workflow(state / 'jobs.sqlite', workspace)
        if action == 'status':
            with Store(workflow.database) as store:
                has_profile = store.db.execute('SELECT 1 FROM current_profile').fetchone() is not None
            return {'profile': workflow.profile() if has_profile else None,
                    'pipeline': workflow.pipeline(), 'stages': list(STAGES),
                    'source_settings': {'gmail_configured': bool(config.get('google')),
                                        'gmail_query': config.get('google', {}).get('gmail_query', ''),
                                        'google_services': config.get('google', {}).get('services', ['gmail', 'calendar', 'drive']) if config.get('google') else [],
                                        'google_write_services': config.get('google', {}).get('write_services', [])}}
        if action == 'save-profile':
            if body.get('accepted') is not True:
                raise ValueError('Explicit acceptance of career profile required')
            with Store(workflow.database) as store:
                return store.set_profile(body.get('profile'))
        if action == 'collect-plan':
            args = SimpleNamespace(run=field(body, 'run'), live=body.get('live') is True,
                                   resume=body.get('resume') is True)
            return await collect_plan(body.get('plan'), args, config, base, workflow)
        if action == 'gmail-labels':
            google = cli.google_client(config, base)
            if google is None:
                raise ValueError('Connect Google with Gmail read access in Connections first')
            try:
                if 'gmail' not in google.services():
                    raise ValueError('Saved Gmail read access is required; sign in through Connections')
                result = await google.get('https://gmail.googleapis.com/gmail/v1/users/me/labels')
                return {'labels': [{'id': row['id'], 'name': row['name']} for row in result.get('labels', [])]}
            except Exception:  # noqa: BLE001 - never return credential/provider exception text
                raise ValueError('Gmail label lookup failed. Check your connection and try again.') from None
            finally:
                await google.http.aclose()
        if action == 'profile':
            return workflow.set_profile(field(body, 'file'))
        if action == 'import':
            return workflow.import_snapshot(field(body, 'file'))
        if action == 'shortlist':
            return workflow.shortlist(body.get('limit'))
        if action == 'export':
            return workflow.verified_export(field(body, 'file'), body.get('limit'))
        if action == 'verification':
            return workflow.recheck_verification(field(body, 'id'))
        if action == 'mark':
            return workflow.mark(field(body, 'id'), field(body, 'stage'), field(body, 'reason'))
        if action == 'collection-status':
            return collection_status(workflow.database, field(body, 'run'))
        if action == 'collect':
            args = SimpleNamespace(plan=field(body, 'file'), run=field(body, 'run'),
                                   live=body.get('live') is True, resume=body.get('resume') is True)
            return await collect(args, config, base, workflow)
        raise ValueError('Unsupported jobs action')
    if area == 'operations':
        if action == 'status':
            from .runtime_tools import RuntimeControls
            return RuntimeControls(config, base).inspect()
        if action in ('pause', 'resume'):
            return getattr(ops, action)()
        if action == 'eval':
            return await run_contracts(body.get('max_steps', config.get('max_steps', 20)))
        if action == 'prepare':
            return ops.prepare(body.get('max_steps'))
        if action == 'evaluate':
            return await ops.evaluate(field(body, 'id'))
        if action == 'review':
            if body.get('decision') not in ('approve', 'reject'):
                raise ValueError('Choose approve or reject')
            return ops.review(field(body, 'id'), field(body, 'evaluation'), body['decision'] == 'approve')
        if action == 'activate':
            return ops.activate(field(body, 'id'), field(body, 'review'))
        if action == 'rollback':
            return ops.rollback(body.get('baseline') is True)
        raise ValueError('Unsupported operations action')
    if area == 'recovery':
        path = state / 'run-journal.sqlite'
        if action == 'resolve':
            journal = cli.open_journal(base, field(body, 'session'), lock=False)
            return {'released_run': journal.resolve(field(body, 'id'), field(body, 'binding'), body.get('run')),
                    'outcome': 'unknown; released for another approved attempt'}
        if action == 'retry-child':
            session, job = field(body, 'session'), field(body, 'id')
            if not cli.re.fullmatch(r'[a-zA-Z0-9_-]+', session):
                raise ValueError('Invalid session name')
            cli.need_key(base, config)
            async with cli.open_session(config, base, session, cli.make_approver(False), attended=False) as live:
                attempt, answer = await live.agent.retry_child(job)
            return {'attempt': attempt, 'answer': answer}
        if action != 'status':
            raise ValueError('Unsupported recovery action')
        from .recovery_tools import with_payloads

        return {'calls': with_payloads(base, cli.open_journal(base, '', lock=False).status()) if path.exists() else [],
                'budgets': read_budgets(path, None), 'children': read_children(path, None)}
    if area == 'grants':
        path = state / 'google-actions.sqlite'
        if action == 'status' and not path.exists():
            return {'actions': []}
        store = ActionStore(path, workspace=workspace)
        if action == 'status':
            with store.tx() as db:
                ids = [r[0] for r in db.execute('SELECT id FROM actions ORDER BY created DESC LIMIT 100')]
            rows = []
            for identifier in ids:
                record = store.action(identifier)
                item = {**{key: record[key] for key in ('id', 'operation', 'created')}, 'payload': cli.json.loads(record['payload']),
                        **store.status(identifier)}
                try:
                    item['grant'] = store.grant_status(identifier)
                    for admission in item['grant']['admissions']:
                        admission.pop('token', None)
                except GoogleError:
                    item['grant'] = None
                rows.append(item)
            return {'actions': rows}
        identifier = field(body, 'id')
        if action in ('approve', 'revoke'):
            if type(body.get('version')) is not int:
                raise ValueError('Exact grant version required')
            return public_grant(store.decide_grant(identifier, body['version'], action == 'approve'))
        if action == 'reconcile':
            google = cli.google_client(config, base)
            if google is None:
                raise ValueError('Google must already be configured')
            try:
                registry = Registry(None)
                google_write_tools(registry, google, path,
                                   [s for s in google.services() if s in config['google'].get('services', ['calendar', 'drive'])],
                                   config['google'].get('drive_folders', []), require_grants=True,
                                   workspace=workspace, operations=ops)
                return await registry.execute('google_action_reconcile', {'action_id': identifier})
            finally:
                await google.http.aclose()
        raise ValueError('Unsupported grant action')
    raise ValueError('Unknown workspace feature')
