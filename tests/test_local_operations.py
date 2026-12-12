import json
from unittest.mock import AsyncMock

import pytest
from conftest import call, fake_client, response, text

from atrm.agent import Agent
from atrm.google_actions import ActionStore
from atrm.local_ops import LocalOperations, OperationsError
from atrm.tools import Registry, local_tools


async def test_pause_prevents_new_tasks_writes_and_google_admission_but_allows_reads(tmp_path):
    ops = LocalOperations(tmp_path / 'state' / 'operations.json')
    tools = Registry(AsyncMock(return_value=True))
    local_tools(tools, tmp_path / 'ws')
    tools.operations = ops
    client = fake_client(response([text('done')]))
    agent = Agent(client, 'fake', tools, {}, operations=ops)
    actions = ActionStore(tmp_path / 'state' / 'google-actions.sqlite', operations=ops)
    actions.reserve('pending', 'drive_update', 'account', {'file_id': 'f'})
    ops.pause()
    with pytest.raises(OperationsError, match='paused'):
        await agent.run('new task')
    assert client.messages.create.await_count == 0
    denied = await tools.execute('write_file', {'path': 'a.txt', 'content': 'blocked'})
    assert 'paused' in denied['error'] and not (tmp_path / 'ws' / 'a.txt').exists()
    assert await tools.execute('list_files', {}) == []
    with pytest.raises(OperationsError, match='paused'):
        actions.claim('pending')
    assert actions.status('pending')['state'] == 'prepared'
    ops.resume()
    assert actions.claim('pending')[1]
    ops.pause()
    assert actions.claim('pending')[1] is False  # already-admitted inspection is not a new write


async def test_profile_requires_exact_review_full_evaluation_and_paused_activation(tmp_path):
    ops = LocalOperations(tmp_path / 'operations.json', 20)
    candidate = ops.prepare(2)
    with pytest.raises(OperationsError):
        ops.activate(candidate['id'], None)
    evaluated = await ops.evaluate(candidate['id'])
    assert evaluated['baseline']['counts']['pass'] == 9
    assert evaluated['proposed']['counts']['pass'] == 9
    reviewed = ops.review(candidate['id'], evaluated['id'], True)
    with pytest.raises(OperationsError, match='Pause'):
        ops.activate(candidate['id'], reviewed['id'])
    ops.pause()
    active = ops.activate(candidate['id'], reviewed['id'])
    assert active['effective_max_steps'] == 2
    ops.resume()
    client = fake_client(response([call('list_files', {})], 'tool_use'), repeat=None)
    client.messages.create = AsyncMock(return_value=response([call('list_files', {})], 'tool_use'))
    tools = Registry(None)
    local_tools(tools, tmp_path / 'ws')
    run = await Agent(client, 'fake', tools, {}, max_steps=20, operations=ops).run('bounded')
    assert run.status == 'step_limit' and run.steps == 2 and client.messages.create.await_count == 2
    ops.pause()
    history = list(ops.inspect()['history'])
    assert ops.rollback()['effective_max_steps'] == 20
    assert ops.inspect()['history'][:len(history)] == history
    assert ops._artifact('reviews', reviewed['id'])['approved'] is True


async def test_unknown_missing_or_unrelated_evidence_cannot_authorize_profile(tmp_path):
    ops = LocalOperations(tmp_path / 'operations.json')
    first, other = ops.prepare(2), ops.prepare(3)
    good = await ops.evaluate(first['id'])
    with pytest.raises(OperationsError, match='another candidate'):
        ops.review(other['id'], good['id'], True)
    incomplete = {**good, 'proposed': {**good['proposed'], 'cases': good['proposed']['cases'][-1:]}}
    incomplete.pop('id')
    identifier = ops._store('evaluations', incomplete)
    with pytest.raises(OperationsError, match='Complete passing'):
        ops.review(first['id'], identifier, True)
    unknown = {**good, 'proposed': {**good['proposed'], 'cases': [dict(r, status='unknown') for r in good['proposed']['cases']]}}
    unknown.pop('id')
    identifier = ops._store('evaluations', unknown)
    with pytest.raises(OperationsError):
        ops.review(first['id'], identifier, True)
    rejected = ops.review(first['id'], identifier, False)
    ops.pause()
    with pytest.raises(OperationsError, match='approval'):
        ops.activate(first['id'], rejected['id'])
    bad = ops.prepare(1)
    report = await ops.evaluate(bad['id'])
    with pytest.raises(OperationsError):
        ops.review(bad['id'], report['id'], True)


async def test_changed_code_and_corrupt_artifacts_fail_closed(tmp_path, monkeypatch):
    from atrm import local_ops

    ops = LocalOperations(tmp_path / 'operations.json')
    candidate = ops.prepare(2)
    report = await ops.evaluate(candidate['id'])
    review = ops.review(candidate['id'], report['id'], True)
    ops.pause()
    monkeypatch.setattr(local_ops, 'code_identity', lambda: 'new-code')
    with pytest.raises(OperationsError, match='changed'):
        ops.activate(candidate['id'], review['id'])
    monkeypatch.undo()
    path = ops.root / 'evaluations' / (report['id'] + '.json')
    path.write_text('{}')
    with pytest.raises(OperationsError, match='hash mismatch'):
        ops.activate(candidate['id'], review['id'])


def test_unsupported_control_version_is_not_migrated_and_diagnosis_reads_receipts(tmp_path):
    ops = LocalOperations(tmp_path / 'operations.json')
    assert ops.inspect()['compatibility'] == 'supported' and not ops.path.exists()
    actions = ActionStore(tmp_path / 'google-actions.sqlite')
    actions.reserve('uncertain', 'drive_create', 'account', {})
    row, claimed = actions.claim('uncertain')
    assert claimed
    actions.finish(row, 'unknown')
    before = actions.path.read_bytes()
    findings = ops.diagnose()['findings']
    assert any(f['id'] == 'uncertain' and f['state'] == 'unknown' for f in findings)
    assert actions.path.read_bytes() == before
    ops.path.write_text(json.dumps({'version': 999}))
    assert ops.inspect()['compatibility'] == 'unsupported'
    with pytest.raises(OperationsError):
        ops.resume()
    assert json.loads(ops.path.read_text()) == {'version': 999}


async def test_profile_is_bound_to_host_ceiling_workspace_and_current_baseline(tmp_path):
    ops = LocalOperations(tmp_path / 'a' / 'operations.json', 4)
    candidate = ops.prepare(3)
    changed_host = LocalOperations(ops.path, 2)
    with pytest.raises(OperationsError, match='changed'):
        await changed_host.evaluate(candidate['id'])
    other = LocalOperations(tmp_path / 'b' / 'operations.json', 4)
    # Even an explicit copied immutable candidate is not an approval for another workspace.
    copied = other._store('candidates', ops._artifact('candidates', candidate['id']))
    with pytest.raises(OperationsError, match='changed'):
        await other.evaluate(copied)
    first = await ops.evaluate(candidate['id'])
    approved = ops.review(candidate['id'], first['id'], True)
    pending = ops.prepare(2)
    pending_eval = await ops.evaluate(pending['id'])
    pending_review = ops.review(pending['id'], pending_eval['id'], True)
    ops.pause()
    ops.activate(candidate['id'], approved['id'])
    with pytest.raises(OperationsError, match='Baseline profile changed'):
        ops.activate(pending['id'], pending_review['id'])
    assert ops.effective_steps(1) == 1  # a profile cannot widen the host caller's ceiling


async def test_read_only_reconciliation_is_available_while_paused(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from test_action_grants import prepare, strict
    from test_google_actions import event, writes

    from atrm import cli

    registry, google, fake, store = strict(tmp_path)
    try:
        await prepare(registry)
        store.decide_grant('review-event', 1, True)
        fake.lose_response = True
        assert (await registry.execute('calendar_create', event()))['state'] == 'unknown'
        ops = LocalOperations(tmp_path / '.atrm' / 'operations.json')
        ops.pause()
        monkeypatch.setattr(cli, 'google_client', lambda *_: google)
        args = SimpleNamespace(action='reconcile', identifier='review-event', output=None)
        result = await cli.operations_command(args, {'workspace': 'workspace', 'google': {'services': ['calendar']}}, tmp_path)
        assert result == 0 and len(writes(fake)) == 1
        assert ops.inspect()['paused'] and store.status('review-event')['state'] == 'succeeded'
    finally:
        await google.http.aclose()
