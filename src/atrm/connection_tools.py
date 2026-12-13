"""Read-only capability inspection and deterministic connection guidance."""
from . import settings
from .google import SCOPES, WRITE_SCOPES
from .tools import Tool, object_schema

CAPABILITIES = ('gmail_read', 'calendar_read', 'drive_read', 'calendar_write', 'drive_write', 'mcp_tools')


def guidance(snapshot, requested, server=None, remote_tools=None):
    if not isinstance(requested, list) or not requested or any(item not in CAPABILITIES for item in requested):
        raise ValueError('Choose explicit supported capabilities; do not infer permissions from a task description')
    if len(set(requested)) != len(requested):
        raise ValueError('Capabilities must be distinct')
    rows = []
    google = snapshot['google']
    for capability in requested:
        if capability == 'mcp_tools':
            if not server or not isinstance(remote_tools, list) or not remote_tools or any(not isinstance(t, str) or not t or '*' in t for t in remote_tools):
                raise ValueError('MCP guidance needs a configured server name and exact remote tool names')
            entry = next((item for item in snapshot['mcp_servers'] if item['name'] == server), None)
            if entry is None:
                rows.append({'capability': capability, 'server': server, 'status': 'not_configured',
                             'next': 'Choose a reviewed provider and configure it directly in Connections. No endpoint or connector is selected automatically.'})
                continue
            allowed = entry['allowed_tools']
            admitted = [tool for tool in remote_tools if allowed is None or tool in allowed]
            blocked = [tool for tool in remote_tools if tool not in admitted]
            known = [tool for tool in admitted if tool in entry['tools']]
            rows.append({'capability': capability, 'server': server, 'requested_tools': remote_tools,
                         'registered_requested_tools': known, 'blocked_by_allowlist': blocked,
                         'status': 'blocked_by_allowlist' if blocked else 'cached_registration_unverified' if len(known) == len(remote_tools) else 'not_registered_in_cached_session',
                         'suggested_allowed_tools': list(dict.fromkeys(remote_tools)),
                         'next': 'Review exact allowed tool names in Connections. Testing or signing in is a separate direct action; do not broaden to every tool.',
                         'caveat': 'Configured read-only/trusted labels and cached registration do not verify remote implementation behavior or current access.'})
            continue
        service, kind = capability.split('_')
        writing = kind == 'write'
        family = f'{service}_'
        matching = [item for item in snapshot['registered_tools'] if item['name'].startswith(family)
                    and (item['network'] if writing else item['name'] in {
                        'gmail_search', 'gmail_read', 'gmail_thread', 'calendar_events', 'calendar_list', 'drive_search', 'drive_read'})]
        if writing:
            matching = [item for item in matching if item['name'] not in {'calendar_events', 'calendar_list', 'drive_search', 'drive_read'}]
        config_ok = service in google['requested_read_services'] and (not writing or service in google['configured_write_services'])
        status = 'not_configured' if not google['configured'] else 'configuration_change_needed' if not config_ok else 'registered_unverified' if matching else 'not_registered_in_session'
        scopes = [SCOPES[service]] + ([WRITE_SCOPES[service]] if writing else [])
        rows.append({'capability': capability, 'service': service, 'status': status,
                     'minimum_services_for_this_request': [service],
                     'minimum_write_services_for_this_request': [service] if writing else [],
                     'required_scopes_for_current_backend': scopes,
                     'registered_tools': [tool['name'] for tool in matching],
                     'currently_configured_read_services': google['requested_read_services'],
                     'currently_configured_write_services': google['configured_write_services'],
                     'next': 'Use Connections → Google to review selected services and sign in explicitly if needed. Do not enable unrelated services or writes.',
                     'constraints': 'Review access granted on the consent screen; configuration/registration alone is not proof. Existing broader grants are not narrowed automatically.',
                     'backend_boundaries': 'Supported file create/update/trash only; no native Docs/Sheets/Slides editing or file sharing.' if capability == 'drive_write' else 'Only the registered tool contracts are supported; no broader permission is inferred.',
                     'effect_boundary': 'Writes additionally need a concrete payload and host approval/grant checks; inspection authorizes no action.' if writing else 'Use read-only access and narrow the task scope (selected mail labels/query or documents) separately from OAuth consent.'})
    return {'requests': rows, 'access_verified': False, 'controls': 'connections',
            'effects': 'Guidance only: no sign-in, probe, provider request, settings edit or permission grant',
            'note': 'Ask which task/source the user intends if capabilities are ambiguous. Do not treat absence from a scoped tool list as proof the account lacks access.'}


def connection_tools(registry, config, connections=None):
    def snapshot():
        return settings.capability_snapshot(config, registry, getattr(connections, 'connected', None), getattr(connections, 'failed', None))
    async def inspect(a):
        return snapshot()
    async def guide(a):
        return guidance(snapshot(), a['capabilities'], a.get('server'), a.get('remote_tools'))
    registry.add(Tool('connections_inspect', 'Inspect secret-free local Connections settings, cached MCP metadata and registered tool flags. Does not read tokens/credentials, probe, sign in or verify access. Distinguish configured from currently usable.',
                      object_schema({}, []), inspect, False, private=True, untrusted=True))
    registry.add(Tool('connections_guide', 'Explain minimum task capabilities using local metadata. Ask the user about ambiguous needs. Google supports gmail/calendar/drive reads and calendar/drive writes; MCP needs exact server and remote tool names. No automatic permission changes/sign-in; guide to direct controls.',
                      object_schema({'capabilities': {'type': 'array', 'minItems': 1, 'uniqueItems': True, 'items': {'type': 'string', 'enum': list(CAPABILITIES)}},
                                     'server': {'type': 'string'}, 'remote_tools': {'type': 'array', 'items': {'type': 'string'}}}, ['capabilities']),
                      guide, False, private=True, untrusted=True))
