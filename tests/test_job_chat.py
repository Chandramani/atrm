"""Scripted chat-tool orchestration: no LLM, credentials or live source calls."""
from unittest.mock import AsyncMock, patch

import pytest

from atrm.jobs.chat import ChatSearch
from atrm.jobs.tools import job_tools
from atrm.jobs.workflow import Workflow
from atrm.tools import Registry

PLAN = {'version': 1, 'sources': [{'id': 'h', 'adapter': 'himalayas', 'query': {'keyword': 'Python'}}],
        'limits': {'requests': 2, 'pages': 2, 'records': 5, 'wait_seconds': 30, 'request_timeout': 10}}
CAREER = {'target_titles': ['Engineer'], 'evidence': [{'text': 'Built Python systems', 'terms': ['Python']}]}


def setup(tmp_path, approve):
    workflow = Workflow(tmp_path / '.atrm/jobs.sqlite', tmp_path / 'workspace')
    registry = Registry(approve)
    job_tools(registry, workflow, {}, tmp_path)
    return workflow, registry


async def test_scripted_chat_profile_plan_approval_collection_shortlist_decision(tmp_path):
    approve = AsyncMock(return_value=True)
    workflow, registry = setup(tmp_path, approve)
    assert (await registry.execute('jobs_profile', {}))['profile'] is None
    saved = await registry.execute('jobs_save_profile', {'profile': CAREER})
    assert saved['profile']['evidence'][0]['id'].startswith('experience-')
    approve.assert_awaited_once()
    with patch('atrm.cli.google_client', side_effect=AssertionError('No credentials')), patch('httpx2.AsyncClient', side_effect=AssertionError('No network')):
        proposal = await registry.execute('jobs_prepare_search', {'plan': PLAN})
    assert proposal['search_id'].startswith('search-') and proposal['plan']['limits']['requests'] == 2
    get = AsyncMock(side_effect=[{'jobs': [{'guid': 'authored', 'title': 'Engineer', 'description': 'Python',
                                         'companyName': 'Example', 'applicationLink': 'https://example.invalid/job'}]}, {'jobs': []}])
    with patch('atrm.jobs.source_runtime.himalayas_get', get):
        result = await registry.execute('jobs_collect', {'search_id': proposal['search_id'], 'plan': proposal['plan']})
    assert result['status'] == 'finished' and result['records'] == 1
    assert 'cursor' not in str(result) and 'binding' not in result
    report = await registry.execute('jobs_shortlist', {})
    identifier = report['jobs'][0]['id']
    wrong = await registry.execute('jobs_mark', {'job_id': identifier, 'role': 'Different role', 'stage': 'rejected', 'reason': 'Wrong target'})
    assert 'error' in wrong and workflow.pipeline()['jobs'][0]['stage'] == 'new'
    marked = await registry.execute('jobs_mark', {'job_id': identifier, 'role': report['jobs'][0]['titles'][0], 'stage': 'interested', 'reason': 'User requested inspection'})
    assert 'error' not in marked
    assert workflow.pipeline()['jobs'][0]['stage'] == 'interested'
    with patch('atrm.jobs.source_runtime.himalayas_get', side_effect=AssertionError('No refetch')):
        replay = await registry.execute('jobs_collect', {'search_id': proposal['search_id'], 'plan': proposal['plan']})
    assert replay['requests'] == 2


async def test_denied_collection_and_profile_have_no_effect(tmp_path):
    _, registry = setup(tmp_path, AsyncMock(return_value=False))
    proposal = await registry.execute('jobs_prepare_search', {'plan': PLAN})
    with patch('atrm.jobs.source_runtime.himalayas_get', side_effect=AssertionError('Denied must not fetch')):
        assert 'error' in await registry.execute('jobs_collect', {'search_id': proposal['search_id'], 'plan': proposal['plan']})
    assert 'error' in await registry.execute('jobs_save_profile', {'profile': CAREER})
    assert (await registry.execute('jobs_profile', {}))['profile'] is None


async def test_changed_plan_unknown_id_caps_and_internal_evidence_ids(tmp_path):
    workflow, registry = setup(tmp_path, AsyncMock(return_value=True))
    search = ChatSearch(workflow, {}, tmp_path)
    proposed = search.prepare(PLAN)
    with pytest.raises(ValueError, match='exact saved plan'):
        await search.collect(proposed['search_id'], {**proposed['plan'], 'sources': []})
    with pytest.raises(ValueError):
        await search.collect('unknown', proposed['plan'])
    with pytest.raises(ValueError, match='Chat collection caps'):
        search.prepare({**PLAN, 'limits': {**PLAN['limits'], 'requests': 21}})
    one = search.save_profile(CAREER)
    assert search.save_profile(CAREER) == one
    with pytest.raises(ValueError, match='IDs are internal'):
        search.save_profile({**CAREER, 'evidence': [{'id': 'injected', 'text': 'Python', 'terms': ['Python']}]})
    assert workflow.profile() == one


async def test_actual_agent_loop_with_scripted_proposals_and_mocked_collection(tmp_path):
    from types import SimpleNamespace

    from conftest import call, fake_client, response, text

    from atrm.agent import Agent
    from atrm.skills import load_skills

    workflow, registry = setup(tmp_path, AsyncMock(return_value=True))
    # Fixed host-generated ID lets authored proposals refer to the saved result.
    normalized = ChatSearch(workflow, {}, tmp_path).prepare(PLAN)['plan']
    client = fake_client(
        response([call('jobs_save_profile', {'profile': CAREER}, 'p')], 'tool_use'),
        response([call('jobs_prepare_search', {'plan': PLAN}, 'plan')], 'tool_use'),
        response([call('jobs_collect', {'search_id': 'search-authored', 'plan': normalized}, 'collect')], 'tool_use'),
        response([call('jobs_shortlist', {}, 'shortlist')], 'tool_use'),
        response([text('No candidates returned by the authored empty page. No applications sent.')]),
    )
    with patch('atrm.jobs.chat.uuid.uuid4', return_value=SimpleNamespace(hex='authored')), patch('atrm.jobs.source_runtime.himalayas_get', AsyncMock(return_value={'jobs': []})):
        run = await Agent(client, 'scripted', registry, load_skills()).run('Find engineering roles; do not apply.', skill='job-search')
    assert run.status == 'done' and run.steps == 5
    assert not workflow.shortlist()['jobs']
    assert len(client.messages.create.await_args_list) == 5


async def test_saved_search_references_survive_fresh_chat(tmp_path):
    workflow, registry = setup(tmp_path, AsyncMock(return_value=True))
    proposed = await registry.execute('jobs_prepare_search', {'plan': PLAN})
    _, reopened = setup(tmp_path, AsyncMock(return_value=True))
    saved = await reopened.execute('jobs_searches', {})
    assert saved['searches'][0]['search_id'] == proposed['search_id']
    assert saved['searches'][0]['status'] == 'prepared_not_collected'
    assert saved['searches'][0]['plan'] == proposed['plan']
