"""Read-only recovery guidance. Release, retry and pause controls stay host-owned."""
from .tools import Tool, object_schema


def recovery_tools(registry, config, base):
    async def inspect(args):
        from .web_features import dispatch
        result = await dispatch('recovery', {'action': 'status'}, config, base)
        result['calls'] = [row for row in result['calls'] if row['tool'] not in ('recovery_inspect', 'recovery_review')]
        return result

    async def review(args):
        data = await inspect({})
        matches = [row for row in data['calls'] if row['session'] == args['session']
                   and row['call_id'] == args['call_id'] and row['run'] == args['run']]
        if len(matches) != 1:
            raise ValueError('No unique unresolved call matches; inspect recovery again')
        call = matches[0]
        return {'status': 'needs_user_inspection', 'call': call, 'outcome': 'unknown',
                'next': 'Open Recovery, inspect the exact payload and provider state, then decide whether to release. Release is not retry or proof of success.',
                'effects': 'No release, retry, provider lookup, grant change or model call performed'}

    registry.add(Tool('recovery_inspect', 'Inspect local unresolved calls, shared budgets and child receipts. Never infer failed/no-effect from timeout. Resolve references internally; if ambiguous ask by task/tool/session, not IDs.',
                      object_schema({}, []), inspect, False, private=True, untrusted=True))
    registry.add(Tool('recovery_review', 'Prepare read-only guidance for one exact unresolved call from recovery_inspect. Does not release or retry. User must inspect provider truth and use direct safety controls. No automatic worker-death inference.',
                      object_schema({key: {'type': 'string'} for key in ('session', 'call_id', 'run')}, ['session', 'call_id', 'run']),
                      review, False, private=True, untrusted=True))


def with_payloads(base, rows):
    """Expose only a hash-bound call input, never the surrounding conversation."""
    import re

    from . import cli
    from .paths import state_dir
    from .run_journal import binding

    directory = (state_dir(base) / 'sessions').resolve()
    result = []
    for row in rows:
        item = dict(row, payload=None, payload_status='unavailable')
        session = row['session']
        if re.fullmatch(r'[A-Za-z0-9_-]+', session):
            path = directory / f'{session}.json'
            if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(directory) and path.stat().st_size <= 5_000_000:
                try:
                    messages, _ = cli.load_session(path)
                    for message in messages:
                        content = message.get('content')
                        if message.get('role') != 'assistant' or not isinstance(content, list):
                            continue
                        for block in content:
                            if (isinstance(block, dict) and block.get('type') == 'tool_use'
                                    and block.get('id') == row['call_id'] and block.get('name') == row['tool']
                                    and isinstance(block.get('input'), dict) and binding(row['tool'], block['input']) == row['binding']):
                                item.update(payload=block['input'], payload_status='bound_transcript')
                except (OSError, ValueError, TypeError, AttributeError):
                    pass  # Missing/unreadable evidence stays unknown; never invent an input.
        result.append(item)
    return result
