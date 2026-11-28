from types import SimpleNamespace
from unittest.mock import AsyncMock


class Block(dict):
    """A response content block: attribute access like the SDK's, and model_dump for storage."""

    __getattr__ = dict.get

    def model_dump(self, **kwargs):
        return dict(self)


def response(blocks, stop="end_turn", tokens=(100, 20), cache_read=0, cache_write=0):
    usage = SimpleNamespace(input_tokens=tokens[0], output_tokens=tokens[1],
                            cache_read_input_tokens=cache_read, cache_creation_input_tokens=cache_write)
    return SimpleNamespace(content=[Block(b) for b in blocks], stop_reason=stop, usage=usage)


def text(value):
    return {"type": "text", "text": value}


def call(name, arguments, identifier="t1"):
    return {"type": "tool_use", "id": identifier, "name": name, "input": arguments}


def fake_client(*responses, repeat=None):
    create = AsyncMock(return_value=repeat) if repeat else AsyncMock(side_effect=list(responses))
    return SimpleNamespace(messages=SimpleNamespace(create=create))
