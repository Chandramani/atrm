"""Skill drafting and permission review with scripted chat, never live models."""
from unittest.mock import AsyncMock, patch

import pytest
from conftest import call, fake_client, response, text

from atrm.agent import Agent
from atrm.skill_tools import SkillDrafts, skill_tools
from atrm.skills import SkillError, clean_skill, load_skills, save_skill
from atrm.tools import Registry, Tool, object_schema

SKILL = {'name': 'authored-review', 'description': 'Inspect saved notes',
         'instructions': '1. Read only the requested note.\n2. Report missing evidence.', 'tools': ['read_file']}


def setup(tmp_path, approve=True):
    registry = Registry(AsyncMock(return_value=approve))
    registry.add(Tool('read_file', 'Read a local note', object_schema({}, []), AsyncMock(return_value='authored note'), False, private=True))
    skill_tools(registry, tmp_path / 'skills', tmp_path / '.atrm/skill-drafts.sqlite')
    return registry, SkillDrafts(tmp_path / '.atrm/skill-drafts.sqlite', tmp_path / 'skills', registry)


async def test_draft_denial_exact_approval_install_and_no_activation(tmp_path):
    registry, drafts = setup(tmp_path, approve=False)
    draft = await registry.execute('skills_draft', {'skill': SKILL})
    assert draft['status'] == 'draft_only' and not (tmp_path / 'skills/authored-review/SKILL.md').exists()
    assert 'error' in await registry.execute('skills_install', draft | {'review': draft['review']})  # unexpected status rejected by schema
    args = {'draft_id': draft['draft_id'], 'review': draft['review']}
    assert 'error' in await registry.execute('skills_install', args)
    assert not (tmp_path / 'skills/authored-review/SKILL.md').exists()
    registry.approve = AsyncMock(return_value=True)
    installed = await registry.execute('skills_install', args)
    assert installed['status'] == 'installed_not_selected' and installed['active'] is False
    assert load_skills(tmp_path / 'skills')['authored-review']['tools'] == ['read_file']
    assert (await registry.execute('skills_install', args))['status'] == 'already_installed'
    assert registry.scope is None
    assert drafts.drafts()['drafts'][0]['status'] == 'installed'


def test_draft_rejects_empty_wildcard_unknown_tools_and_changed_contract(tmp_path):
    registry, drafts = setup(tmp_path)
    for tools in ([], ['*'], ['read_*'], ['missing'], ['skills_install'], ['read_file', 'read_file']):
        with pytest.raises(SkillError):
            drafts.prepare({**SKILL, 'tools': tools})
    draft = drafts.prepare(SKILL)
    with pytest.raises(SkillError, match='exact saved draft'):
        drafts.install(draft['draft_id'], {**draft['review'], 'instructions': 'Changed after review'})
    registry.tools['read_file'].network = True
    with pytest.raises(SkillError, match='contracts changed'):
        drafts.install(draft['draft_id'], draft['review'])
    assert not (tmp_path / 'skills/authored-review/SKILL.md').exists()


def test_base_skill_changes_reject_stale_approval_and_direct_editor_stays_usable(tmp_path):
    _, drafts = setup(tmp_path)
    draft = drafts.prepare(SKILL)
    name, source = clean_skill({**SKILL, 'instructions': 'Direct user edit'})
    save_skill(tmp_path / 'skills', name, source)
    with pytest.raises(SkillError, match='changed after drafting'):
        drafts.install(draft['draft_id'], draft['review'])
    assert load_skills(tmp_path / 'skills')[name]['instructions'].strip() == 'Direct user edit'
    updated = drafts.prepare(SKILL)
    assert updated['review']['before']['instructions'].strip() == 'Direct user edit'
    assert updated['review']['base_revision'] != draft['review']['base_revision']


def test_builtin_override_is_explicit_and_symlink_targets_are_refused(tmp_path):
    registry, drafts = setup(tmp_path)
    registry.add(Tool('write_file', 'Write local file', object_schema({}, []), AsyncMock(), True))
    built_in = drafts.prepare({**SKILL, 'name': 'daily-brief'})
    assert built_in['review']['before'] and built_in['review']['base_revision']
    assert built_in['review']['removed_tools']
    outside = tmp_path / 'outside'
    outside.mkdir()
    (tmp_path / 'skills/escape').symlink_to(outside, target_is_directory=True)
    with pytest.raises(SkillError, match='symbolic'):
        drafts.prepare({**SKILL, 'name': 'escape'})
    assert list(outside.iterdir()) == []


async def test_scripted_actual_agent_drafts_and_installs_without_self_selection(tmp_path):
    from types import SimpleNamespace

    registry, _ = setup(tmp_path)
    skills = load_skills()
    # A deterministic ID allows an authored install proposal without asking a person for it.
    _, drafts = setup(tmp_path)
    prepared = drafts.prepare(SKILL)['review']
    client = fake_client(response([call('skills_inspect', {}, 'catalog')], 'tool_use'),
                         response([call('skills_draft', {'skill': SKILL}, 'draft')], 'tool_use'),
                         response([call('skills_install', {'draft_id': 'authored-id', 'review': prepared}, 'install')], 'tool_use'),
                         response([text('Saved for explicit use; not activated.')]))
    with patch('atrm.skill_tools.uuid.uuid4', return_value=SimpleNamespace(hex='authored-id')):
        agent = Agent(client, 'scripted', registry, skills)
        result = await agent.run('Draft a notes workflow with read-only file access', skill='skill-authoring')
    assert result.status == 'done'
    assert 'authored-review' not in agent.skills
    assert not {'skills_inspect', 'skills_draft', 'skills_drafts', 'skills_install'} & {t.name for t in agent._readonly(None)}


async def test_explicit_skill_refresh_is_guarded_and_does_not_open_a_session(tmp_path):
    import httpx2

    from atrm.server import create_app

    app = create_app({'model': 'unused'}, tmp_path, token='host-token')
    with patch('atrm.cli.model_client', side_effect=AssertionError('No model client')):
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url='http://localhost') as client:
            assert (await client.post('/api/skills/refresh', json={})).status_code == 403
            result = await client.post('/api/skills/refresh', json={}, headers={'x-atrm-token': 'host-token'})
    assert result.status_code == 200 and result.json()['waiting_sessions'] == []
    assert any(skill['name'] == 'skill-authoring' for skill in result.json()['skills'])
    assert not (tmp_path / '.atrm/sessions').exists()


async def test_explicit_use_refreshes_an_idle_chat_without_auto_selecting(tmp_path, monkeypatch):
    from test_server import app_for, http, run

    from atrm import cli

    monkeypatch.setenv('ANTHROPIC_API_KEY', 'authored-test-key')
    cli.init(tmp_path)
    model = fake_client(repeat=response([text('Authored response')]))
    app = app_for(tmp_path, monkeypatch, model)
    async with http(app) as client:
        await run(client, 'existing', 'Hello')
        name, source = clean_skill(SKILL)
        save_skill(tmp_path / 'skills', name, source)
        count = model.messages.create.await_count
        refreshed = await client.post('/api/skills/refresh?thread=existing', json={})
        assert refreshed.status_code == 200 and refreshed.json()['waiting_sessions'] == []
        assert model.messages.create.await_count == count  # Refresh is setup, not a model request.
        events = await run(client, 'existing', 'Review my requested note', skill=name)
        assert not any(event['type'] == 'RUN_ERROR' for event in events)
        assert {tool['name'] for tool in model.messages.create.await_args.kwargs['tools']} == {'read_file'}
