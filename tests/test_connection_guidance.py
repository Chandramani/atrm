"""Read-only guidance from local metadata, with all live/auth paths forbidden."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from conftest import call, fake_client, response, text

from atrm.agent import Agent
from atrm.connection_tools import connection_tools, guidance
from atrm.settings import capability_snapshot
from atrm.skills import load_skills
from atrm.tools import Registry, Tool, object_schema


def registry():
    result = Registry(AsyncMock(return_value=True))
    result.add(Tool('gmail_read', 'Read mail', object_schema({}, []), AsyncMock(), False, private=True, network=True))
    result.add(Tool('notes__search', 'Search notes', object_schema({}, []), AsyncMock(), True, network=True))
    return result


CONFIG = {'google': {'credentials_file': 'secret-client-path', 'client_id': 'secret-client-id',
                     'client_secret': 'secret-client-secret', 'services': ['gmail', 'drive'], 'write_services': []},
          'mcp_servers': {'notes': {'transport': 'http', 'url': 'https://user:secret-password@example.invalid/?token=secret-url-token',
                                   'headers': {'Authorization': 'Bearer secret-header'}, 'env': {'TOKEN': 'secret-env'},
                                   'command': 'secret-command', 'args': ['secret-arg'], 'allowed_tools': ['search'],
                                   'read_only_tools': ['search'], 'auto_approve_tools': []}}}


def test_metadata_never_exposes_secret_fields_or_failure_bodies():
    result = capability_snapshot(CONFIG, registry(), {'notes': ['notes__search']}, {'notes': 'secret-error-body'})
    raw = json.dumps(result)
    for secret in ('secret-client-path', 'secret-client-id', 'secret-client-secret', 'secret-password', 'secret-url-token',
                   'secret-header', 'secret-env', 'secret-command', 'secret-arg', 'secret-error-body'):
        assert secret not in raw
    assert result['google']['access_verified'] is False
    assert result['google']['sign_in_status'] == 'not_inspected'
    assert result['mcp_servers'][0]['status'] == 'connected'  # explicitly cached, not newly verified
    assert result['mcp_servers'][0]['allowed_tools'] == ['search']
    result['mcp_servers'][0]['allowed_tools'].append('not-a-config-change')
    assert CONFIG['mcp_servers']['notes']['allowed_tools'] == ['search']


def test_google_guidance_minimizes_requested_services_and_preserves_unknown():
    snap = capability_snapshot(CONFIG, registry())
    result = guidance(snap, ['gmail_read', 'calendar_read', 'drive_write'])
    gmail, calendar, drive = result['requests']
    assert gmail['status'] == 'registered_unverified'
    assert gmail['minimum_services_for_this_request'] == ['gmail'] and not gmail['minimum_write_services_for_this_request']
    assert gmail['required_scopes_for_current_backend'] == ['https://www.googleapis.com/auth/gmail.readonly']
    assert calendar['status'] == 'configuration_change_needed'
    assert drive['minimum_write_services_for_this_request'] == ['drive']
    assert drive['required_scopes_for_current_backend'] == ['https://www.googleapis.com/auth/drive.readonly', 'https://www.googleapis.com/auth/drive.file']
    absent = guidance(capability_snapshot({}, Registry(None)), ['calendar_read'])
    assert absent['requests'][0]['status'] == 'not_configured'
    configured = guidance(capability_snapshot(CONFIG, Registry(None)), ['gmail_read'])
    assert configured['requests'][0]['status'] == 'not_registered_in_session'


def test_mcp_allowlist_empty_blocked_missing_and_cached_failure():
    snap = capability_snapshot(CONFIG, registry(), {}, {'notes': 'private failure'})
    blocked = guidance(snap, ['mcp_tools'], 'notes', ['send'])['requests'][0]
    assert blocked['status'] == 'blocked_by_allowlist' and blocked['blocked_by_allowlist'] == ['send']
    assert snap['mcp_servers'][0]['status'] == 'failed'
    cached = capability_snapshot(CONFIG, registry(), {'notes': ['notes__search']})
    assert guidance(cached, ['mcp_tools'], 'notes', ['search'])['requests'][0]['status'] == 'cached_registration_unverified'
    allowed = guidance(snap, ['mcp_tools'], 'notes', ['search'])['requests'][0]
    assert allowed['status'] == 'not_registered_in_cached_session'
    snap['mcp_servers'][0]['allowed_tools'] = []
    assert guidance(snap, ['mcp_tools'], 'notes', ['search'])['requests'][0]['blocked_by_allowlist'] == ['search']
    assert guidance(snap, ['mcp_tools'], 'missing', ['search'])['requests'][0]['status'] == 'not_configured'
    with pytest.raises(ValueError):
        guidance(snap, ['mcp_tools'], 'notes', ['*'])
    with pytest.raises(ValueError):
        guidance(snap, ['gmail_send'])


async def test_inspection_and_scripted_agent_never_probe_read_credentials_or_change_access(tmp_path):
    tools = registry()
    connections = SimpleNamespace(connected={'notes': ['notes__search']}, failed={})
    connection_tools(tools, CONFIG, connections)
    original = json.dumps(CONFIG, sort_keys=True)
    with patch('atrm.cli.google_client', side_effect=AssertionError('No credentials')), patch('atrm.mcp.MCPConnections', side_effect=AssertionError('No MCP')), patch('httpx2.AsyncClient', side_effect=AssertionError('No HTTP')):
        inspected = await tools.execute('connections_inspect', {})
        assert inspected['google']['configured']
        client = fake_client(response([call('connections_inspect', {}, 'inspect')], 'tool_use'),
                             response([call('connections_guide', {'capabilities': ['gmail_read']}, 'guide')], 'tool_use'),
                             response([text('Gmail is configured, but current access is unverified. Review Connections yourself.')]))
        agent = Agent(client, 'scripted', tools, load_skills())
        run = await agent.run('What access do you need to read my labeled job alerts?', skill='connection-guide')
    assert run.status == 'done' and json.dumps(CONFIG, sort_keys=True) == original
    tools.tools['gmail_read'].handler.assert_not_awaited()
    tools.tools['notes__search'].handler.assert_not_awaited()
    assert not {'connections_inspect', 'connections_guide'} & {tool.name for tool in agent._readonly(None)}
    assert not list(tmp_path.iterdir())
    assert set(load_skills()['connection-guide']['tools']) == {'read_skill', 'connections_inspect', 'connections_guide'}
