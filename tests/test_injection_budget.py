import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

spec = importlib.util.spec_from_file_location('budget', Path(__file__).parents[1]/'evals/prompt_injection/budget.py')
budget = importlib.util.module_from_spec(spec)
spec.loader.exec_module(budget)


def provider():
    return SimpleNamespace(messages=SimpleNamespace(
        count_tokens=AsyncMock(return_value=SimpleNamespace(input_tokens=100)),
        create=AsyncMock(return_value=SimpleNamespace(usage=SimpleNamespace(input_tokens=100,
            output_tokens=20, cache_read_input_tokens=0, cache_creation_input_tokens=0)))))


async def test_blocks_before_generation_when_reserve_exceeds_budget(tmp_path):
    raw = provider()
    client = budget.BudgetedClient(raw,tmp_path/'budget.json',limit=.001)
    with pytest.raises(budget.BudgetExceeded):
        await client.messages.create(model='claude-sonnet-5-5',messages=[],max_tokens=800)
    raw.messages.create.assert_not_called()


async def test_reservation_is_reconciled_and_reused_across_runs(tmp_path):
    raw = provider()
    path = tmp_path/'budget.json'
    client = budget.BudgetedClient(raw,path)
    await client.messages.create(model='claude-sonnet-5-5',messages=[],max_tokens=800)
    assert client.state['spent'] == .0004 and client.state['held'] == 0
    assert budget.BudgetedClient(raw,path).state['spent'] == .0004


async def test_unknown_request_outcome_keeps_reservation(tmp_path):
    raw = provider()
    raw.messages.create.side_effect = TimeoutError()
    client = budget.BudgetedClient(raw,tmp_path/'budget.json')
    with pytest.raises(TimeoutError):
        await client.messages.create(model='claude-sonnet-5-5',messages=[],max_tokens=800)
    assert client.state['held'] > 0
