from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from son_of_anton.agent import Agent
from son_of_anton.tools import Registry, local_tools


class Block(dict):
    def model_dump(self, **kwargs):
        return dict(self)


def response(blocks, stop="end_turn"):
    return SimpleNamespace(content=[Block(b) for b in blocks], stop_reason=stop)


@pytest.mark.asyncio
async def test_model_action_result_and_final_answer(tmp_path):
    approval = AsyncMock(return_value=True)
    registry = Registry(approval)
    local_tools(registry, tmp_path)
    create = AsyncMock(
        side_effect=[
            response(
                [
                    {
                        "type": "tool_use",
                        "id": "t1",
                        "name": "write_file",
                        "input": {"path": "brief.md", "content": "Today's priorities"},
                    }
                ],
                "tool_use",
            ),
            response([{"type": "text", "text": "Saved brief.md"}]),
        ]
    )
    client = SimpleNamespace(messages=SimpleNamespace(create=create))
    answer, messages = await Agent(client, "test-model", registry, {}).run("Write a brief")
    assert answer == "Saved brief.md"
    assert (tmp_path / "brief.md").read_text() == "Today's priorities"
    assert messages[2]["content"][0]["tool_use_id"] == "t1"
    assert not messages[2]["content"][0]["is_error"]
    approval.assert_awaited_once()


@pytest.mark.asyncio
async def test_denied_write_has_no_side_effect(tmp_path):
    registry = Registry(AsyncMock(return_value=False))
    local_tools(registry, tmp_path)
    result = await registry.execute("write_file", {"path": "x", "content": "secret"})
    assert "denied" in result["error"]
    assert not (tmp_path / "x").exists()


@pytest.mark.asyncio
async def test_path_traversal_symlinks_and_hidden_files(tmp_path):
    workspace = tmp_path / "workspace"
    registry = Registry(AsyncMock(return_value=True))
    local_tools(registry, workspace)
    (tmp_path / "secret").write_text("secret")
    (workspace / "link").symlink_to(tmp_path / "secret")
    for path in ("../secret", str(tmp_path / "secret"), "link", ".env"):
        result = await registry.execute("read_file", {"path": path})
        assert "error" in result


@pytest.mark.asyncio
async def test_validation_precedes_approval(tmp_path):
    approval = AsyncMock(return_value=True)
    registry = Registry(approval)
    local_tools(registry, tmp_path)
    assert "error" in await registry.execute("write_file", {"path": "x"})
    approval.assert_not_awaited()
    assert "error" in await registry.execute("nonexistent", {})


@pytest.mark.asyncio
async def test_step_limit(tmp_path):
    registry = Registry(AsyncMock(return_value=True))
    local_tools(registry, tmp_path)
    client = SimpleNamespace(
        messages=SimpleNamespace(
            create=AsyncMock(
                return_value=response(
                    [{"type": "tool_use", "id": "t1", "name": "list_files", "input": {}}],
                    "tool_use",
                )
            )
        )
    )
    answer, messages = await Agent(client, "test", registry, {}, max_steps=2).run("Loop")
    assert "step limit" in answer
    assert client.messages.create.await_count == 2
    assert messages[-1]["content"][0]["type"] == "tool_result"


@pytest.mark.asyncio
async def test_truncated_response_not_claimed_complete():
    client = SimpleNamespace(
        messages=SimpleNamespace(
            create=AsyncMock(
                return_value=response([{"type": "text", "text": "Partial"}], "max_tokens")
            )
        )
    )
    with pytest.raises(RuntimeError, match="Incomplete"):
        await Agent(client, "test", Registry(None), {}).run("Task")
