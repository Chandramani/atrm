"""The web controls exercise the same domain paths, without credentials or model calls."""
import json

import httpx2

from atrm.google_actions import ActionStore
from atrm.jobs.cli import demo
from atrm.local_ops import LocalOperations
from atrm.paths import state_dir
from atrm.server import create_app


async def test_workspace_api_auth_validation_and_memory(tmp_path):
    app = create_app({'model': 'unused'}, tmp_path, token='host-token')
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url='http://localhost') as client:
        assert (await client.post('/api/workspace/memory', json={})).status_code == 403
        client.headers['x-atrm-token'] = 'host-token'
        bad = await client.post('/api/workspace/memory', json=[])
        assert bad.status_code == 400
        assert (await client.post('/api/workspace/memory', json={'action': 'shell'})).status_code == 400
        response = await client.post('/api/workspace/memory', json={'action': 'remember', 'kind': 'fact', 'text': 'Synthetic fact', 'key': 'topic'})
        assert response.status_code == 200
        item = response.json()['items'][0]
        corrected = await client.post('/api/workspace/memory', json={'action': 'correct', 'id': item['id'], 'text': 'Corrected synthetic fact'})
        assert corrected.json()['items'][0]['text'] == 'Corrected synthetic fact'
        history = await client.post('/api/workspace/memory', json={'action': 'history', 'key': 'topic'})
        assert len(history.json()['items']) == 2
        forgotten = await client.post('/api/workspace/memory', json={'action': 'forget', 'id': corrected.json()['items'][0]['id']})
        assert forgotten.json()['items'] == []


async def test_jobs_api_shortlist_verification_and_path_confinement(tmp_path):
    demo(tmp_path)
    app = create_app({'model': 'unused'}, tmp_path, token='host-token')
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url='http://localhost', headers={'x-atrm-token': 'host-token'}) as client:
        async def act(**body):
            return await client.post('/api/workspace/jobs', json=body)
        report = await act(action='shortlist', limit=2)
        assert len(report.json()['jobs']) == 2
        assert (await act(action='shortlist', limit=0)).status_code == 400
        assert (await act(action='import', file='../outside.json')).status_code == 400
        saved = await act(action='export', file='web-shortlist.json', limit=2)
        assert saved.status_code == 200 and saved.json()['completion']['verification']['status'] == 'verified'
        assert json.loads((tmp_path / 'workspace/web-shortlist.json').read_text())['selection']['returned_jobs'] == 2
        assert (await act(action='status')).json()['pipeline']['jobs']


async def test_operations_and_recovery_need_no_model_and_gate_activation(tmp_path):
    app = create_app({'model': 'unused'}, tmp_path, token='host-token')
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url='http://localhost', headers={'x-atrm-token': 'host-token'}) as client:
        async def act(**body):
            return await client.post('/api/workspace/operations', json=body)
        assert (await act(action='pause')).json()['paused'] is True
        assert LocalOperations(state_dir(tmp_path) / 'operations.json').inspect()['paused']
        candidate = (await act(action='prepare', max_steps=2)).json()['id']
        assert (await act(action='activate', id=candidate, review='bad')).status_code == 400
        evaluation = (await act(action='evaluate', id=candidate)).json()
        assert evaluation['proposed']['counts']['pass'] == 9
        review = (await act(action='review', id=candidate, evaluation=evaluation['id'], decision='approve')).json()
        assert (await act(action='activate', id=candidate, review=review['id'])).json()['effective_max_steps'] == 2
        assert (await act(action='rollback', baseline=True)).json()['effective_max_steps'] == 20
        assert (await act(action='resume')).json()['paused'] is False
        assert (await client.post('/api/workspace/recovery', json={})).json() == {'calls': [], 'budgets': [], 'children': []}


async def test_grants_show_exact_payload_and_reject_stale_decisions(tmp_path):
    store = ActionStore(state_dir(tmp_path) / 'google-actions.sqlite', workspace=tmp_path / 'workspace')
    store.reserve('synthetic', 'drive_create', 'synthetic-account', {'title': 'Synthetic document'})
    store.prepare_grant('synthetic')
    app = create_app({'model': 'unused'}, tmp_path, token='host-token')
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url='http://localhost', headers={'x-atrm-token': 'host-token'}) as client:
        async def act(**body):
            return await client.post('/api/workspace/grants', json=body)
        response = await act()
        assert response.status_code == 200
        item = response.json()['actions'][0]
        assert item['grant']['payload']['title'] == 'Synthetic document'
        assert 'token' not in item
        assert (await act(action='approve', id='synthetic', version=2)).status_code == 400
        assert (await act(action='approve', id='synthetic', version=1)).json()['decision'] == 'approved'
        assert (await act(action='revoke', id='synthetic', version=2)).json()['decision'] == 'revoked'


async def test_runtime_settings_are_allowlisted_validated_and_preserve_comments(tmp_path):
    config_path = tmp_path / 'atrm.toml'
    config_path.write_text('# retained comment\nmodel = "unused"\nmax_steps = 20\n')
    app = create_app({'model': 'unused'}, tmp_path, token='host-token', config_path=config_path)
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url='http://localhost', headers={'x-atrm-token': 'host-token'}) as client:
        before = config_path.read_bytes()
        assert (await client.post('/api/runtime-settings', json={'auto_approve_tools': ['write_file']})).status_code == 400
        assert (await client.post('/api/runtime-settings', json={'max_steps': 0})).status_code == 400
        assert (await client.post('/api/runtime-settings', json={'budget': {'enabled': True}})).status_code == 400
        assert config_path.read_bytes() == before
        result = await client.post('/api/runtime-settings', json={'max_steps': 5, 'require_local_revisions': True, 'budget': {'enabled': True, 'max_requests': 4}})
        assert result.status_code == 200 and result.json()['max_steps'] == 5
        assert '# retained comment' in config_path.read_text()
        assert (await client.get('/api/runtime-settings')).json()['require_local_revisions'] is True


async def test_guided_jobs_empty_profile_acceptance_and_decision_persistence(tmp_path):
    """Fresh UI works before onboarding; invalid edits cannot overwrite accepted data."""
    from unittest.mock import patch

    from atrm.web_features import dispatch
    config = {'model': 'unused'}
    status = await dispatch('jobs', {'action': 'status'}, config, tmp_path)
    assert status['profile'] is None and status['pipeline']['jobs'] == []
    career = {'target_titles': ['Python Engineer'], 'required': {'countries': ['India']},
              'evidence': [{'id': 'python', 'text': 'Built Python tools', 'terms': ['Python']}]}
    import pytest
    with pytest.raises(ValueError, match='acceptance'):
        await dispatch('jobs', {'action': 'save-profile', 'profile': career}, config, tmp_path)
    saved = await dispatch('jobs', {'action': 'save-profile', 'profile': career, 'accepted': True}, config, tmp_path)
    with pytest.raises(ValueError):
        await dispatch('jobs', {'action': 'save-profile', 'profile': {**career, 'required': {'secret': True}}, 'accepted': True}, config, tmp_path)
    assert (await dispatch('jobs', {'action': 'status'}, config, tmp_path))['profile'] == saved
    plan = {'version': 1, 'sources': [{'id': 'h', 'adapter': 'himalayas', 'query': {'keyword': 'Python'}}]}
    with patch('atrm.cli.google_client', side_effect=AssertionError('No credential reads')), patch('httpx2.AsyncClient', side_effect=AssertionError('No network clients')):
        preview = await dispatch('jobs', {'action': 'collect-plan', 'plan': plan, 'run': 'preview'}, config, tmp_path)
    assert preview['status'] == 'plan_only'
    # Import the existing authored demo and retain decisions across a fresh status read.
    demo(tmp_path / 'demo')
    base = tmp_path / 'demo'
    report = await dispatch('jobs', {'action': 'shortlist'}, config, base)
    job = report['jobs'][0]
    await dispatch('jobs', {'action': 'mark', 'id': job['id'], 'stage': 'rejected', 'reason': 'Authored decision'}, config, base)
    status = await dispatch('jobs', {'action': 'status'}, config, base)
    assert next(j for j in status['pipeline']['jobs'] if j['id'] == job['id'])['reason'] == 'Authored decision'
    assert job['id'] not in [j['id'] for j in (await dispatch('jobs', {'action': 'shortlist'}, config, base))['jobs']]


async def test_guided_jobs_collect_reuses_runtime_with_mocked_sources(tmp_path):
    from unittest.mock import AsyncMock, patch

    from atrm.web_features import dispatch
    plan = {'version': 1, 'sources': [{'id': 'h', 'adapter': 'himalayas', 'query': {'keyword': 'Python'}}],
            'limits': {'requests': 2, 'pages': 2, 'records': 10}}
    payload = {'jobs': [{'guid': 'authored-job', 'title': 'Python Engineer', 'companyName': 'Authored',
                         'description': 'Python tools', 'applicationLink': 'https://example.invalid/apply'}]}
    get = AsyncMock(side_effect=[payload, {'jobs': []}])
    with patch('atrm.jobs.source_runtime.himalayas_get', get):
        result = await dispatch('jobs', {'action': 'collect-plan', 'plan': plan, 'run': 'ui-run', 'live': True}, {'model': 'unused'}, tmp_path)
    assert result['status'] == 'finished' and result['requests'] == 2
    assert (await dispatch('jobs', {'action': 'collection-status', 'run': 'ui-run'}, {}, tmp_path)) == result
    with patch('atrm.jobs.source_runtime.himalayas_get', side_effect=AssertionError('Finished run must not refetch')):
        again = await dispatch('jobs', {'action': 'collect-plan', 'plan': plan, 'run': 'ui-run', 'live': True, 'resume': True}, {}, tmp_path)
    assert again == result


async def test_guided_gmail_labels_are_explicit_scoped_and_close_client(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock, patch

    from atrm.web_features import dispatch
    google = SimpleNamespace(services=Mock(return_value=['gmail']),
                             get=AsyncMock(return_value={'labels': [{'id': 'L1', 'name': 'Authored alerts'}]}),
                             http=SimpleNamespace(aclose=AsyncMock()))
    with patch('atrm.cli.google_client', return_value=google) as make:
        await dispatch('jobs', {'action': 'status'}, {}, tmp_path)
        make.assert_not_called()
        labels = await dispatch('jobs', {'action': 'gmail-labels'}, {}, tmp_path)
    assert labels == {'labels': [{'id': 'L1', 'name': 'Authored alerts'}]}
    google.get.assert_awaited_once_with('https://gmail.googleapis.com/gmail/v1/users/me/labels')
    google.http.aclose.assert_awaited_once()
