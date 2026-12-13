"""Agent-led Google actions against authored HTTP fixtures, never real providers/models."""
from unittest.mock import AsyncMock

from conftest import call, fake_client, response, text
from test_google_actions import SCOPES, event, setup, writes

from atrm import cli
from atrm.action_chat import action_chat_tools
from atrm.agent import Agent
from atrm.google import google_tools
from atrm.google_actions import ActionStore
from atrm.local_ops import LocalOperations
from atrm.run_journal import RunJournal
from atrm.skills import load_skills
from atrm.tools import Registry


def harness(tmp_path, approval=True):
    _, google, fake = setup(tmp_path)
    registry = Registry(AsyncMock(return_value=approval))
    path = tmp_path / '.atrm/google-actions.sqlite'
    workspace = tmp_path / 'workspace'
    # Deliberately leave legacy global strict mode off: a per-action grant still binds.
    google_tools(registry, google, list(SCOPES), action_path=path, workspace=workspace)
    config = {'google': {'services': ['calendar', 'drive'], 'write_services': ['calendar', 'drive']}}
    operations = LocalOperations(tmp_path / '.atrm/operations.json', 20)
    registry.operations = operations
    action_chat_tools(registry, google, config, tmp_path, operations)
    return registry, google, fake, ActionStore(path, workspace=workspace), config, operations


def arguments():
    return {key: value for key, value in event().items() if key != 'action_id'}


async def test_plan_generates_and_reuses_identity_and_denial_makes_no_write(tmp_path):
    registry, google, fake, store, _, _ = harness(tmp_path, approval=False)
    try:
        plan = await registry.execute('google_action_plan', {'operation': 'calendar_create', 'arguments': arguments()})
        assert 'error' not in plan and plan['review']['grant_decision'] == 'requested'
        assert fake.requests == []
        same = await registry.execute('google_action_plan', {'operation': 'calendar_create', 'arguments': arguments()})
        assert same['action_id'] == plan['action_id']
        refused = await registry.execute('google_action_execute', {'action_id': plan['action_id'], 'review': plan['review']})
        assert 'error' in refused and fake.requests == []
        assert store.grant_status(plan['action_id'])['decision'] == 'requested'
        invalid = await registry.execute('google_action_plan', {'operation': 'calendar_create', 'arguments': {**arguments(), 'end': '2020-01-01T00:00:00Z'}})
        assert 'error' in invalid
    finally:
        await google.http.aclose()


async def test_exact_review_execute_replay_and_legacy_path_cannot_ignore_revocation(tmp_path):
    registry, google, fake, store, _, _ = harness(tmp_path)
    try:
        plan = await registry.execute('google_action_plan', {'operation': 'calendar_create', 'arguments': arguments()})
        changed = {**plan['review'], 'payload': {**plan['review']['payload'], 'title': 'Unapproved change'}}
        assert 'error' in await registry.execute('google_action_execute', {'action_id': plan['action_id'], 'review': changed})
        store.decide_grant(plan['action_id'], 1, False)
        # Even the old raw write registered with require_grants=False must respect a recorded grant.
        refused = await registry.execute('calendar_create', {**arguments(), 'action_id': plan['action_id']})
        assert 'error' in refused and writes(fake) == []
        assert 'error' in await registry.execute('google_action_execute', {'action_id': plan['action_id'], 'review': plan['review']})
        store.decide_grant(plan['action_id'], 2, True)
        fresh = (await registry.execute('google_actions', {}))['actions'][0]
        result = await registry.execute('google_action_execute', {'action_id': fresh['action_id'], 'review': fresh['review']})
        assert result['state'] == 'succeeded' and len(writes(fake)) == 1
        assert 'token' not in str(await registry.execute('google_actions', {}))
        again = await registry.execute('google_action_execute', {'action_id': fresh['action_id'], 'review': fresh['review']})
        assert again['state'] == 'succeeded' and len(writes(fake)) == 1
    finally:
        await google.http.aclose()


async def test_uncertain_create_checks_read_only_after_revocation_and_pause(tmp_path):
    registry, google, fake, store, config, operations = harness(tmp_path)
    try:
        plan = await registry.execute('google_action_plan', {'operation': 'drive_create', 'arguments': {'name': 'Authored brief', 'content': 'Authored complete content', 'mime_type': 'text/markdown'}})
        fake.lose_response = True
        result = await registry.execute('google_action_execute', {'action_id': plan['action_id'], 'review': plan['review']})
        assert result['state'] == 'unknown' and len(writes(fake)) == 1
        before = len(fake.requests)
        still = await registry.execute('google_action_execute', {'action_id': plan['action_id'], 'review': plan['review']})
        assert still['state'] == 'unknown' and len(fake.requests) == before
        store.decide_grant(plan['action_id'], 2, False)
        config['google']['write_services'] = []
        operations.pause()
        checked = await registry.execute('google_action_check', {'action_id': plan['action_id']})
        assert checked['state'] == 'succeeded' and checked['grant_decision'] == 'revoked'
        assert len(writes(fake)) == 1
        assert all(request.method == 'GET' for request in fake.requests[before:])
    finally:
        await google.http.aclose()


async def test_scripted_agent_journal_allows_read_only_reconciliation_of_unknown_write(tmp_path):
    registry, google, fake, _, _, _ = harness(tmp_path)
    try:
        plan = await registry.execute('google_action_plan', {'operation': 'calendar_create', 'arguments': arguments()})
        fake.lose_response = True
        client = fake_client(response([call('google_action_execute', {'action_id': plan['action_id'], 'review': plan['review']}, 'execute')], 'tool_use'),
                             response([call('google_action_check', {'action_id': plan['action_id']}, 'check')], 'tool_use'),
                             response([text('The create was uncertain; the requested identity lookup confirmed the resource. No second create was sent.')]))
        journal = RunJournal(tmp_path / '.atrm/run-journal.sqlite', 'authored-session', managed=cli.GOOGLE_WRITES,
                             settled=cli.google_settled(tmp_path), reference=lambda name, args: args.get('action_id'))
        try:
            agent = Agent(client, 'scripted', registry, load_skills(), journal=journal)
            result = await agent.run('Execute my reviewed event. If uncertain, check it read-only.', skill='google-actions')
            assert result.status == 'done'
            assert agent.side_effect('google_action_check') is False
            assert len(writes(fake)) == 1 and any(request.method == 'GET' for request in fake.requests)
            assert journal.status() == []
        finally:
            journal.close()
    finally:
        await google.http.aclose()


async def test_conflicting_marker_does_not_confirm_or_repeat_create(tmp_path):
    registry, google, fake, store, _, _ = harness(tmp_path)
    try:
        plan = await registry.execute('google_action_plan', {'operation': 'calendar_create', 'arguments': arguments()})
        fake.lose_response = True
        result = await registry.execute('google_action_execute', {'action_id': plan['action_id'], 'review': plan['review']})
        resource = store.action(plan['action_id'])['resource']
        fake.resources[resource]['extendedProperties']['private']['antonPayload'] = 'authored-conflict'
        checked = await registry.execute('google_action_check', {'action_id': plan['action_id']})
        assert checked['state'] == 'needs_review' and len(writes(fake)) == 1
        again = await registry.execute('google_action_execute', {'action_id': plan['action_id'], 'review': plan['review']})
        assert result['state'] == 'unknown' and again['state'] == 'needs_review'
        assert len(writes(fake)) == 1
    finally:
        await google.http.aclose()


async def test_local_inventory_without_connection_and_no_automatic_sign_in(tmp_path):
    registry = Registry(AsyncMock(return_value=True))
    action_chat_tools(registry, None, {}, tmp_path)
    assert await registry.execute('google_actions', {}) == {'actions': [], 'available_operations': []}
    assert not (tmp_path / '.atrm/google-actions.sqlite').exists()
    result = await registry.execute('google_action_plan', {'operation': 'calendar_create', 'arguments': arguments()})
    assert 'not connected' in result['error'] and 'No automatic sign-in' in result['error']
    assert not (tmp_path / '.atrm/google-actions.sqlite').exists()
