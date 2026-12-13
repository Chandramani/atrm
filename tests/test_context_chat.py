"""Memory mutations and recovery guidance through scripted, offline chat tools."""
from unittest.mock import AsyncMock, patch

import pytest
from conftest import call, fake_client, response, text

from atrm.agent import Agent
from atrm.memory import MemoryConflict, MemoryStore, memory_tools
from atrm.paths import state_dir
from atrm.recovery_tools import recovery_tools
from atrm.run_journal import RunJournal
from atrm.skills import load_skills
from atrm.tools import Registry


def memory_registry(tmp_path, approval=True):
    store = MemoryStore(state_dir(tmp_path) / 'memory.jsonl')
    registry = Registry(AsyncMock(return_value=approval))
    memory_tools(registry, store, observe_sources=True)
    return store, registry


async def test_memory_correction_forgetting_exact_records_and_denial(tmp_path):
    store, registry = memory_registry(tmp_path)
    store.remember('fact', 'Prefers morning meetings', 'meetings', origin='user')
    item = (await registry.execute('memory_inspect', {}))['items'][0]
    result = await registry.execute('memory_correct', {'expected_memory': item, 'text': 'Prefers afternoon meetings'})
    assert result['item']['text'] == 'Prefers afternoon meetings'
    stale = await registry.execute('memory_forget', {'expected_memory': item})
    assert 'error' in stale
    current = (await registry.execute('memory_inspect', {}))['items'][0]
    registry.approve = AsyncMock(return_value=False)
    assert 'error' in await registry.execute('memory_forget', {'expected_memory': current})
    assert store.active()[0]['text'] == 'Prefers afternoon meetings'
    registry.approve = AsyncMock(return_value=True)
    assert (await registry.execute('memory_forget', {'expected_memory': current}))['forgotten']
    assert store.active() == []


def test_memory_expected_record_rechecked_inside_commit_lock(tmp_path):
    store, _ = memory_registry(tmp_path)
    _, original = store.remember('fact', 'Original', 'topic', origin='observed')
    # Stale observed correction cannot promote an observation changed by another writer.
    other = MemoryStore(store.path)
    other.remember('fact', 'New observed value', 'topic', origin='observed')
    with pytest.raises(MemoryConflict):
        store.correct(original['id'], 'Approved replacement', expected=original)
    # Exercise the check under remember's write lock, after a previously captured record.
    with pytest.raises(MemoryConflict, match='Approved memory changed'):
        store.remember('fact', 'Replacement', 'topic', origin='user', expected_item=original)
    assert not any(row['origin'] == 'user' for row in store.active())
    observed = store.active()[0]
    store.remember('fact', 'Explicit user preference', 'topic', origin='user')
    with pytest.raises(MemoryConflict, match='A user value exists'):
        store.correct(observed['id'], 'Promote the observation', expected=observed)
    assert any(row['text'] == 'Explicit user preference' for row in store.active())


async def test_scripted_agent_inspects_and_corrects_with_approval(tmp_path):
    store, registry = memory_registry(tmp_path)
    _, item = store.remember('fact', 'Use morning meetings', 'schedule')
    client = fake_client(response([call('memory_inspect', {}, 'inspect')], 'tool_use'),
                         response([call('memory_correct', {'expected_memory': item, 'text': 'Use afternoon meetings'}, 'correct')], 'tool_use'),
                         response([text('Corrected the saved preference after approval.')]))
    result = await Agent(client, 'scripted', registry, load_skills()).run('Change my meeting preference to afternoons', skill='memory-review')
    assert result.status == 'done' and store.active()[0]['text'] == 'Use afternoon meetings'
    registry.approve.assert_awaited_once()


async def test_recovery_guidance_preserves_unknown_and_has_no_release_retry_tools(tmp_path):
    path = state_dir(tmp_path) / 'run-journal.sqlite'
    journal = RunJournal(path, 'authored-session', lock=False)
    calls = [{'id': 'call-1', 'name': 'send_example', 'input': {'destination': 'authored'}}]
    batch = journal.admit('authored-run', 'Authored task', 1, calls, lambda name: True)
    journal.dispatched(batch, 'call-1')
    registry = Registry(AsyncMock(return_value=True))
    recovery_tools(registry, {}, tmp_path)
    with patch('atrm.cli.google_client', side_effect=AssertionError('No provider client')), patch('atrm.cli.model_client', side_effect=AssertionError('No LLM')):
        status = await registry.execute('recovery_inspect', {})
        review = await registry.execute('recovery_review', {'session': 'authored-session', 'call_id': 'call-1', 'run': 'authored-run'})
    assert status['calls'][0]['state'] == 'dispatched'
    assert review['outcome'] == 'unknown' and review['status'] == 'needs_user_inspection'
    assert journal.status()[0]['resolution'] is None
    assert set(registry.tools) == {'recovery_inspect', 'recovery_review'}
    assert Agent(fake_client(), 'scripted', registry, {})._readonly(None) == []
    assert 'error' in await registry.execute('recovery_review', {'session': 'wrong', 'call_id': 'call-1', 'run': 'authored-run'})
    client = fake_client(response([call('recovery_inspect', {}, 'inspect')], 'tool_use'),
                         response([call('recovery_review', {'session': 'authored-session', 'call_id': 'call-1', 'run': 'authored-run'}, 'review')], 'tool_use'),
                         response([text('The outcome is unknown. Inspect provider state in Recovery before releasing.')]))
    result = await Agent(client, 'scripted', registry, load_skills()).run('Explain my interrupted action', skill='recovery-review')
    assert result.status == 'done' and journal.status()[0]['resolution'] is None


def test_recovery_payload_requires_exact_transcript_binding(tmp_path):
    import json

    from atrm.recovery_tools import with_payloads
    from atrm.run_journal import binding
    directory = state_dir(tmp_path) / 'sessions'
    directory.mkdir(parents=True)
    arguments = {'destination': 'Authored destination'}
    row = {'session': 'example', 'call_id': 'c', 'tool': 'send_example', 'binding': binding('send_example', arguments)}
    (directory / 'example.json').write_text(json.dumps({'messages': [{'role': 'assistant', 'content': [call('send_example', arguments, 'c')]}]}))
    assert with_payloads(tmp_path, [row])[0]['payload'] == arguments
    assert with_payloads(tmp_path, [{**row, 'binding': 'wrong'}])[0]['payload'] is None
    assert with_payloads(tmp_path, [{**row, 'session': '../escape'}])[0]['payload_status'] == 'unavailable'
