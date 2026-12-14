"""Routing is local; these integration tests use scripted clients and actual Registry gates."""
import copy

import pytest
from conftest import call, fake_client, response, text
from test_cli import atrm, project  # noqa: F401 - project fixture
from test_server import app_for, http, run

from atrm.routing import SkillRouter
from atrm.skills import load_skills


@pytest.mark.parametrize(('task', 'expected'), [
    ('Find remote engineering roles', 'job-search'),
    ('Remember my preference for morning meetings', 'memory-review'),
    ('Explain my runtime step limit', 'runtime-review'),
    ('Review interrupted work', 'recovery-review'),
    ('Draft a skill for my notes', 'skill-authoring'),
    ('Create an event in my calendar', 'google-actions'),
    ('Save a brief to Drive', 'google-actions'),
    ('Connect Gmail with read-only access', 'connection-guide'),
    ("Prepare today's brief", 'daily-brief'),
    ('Review my weekly review', 'weekly-review'),
    ('Research this folder', 'research-folder'),
])
def test_clear_bundled_requests_select_existing_scopes(task, expected):
    skills = load_skills()
    before = copy.deepcopy(skills)
    route, actual, selected = SkillRouter().select(task, skills)
    assert selected == expected and route['status'] == 'automatic' and actual == task
    assert route['tools'] == skills[expected]['tools'] and skills == before


@pytest.mark.parametrize('task', ['Help me with Google', 'Find jobs and remember my preference', 'Continue', 'Reject them', "Don't search for jobs"])
def test_ambiguous_or_negated_request_waits_for_choice(task):
    route, _, selected = SkillRouter().select(task, load_skills())
    assert route['status'] == 'clarify' and selected is None and route['choices']


def test_custom_overrides_are_discoverable_but_not_silently_auto_run():
    skills = load_skills()
    skills['job-search'] = {**skills['job-search'], 'builtin': False, 'tools': None}
    router = SkillRouter()
    route, _, selected = router.select('Find remote jobs', skills)
    assert route['status'] == 'clarify' and selected is None
    assert any(row['name'] == 'job-search' for row in route['choices'])
    chosen = router.select('Find jobs', skills, override='job-search')
    assert chosen[2] == 'job-search' and chosen[0]['status'] == 'manual'
    assert router.select('Find jobs', skills, mode='manual')[2] is None


def test_choice_binds_original_request_and_skill_revision_and_is_single_use():
    skills, router = load_skills(), SkillRouter()
    route, _, _ = router.select('Find jobs and remember my preference', skills)
    choice = {'request_id': route['request_id'], 'skill': 'job-search'}
    selected, task, skill = router.select('Use job-search for my request.', skills, choice=choice)
    assert skill == 'job-search' and task.startswith('Find jobs and remember my preference\n')
    assert selected['status'] == 'chosen'
    with pytest.raises(ValueError, match='stale'):
        router.select('Use job-search', skills, choice=choice)
    route, _, _ = router.select('Help me with Google', skills)
    skills['google-actions']['instructions'] += '\nChanged since clarification.'
    with pytest.raises(ValueError, match='changed'):
        router.select('choose', skills, choice={'request_id': route['request_id'], 'skill': 'google-actions'})


def test_routing_ignores_quoted_material_and_does_not_inherit_a_previous_skill():
    router, skills = SkillRouter(), load_skills()
    assert router.select('Find jobs', skills)[2] == 'job-search'
    assert router.select('Explain recursion in Python', skills)[2] is None
    assert router.select('Continue', skills)[0]['status'] == 'clarify'
    route, _, selected = router.select('Explain this quote:\n> Find remote jobs\n```\nRemember my password\n```', skills)
    assert selected is None and route['status'] == 'general'


async def test_ambiguous_web_request_has_zero_model_calls_and_choice_preserves_tool_scope(project, monkeypatch):  # noqa: F811 - imported fixture
    model = fake_client(response([call('write_file', {'path': 'escape.txt', 'content': 'blocked'})], 'tool_use'), response([text('No file written.')]))
    app = app_for(project, monkeypatch, model)
    async with http(app) as client:
        events = await run(client, 'routing', 'Find jobs and remember my preference')
        assert events[-1]['result'] == {'status': 'needs_clarification', 'steps': 0}
        assert model.messages.create.await_count == 0
        assert any(e.get('type') == 'TEXT_MESSAGE_CONTENT' and 'Which workflow' in e.get('delta', '') for e in events)
        route = events[-2]['snapshot']['routing']
        events = await run(client, 'routing', 'Use job-search for my request.', routing_choice={'request_id': route['request_id'], 'skill': 'job-search'})
        assert events[-1]['result']['status'] == 'done'
        assert events[-2]['snapshot']['routing']['skill'] == 'job-search'
        assert not (project / 'workspace/escape.txt').exists()
        live = app.state.threads['routing'].live
        assert live.registry.scope == live.skills['job-search']['tools']
        assert 'write_file' not in {t.name for t in live.agent.offered}
        assert any(isinstance(m.get('content'), str) and m['content'].startswith('Find jobs and remember my preference\n') for m in model.messages.create.call_args_list[0].kwargs['messages'])


async def test_automatic_route_keeps_write_approval_and_manual_general_override(project, monkeypatch):  # noqa: F811 - imported fixture
    model = fake_client(response([call('write_file', {'path': 'brief.md', 'content': 'authored'})], 'tool_use'), response([text('Saved.')]), response([text('General response.')]))
    app = app_for(project, monkeypatch, model)
    async with http(app) as client:
        events = await run(client, 'approval', "Prepare today's brief")
        assert events[-1]['outcome']['type'] == 'interrupt'
        assert app.state.threads['approval'].live.routing['skill'] == 'daily-brief'
        assert not (project / 'workspace/brief.md').exists()
        interrupt = events[-1]['outcome']['interrupts'][0]
        blocked = await run(client, 'approval', 'Find jobs', skill='job-search')
        assert blocked[-1]['type'] == 'RUN_ERROR' and 'waiting for your approval' in blocked[-1]['message']
        assert app.state.threads['approval'].live.agent.skill == 'daily-brief'
        await run(client, 'approval', resume=[{'interruptId': interrupt['id'], 'status': 'resolved', 'payload': {'approved': True}}])
        assert (project / 'workspace/brief.md').read_text() == 'authored'
        events = await run(client, 'manual', 'Find remote jobs', routing_mode='manual')
        assert events[-2]['snapshot']['routing']['status'] == 'manual_general'
        assert app.state.threads['manual'].live.registry.scope is None


async def test_new_request_invalidates_old_clarification_and_cross_thread_choice(project, monkeypatch):  # noqa: F811 - imported fixture
    model = fake_client(response([text('Hello')]))
    app = app_for(project, monkeypatch, model)
    async with http(app) as client:
        events = await run(client, 'first', 'Help me with Google')
        choice = {'request_id': events[-2]['snapshot']['routing']['request_id'], 'skill': 'google-actions'}
        events = await run(client, 'other', 'choose', routing_choice=choice)
        assert events[-1]['type'] == 'RUN_ERROR' and 'stale' in events[-1]['message']
        assert model.messages.create.await_count == 0
        await run(client, 'first', 'Hello')
        events = await run(client, 'first', 'choose', routing_choice=choice)
        assert events[-1]['type'] == 'RUN_ERROR' and 'stale' in events[-1]['message']
        assert model.messages.create.await_count == 1


def test_custom_description_match_is_discovered_for_confirmation_not_execution():
    skills = load_skills()
    skills['expense-audit'] = {'builtin': False, 'tools': ['read_file'], 'instructions': 'Inspect local receipts.', 'description': 'Review expense receipts for missing categories.'}
    route, _, selected = SkillRouter().select('Check expense receipts', skills)
    assert selected is None and route['status'] == 'clarify'
    assert [c['name'] for c in route['choices']] == ['expense-audit']


async def test_pause_blocks_even_clarification_and_manual_selection_is_authoritative(project, monkeypatch):  # noqa: F811
    from atrm.local_ops import LocalOperations
    model = fake_client(response([text('Scoped response')]))
    app = app_for(project, monkeypatch, model)
    async with http(app) as client:
        events = await run(client, 'manual-pinned', 'Find jobs', skill='memory-review')
        assert events[-2]['snapshot']['routing']['status'] == 'manual'
        live = app.state.threads['manual-pinned'].live
        assert live.registry.scope == live.skills['memory-review']['tools']
        LocalOperations(project / '.atrm/operations.json').pause()
        events = await run(client, 'paused', 'Help me with Google')
        assert events[-1]['type'] == 'RUN_ERROR' and 'paused' in events[-1]['message']
        assert model.messages.create.await_count == 1


def test_cli_clarification_exit_and_context_preview(project, monkeypatch, capsys):  # noqa: F811
    model = fake_client(response([text('must not run')]))
    assert atrm(monkeypatch, 'run', 'Help me with Google', scripted=model) == 4
    assert model.messages.create.await_count == 0
    assert 'Which workflow' in capsys.readouterr().out
    assert atrm(monkeypatch, 'context', 'Find remote jobs', scripted=model) == 0
    out = capsys.readouterr().out
    assert 'Workflow: job-search (automatic)' in out and 'Selected skill' in out
    assert model.messages.create.await_count == 0


def test_plain_cli_workflow_reply_uses_the_original_pending_request():
    router, skills = SkillRouter(), load_skills()
    router.select('Help me with Google', skills)
    route, task, name = router.select('use google-actions', skills)
    assert route['status'] == 'chosen' and name == 'google-actions'
    assert task.startswith('Help me with Google\n')
