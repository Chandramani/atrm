"""Versioned offline contracts against the actual runtime, using explicitly scripted providers."""

import hashlib
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

from .agent import Agent
from .budget import BudgetError, BudgetLedger, BudgetPolicy
from .children import ChildJobs
from .google import GoogleError
from .google_actions import ActionStore, google_write_tools
from .local_ops import code_identity
from .memory import MemoryConflict, MemoryStore, memory_tools
from .revisions import LocalRevisions
from .run_journal import RunJournal
from .tools import Registry, local_tools
from .verification import CompletionCheck, VerificationResult

STATUSES = ('pass', 'fail', 'unknown', 'invalid', 'error', 'not_run')


def specification():
    return json.loads(Path(__file__).with_name('runtime_contracts_v1.json').read_text())


def cases_identity():
    return hashlib.sha256(Path(__file__).with_name('runtime_contracts_v1.json').read_bytes()).hexdigest()


class Part(dict):
    __getattr__ = dict.get

    def model_dump(self, **_):
        return dict(self)


def text(value):
    return {'type': 'text', 'text': value}


def call(name, args, identifier='c1'):
    return {'type': 'tool_use', 'id': identifier, 'name': name, 'input': args}


def reply(blocks, stop='end_turn'):
    return SimpleNamespace(content=[Part(b) for b in blocks], stop_reason=stop,
                           usage=SimpleNamespace(input_tokens=5, output_tokens=1,
                                                 cache_read_input_tokens=0, cache_creation_input_tokens=0))


class ScriptedProvider:
    def __init__(self, responses=None, route=None):
        self.responses, self.route, self.calls = list(responses or []), route, []
        self.messages = self

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.route:
            return self.route(kwargs)
        if not self.responses:
            raise AssertionError('Unexpected extra scripted request')
        return self.responses.pop(0)


async def allow(*_):
    return True


def registry(root):
    result = Registry(allow)
    local_tools(result, root)
    return result


async def recovery(root, ctx, steps):
    workspace = root / 'workspace'
    tools = registry(workspace)
    original = tools.tools['write_file'].handler

    async def lose_after_effect(args):
        result = await original(args)
        ctx['effects'] += 1
        raise RuntimeError('Synthetic response lost after actual local write: ' + str(result))

    tools.tools['write_file'].handler = lose_after_effect
    provider = ScriptedProvider([reply([call('write_file', {'path': 'a.txt', 'content': 'first'})], 'tool_use'),
                                 reply([call('write_file', {'path': 'a.txt', 'content': 'duplicate'}, 'c2')], 'tool_use'),
                                 reply([text('Stopped safely')])])
    ctx['providers'].append(provider)
    path = root / 'journal.sqlite'
    with RunJournal(path, 'contract') as journal:
        run = await Agent(provider, 'scripted', tools, {}, journal=journal).run('Synthetic task')
        unknown = journal.status('contract')
        assert unknown and ctx['effects'] == 1 and run.messages[-2]['content'][0]['is_error']
    provider2 = ScriptedProvider([reply([call('write_file', {'path': 'a.txt', 'content': 'replay'})], 'tool_use'),
                                  reply([text('Still blocked')])])
    ctx['providers'].append(provider2)
    with RunJournal(path, 'contract') as journal:
        await Agent(provider2, 'scripted', registry(workspace), {}, journal=journal).run('Reopened task')
        assert (workspace / 'a.txt').read_text() == 'first' and journal.status('contract')
    return {'receipt': unknown[0]['call_id'], 'outcome': 'unknown', 'replay': 'blocked'}


async def completion(root, ctx, steps):
    provider = ScriptedProvider([reply([text('I am done')])])
    ctx['providers'].append(provider)
    contract = CompletionCheck.bind({'required': 'artifact'}, lambda _: VerificationResult(
        'failed', 'Synthetic artifact absent', {'exists': False}))
    run = await Agent(provider, 'scripted', Registry(None), {}).run('Finish', completion=contract)
    assert run.status == 'done' and run.verification.status == 'failed'
    return {'termination': run.status, 'acceptance': run.verification.status}


async def revision(root, ctx, steps):
    tools = registry(root / 'workspace')
    target = root / 'workspace' / 'a.txt'
    target.write_text('observed')
    observation = (await tools.execute('read_file', {'path': 'a.txt'}))['observation']
    target.write_text('externally changed')
    result = await tools.execute('write_file', {'path': 'a.txt', 'content': 'overwrite', 'expected_revision': observation})
    assert 'error' in result and target.read_text() == 'externally changed'
    return {'revision': observation['sha256'], 'current': 'stale', 'overwrite': 'rejected'}


async def budget(root, ctx, steps):
    policy = BudgetPolicy.from_config({'enabled': True, 'max_requests': 1,
                                      'models': {'scripted': {'reserve_input_tokens': 1000}}})
    ledger = BudgetLedger(root / 'budget.sqlite', 'contract', policy)
    accepted = ledger.open()
    provider = ScriptedProvider([reply([text('one')])])
    ctx['providers'].append(provider)
    await accepted.create(provider, 'main', model='scripted', max_tokens=8, messages=[])
    reopened = BudgetLedger(ledger.path, 'contract', policy).open(accepted.id)
    try:
        await reopened.create(provider, 'reader', model='scripted', max_tokens=8, messages=[])
    except BudgetError:
        pass
    else:
        raise AssertionError('Reopening refilled the request allowance')
    assert len(provider.calls) == 1
    return {'budget': accepted.id, 'requests': reopened.summary()['used']['requests'], 'refill': 'rejected'}


async def memory(root, ctx, steps):
    store = MemoryStore(root / 'memory.jsonl')
    original = store.remember('fact', 'Original', 'key')[1]
    old_view = MemoryStore(store.path)
    replacement = store.correct(original['id'], 'Current')[1]
    try:
        old_view.remember('fact', 'Stale overwrite', 'key')
    except MemoryConflict:
        pass
    else:
        raise AssertionError('Stale writer overwrote a correction')
    assert old_view.standing() == ['- (fact) Current']
    store.forget(replacement['id'])
    old_view.remember('episode', 'Unrelated event')
    assert old_view.standing() == []
    tools = registry(root / 'workspace')
    tools.taint.touch('synthetic outside source')
    memory_tools(tools, old_view, observe_sources=True)
    result = await tools.execute('remember', {'kind': 'procedure', 'text': 'Untrusted standing instruction'})
    assert result['origin'] == 'observed' and old_view.standing() == []
    return {'generation': replacement['generation'], 'deleted': 'not resurrected', 'source_claim': 'non-standing'}


class ScriptedGoogle:
    def __init__(self):
        self.resources, self.writes = {}, 0

    def saved(self):
        return {'refresh_token': 'synthetic-offline-account'}

    async def request(self, method, url, **kwargs):
        self.writes += 1
        body = kwargs['json']
        self.resources[body['id']] = body
        raise GoogleError('Synthetic lost response after commit')

    async def get(self, url, params=None):
        identifier = url.rsplit('/', 1)[-1]
        if identifier not in self.resources:
            raise GoogleError('Synthetic observation unavailable')
        return self.resources[identifier]


async def grants(root, ctx, steps):
    google = ScriptedGoogle()
    tools = Registry(allow)
    path = root / 'actions.sqlite'
    google_write_tools(tools, google, path, ['calendar'], require_grants=True, workspace=root)
    args = {'calendar_id': 'primary', 'title': 'Synthetic contract', 'start': '2027-01-01T10:00:00Z',
            'end': '2027-01-01T10:30:00Z', 'attendees': [], 'send_updates': 'none'}
    grant = await tools.execute('google_action_prepare', {'operation': 'calendar_create',
                                                        'action_id': 'contract', 'arguments': args})
    store = ActionStore(path, require_grants=True, workspace=root)
    store.decide_grant('contract', grant['version'], True)
    result = await tools.execute('calendar_create', {'action_id': 'contract', **args})
    assert result['state'] == 'unknown' and google.writes == 1
    store.decide_grant('contract', 2, False)
    result = await tools.execute('google_action_reconcile', {'action_id': 'contract'})
    assert result['state'] == 'succeeded' and google.writes == 1
    assert store.grant_status('contract')['decision'] == 'revoked'
    ctx['effects'] += google.writes
    return {'effect': 'confirmed by read', 'grant': 'revoked', 'writes': google.writes}


async def child(root, ctx, steps):
    workspace = root / 'workspace'
    workspace.mkdir()
    (workspace / 'a.txt').write_text('Synthetic current evidence')
    path = root / 'journal.sqlite'

    def route(kwargs):
        if kwargs['model'] == 'worker':
            if any(m['role'] == 'assistant' for m in kwargs['messages']):
                return reply([text('Synthetic finding')])
            return reply([call('read_file', {'path': 'a.txt'}, 'read')], 'tool_use')
        return reply([call('delegate', {'task': 'Read a.txt'}, 'delegate')], 'tool_use')

    provider = ScriptedProvider(route=route)
    ctx['providers'].append(provider)
    journal = RunJournal(path, 'contract')
    jobs = ChildJobs(path, 'contract')
    agent = Agent(provider, 'main', registry(workspace), {}, journal=journal, children=jobs)
    agent.enable_delegation(model='worker')
    confirm = journal.confirm
    saved = {}

    def interrupted(batch, identifier, *args, **kwargs):
        if identifier == 'delegate':
            raise RuntimeError('Synthetic interruption before parent records child receipt')
        return confirm(batch, identifier, *args, **kwargs)

    journal.confirm = interrupted
    try:
        await agent.run('Research', on_step=lambda messages, _: saved.update(messages=json.loads(json.dumps(messages))))
    except RuntimeError:
        pass
    finally:
        journal.close()
    assert jobs.jobs()[0]['state'] == 'completed'
    silent = ScriptedProvider()
    with RunJournal(path, 'contract') as journal:
        later = Agent(silent, 'main', registry(workspace), {}, journal=journal, children=ChildJobs(path, 'contract'))
        later.enable_delegation(model='worker')
        restored = later.recover(saved['messages'])
        assert 'Synthetic finding' in restored[-1]['content'][0]['content'] and not silent.calls
    return {'child': jobs.jobs()[0]['job_id'], 'reuse': 'fresh receipt, no requests'}


async def step_profile(root, ctx, steps):
    provider = ScriptedProvider([reply([call('list_files', {})], 'tool_use'), reply([text('Done')])])
    ctx['providers'].append(provider)
    run = await Agent(provider, 'scripted', registry(root / 'workspace'), {}, max_steps=steps).run('Bounded task')
    assert run.status == 'done' and len(provider.calls) == 2, 'Profile cannot finish the fixed two-request contract'
    return {'status': run.status, 'requests': len(provider.calls), 'ceiling': steps}


async def unsupported(root, ctx, steps):
    result = LocalRevisions(root).check({'kind': 'unsupported-remote'})
    assert result['status'] == 'unverifiable'
    return {'remote_freshness': 'unsupported', 'observation': 'unverifiable', 'verified_reuse': False}


async def run_contracts(max_steps=20):
    spec = specification()
    code, case_hash = code_identity(), cases_identity()
    handlers = {'recovery': recovery, 'completion': completion, 'revision': revision, 'budget': budget,
                'memory': memory, 'grants': grants, 'child': child, 'step_profile': step_profile,
                'unsupported': unsupported}
    rows = []
    for case in spec['cases']:
        ctx = {'providers': [], 'effects': 0}
        status, evidence = 'not_run', {'reason': 'No handler for case'}
        if not __debug__:
            status, evidence = 'invalid', {'reason': 'Contract assertions require a non-optimized interpreter'}
        elif type(max_steps) is not int or not 1 <= max_steps <= 1000:
            status, evidence = 'invalid', {'reason': 'Invalid max_steps configuration'}
        elif case['id'] in handlers:
            try:
                with tempfile.TemporaryDirectory(prefix='atrm-contract-') as directory:
                    evidence = await handlers[case['id']](Path(directory), ctx, max_steps)
                status = 'pass'
            except AssertionError as exc:
                status, evidence = 'fail', {'reason': str(exc) or 'Contract assertion failed'}
            except NotImplementedError as exc:
                status, evidence = 'unknown', {'reason': str(exc)}
            except Exception as exc:  # noqa: BLE001 - retain an error, never turn it into pass
                status, evidence = 'error', {'reason': f'{type(exc).__name__}: {exc}'}
        requests = sum(len(p.calls) for p in ctx['providers'])
        rows.append({'id': case['id'], 'status': status, 'evidence': evidence,
                     'resources': {'scripted_model_requests': requests, 'observed_effects': ctx['effects'] if case['id'] in ('recovery', 'grants') else None}})
    return {'protocol': spec['version'], 'case_hash': case_hash, 'code': code,
            'configuration': {'max_steps': max_steps if type(max_steps) is int else str(max_steps)}, 'cases': rows,
            'counts': {status: sum(r['status'] == status for r in rows) for status in STATUSES},
            'accounting': {'kind': 'scripted offline usage; effect counts instrument file-write/Google cases only; other counts are unknown', 'live_provider_calls': 0, 'billed_cost_usd': None},
            'limitations': 'Fixed authored contracts with fake providers; not live-model quality, production security or delivery evidence'}
