"""Offline runtime chat contracts: real local backend, scripted contract providers only."""
from unittest.mock import AsyncMock

import pytest

from atrm.agent import NOT_FOR_CHILDREN
from atrm.local_ops import LocalOperations, OperationsError
from atrm.runtime_tools import RuntimeControls, runtime_tools
from atrm.tools import Registry


def setup(tmp_path):
    registry = Registry(AsyncMock(return_value=True))
    config = {'max_steps': 20}
    runtime_tools(registry, config, tmp_path)
    ops = LocalOperations(tmp_path / '.atrm/operations.json', 20)
    return registry, ops, config


async def proposal(registry, steps=2):
    return await registry.execute('runtime_prepare', {'max_steps': steps})


async def comparison(registry, plan):
    return await registry.execute('runtime_compare', {'candidate_id': plan['candidate_id'], 'review': plan['review']})


def decision(result, approve=True):
    return {'candidate_id': result['candidate_id'], 'comparison_id': result['comparison_id'],
            'decision': 'approve' if approve else 'reject', 'review': result['review']}


async def test_inspection_is_read_only_and_admission_controls_are_not_exposed(tmp_path):
    registry, ops, _ = setup(tmp_path)
    result = await registry.execute('runtime_inspect', {})
    assert result['operations']['effective_max_steps'] == 20 and result['findings'] == []
    assert not (tmp_path / '.atrm').exists()
    assert set(registry.tools) == {'runtime_inspect', 'runtime_prepare', 'runtime_compare', 'runtime_review'}
    assert set(registry.tools) <= set(NOT_FOR_CHILDREN)
    assert all(not t.network for t in registry.tools.values())
    assert not ops.path.exists()
    assert 'error' in await registry.execute('runtime_prepare', {'max_steps': 2, 'action': 'activate'})


async def test_requested_limit_is_clamped_and_proposal_does_not_activate(tmp_path):
    registry, ops, config = setup(tmp_path)
    plan = await proposal(registry, 99)
    assert plan['requested_max_steps'] == 99 and plan['effective_max_steps'] == 20
    assert plan['baseline_max_steps'] == 20 and ops.effective_steps() == 20
    assert config == {'max_steps': 20} and not ops.path.exists()
    for value in (0, 101, True):
        assert 'error' in await registry.execute('runtime_prepare', {'max_steps': value})
    inspected = await registry.execute('runtime_inspect', {})
    assert inspected['candidates'][0]['candidate_id'] == plan['candidate_id']
    assert inspected['candidates'][0]['review'] == plan['review']


async def test_comparison_and_review_denial_save_no_evidence_or_decision(tmp_path):
    registry, ops, _ = setup(tmp_path)
    plan = await proposal(registry)
    registry.approve = AsyncMock(return_value=False)
    assert 'error' in await comparison(registry, plan)
    assert not (ops.root / 'evaluations').exists()
    registry.approve = AsyncMock(return_value=True)
    compared = await comparison(registry, plan)
    assert compared['baseline_counts']['pass'] == compared['proposed_counts']['pass'] == 9
    registry.approve = AsyncMock(return_value=False)
    assert 'error' in await registry.execute('runtime_review', decision(compared))
    assert not (ops.root / 'reviews').exists()
    assert ops.effective_steps() == 20


async def test_exact_review_roundtrip_leaves_activation_to_direct_controls(tmp_path):
    registry, ops, _ = setup(tmp_path)
    plan = await proposal(registry)
    compared = await comparison(registry, plan)
    changed = decision(compared)
    changed['review'] = {**changed['review'], 'effective_max_steps': 99}
    assert 'error' in await registry.execute('runtime_review', changed)
    typed_change = decision(compared)
    typed_change['review'] = {**typed_change['review'], 'eligible_for_review': 1}
    assert 'error' in await registry.execute('runtime_review', typed_change)
    reviewed = await registry.execute('runtime_review', decision(compared))
    assert reviewed['approved'] is True and ops.effective_steps() == 20
    saved = (await registry.execute('runtime_inspect', {}))['reviews'][0]
    assert saved['review_id'] == reviewed['review_id'] and saved['compatible'] is True
    with pytest.raises(OperationsError, match='Pause'):
        ops.activate(plan['candidate_id'], reviewed['review_id'])
    ops.pause()
    assert ops.activate(plan['candidate_id'], reviewed['review_id'])['effective_max_steps'] == 2
    assert ops.inspect()['paused'] is True
    ops.resume()
    assert ops.inspect()['paused'] is False


async def test_failed_or_unknown_or_unrelated_evidence_cannot_approve(tmp_path):
    registry, ops, config = setup(tmp_path)
    bad = await comparison(registry, await proposal(registry, 1))
    assert bad['eligible_for_review'] is False
    assert 'error' in await registry.execute('runtime_review', decision(bad))
    assert (await registry.execute('runtime_review', decision(bad, False)))['approved'] is False
    other = await proposal(registry, 3)
    unrelated = {**decision(bad), 'candidate_id': other['candidate_id']}
    assert 'error' in await registry.execute('runtime_review', unrelated)
    good = await comparison(registry, await proposal(registry, 2))
    pair = ops._artifact('evaluations', good['comparison_id'])
    pair['proposed']['cases'][0]['status'] = 'unknown'
    unknown_id = ops._store('evaluations', pair)
    summary = RuntimeControls(config, tmp_path).comparison(good['candidate_id'], unknown_id)
    assert summary['eligible_for_review'] is False
    assert 'error' in await registry.execute('runtime_review', {'candidate_id': good['candidate_id'], 'comparison_id': unknown_id, 'review': summary, 'decision': 'approve'})
    assert ops.effective_steps() == 20


async def test_changed_code_and_corrupt_inventory_do_not_become_valid_reviews(tmp_path, monkeypatch):
    from atrm import local_ops
    registry, ops, _ = setup(tmp_path)
    plan = await proposal(registry)
    monkeypatch.setattr(local_ops, 'code_identity', lambda: 'changed-source')
    assert 'error' in await comparison(registry, plan)
    result = await registry.execute('runtime_inspect', {})
    assert result['candidates'][0]['compatible'] is False
    assert 'changed' in result['candidates'][0]['reason']
    assert not (ops.root / 'evaluations').exists()
    (ops.root / 'candidates' / (plan['candidate_id'] + '.json')).write_text('{}')
    result = await registry.execute('runtime_inspect', {})
    assert result['candidates'][0]['compatible'] is False
    assert 'hash mismatch' in result['candidates'][0]['reason']
