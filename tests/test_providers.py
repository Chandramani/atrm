import json

import httpx2
import pytest
from test_cli import anton, project  # noqa: F401 - project is a fixture

from son_of_anton import cli, providers
from son_of_anton.agent import Agent
from son_of_anton.providers import (
    ModelError,
    OpenAIClient,
    from_chat,
    to_chat_messages,
    to_chat_tools,
    to_response_items,
)
from son_of_anton.tools import Registry, local_tools


def chat(content=None, calls=(), finish="stop", tokens=(100, 20), cached=0):
    message = {"role": "assistant", "content": content}
    if calls:
        message["tool_calls"] = [{"id": i, "type": "function", "function": {"name": n, "arguments": a if isinstance(a, str) else json.dumps(a)}}
                                 for i, n, a in calls]
    return {"choices": [{"message": message, "finish_reason": "tool_calls" if calls else finish}],
            "usage": {"prompt_tokens": tokens[0], "completion_tokens": tokens[1], "prompt_tokens_details": {"cached_tokens": cached}}}


def reply(text=None, calls=(), tokens=(100, 20), cached=0, incomplete=None):
    """A Responses API reply: reasoning, then tool calls or a message."""
    output = [{"type": "reasoning", "id": "rs1", "summary": []}]
    output += [{"type": "function_call", "id": f"fc_{i}", "call_id": i, "name": n, "arguments": json.dumps(a)} for i, n, a in calls]
    if text:
        output.append({"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text, "annotations": []}]})
    return {"output": output, "status": "incomplete" if incomplete else "completed", "incomplete_details": {"reason": incomplete} if incomplete else None,
            "usage": {"input_tokens": tokens[0], "output_tokens": tokens[1], "input_tokens_details": {"cached_tokens": cached}}}


class FakeOpenAI:
    """OpenAI's API, answering from a script and recording what it was sent."""

    def __init__(self, *replies):
        self.replies, self.requests = list(replies), []

    def __call__(self, request):
        body = json.loads(request.content)
        self.requests.append((request.url.path, request.headers.get("authorization"), body))
        answer = self.replies.pop(0)
        return httpx2.Response(answer[0], json=answer[1]) if isinstance(answer, tuple) else httpx2.Response(200, json=answer)


def client_for(fake, **options):
    async def no_wait(seconds):
        return None
    return OpenAIClient(api_key="sk-test", http=httpx2.AsyncClient(transport=httpx2.MockTransport(fake)), pause=no_wait, **options)


def test_a_conversation_in_anthropics_shape_becomes_chat_messages():
    history = [
        {"role": "user", "content": "When is the call?"},
        {"role": "assistant", "content": [{"type": "thinking", "thinking": "hm", "signature": "x"}, {"type": "text", "text": "Checking."},
                                          {"type": "tool_use", "id": "c1", "name": "search_files", "input": {"query": "call"}},
                                          {"type": "tool_use", "id": "c2", "name": "list_files", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "notes: Thursday 3pm"},
                                     {"type": "tool_result", "tool_use_id": "c2", "content": [{"type": "text", "text": "notes/"}], "is_error": True}]},
        {"role": "assistant", "content": [{"type": "text", "text": "Thursday at 3pm."}]},
    ]
    assert to_chat_messages("Be brief.", history) == [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": "When is the call?"},
        {"role": "assistant", "content": "Checking.", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "search_files", "arguments": '{"query": "call"}'}},
            {"id": "c2", "type": "function", "function": {"name": "list_files", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "notes: Thursday 3pm"},
        {"role": "tool", "tool_call_id": "c2", "content": "notes/"},
        {"role": "assistant", "content": "Thursday at 3pm."},
    ]
    schema = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}
    assert to_chat_tools([{"name": "read_file", "description": "Read", "input_schema": schema}, {"type": "web_search_20250305", "name": "web_search"}]) == [
        {"type": "function", "function": {"name": "read_file", "description": "Read", "parameters": schema}}]


def test_a_reply_comes_back_in_anthropics_shape():
    got = from_chat(chat("Looking.", [("c1", "read_file", {"path": "a.md"}), ("c2", "read_file", "{not json")], tokens=(1000, 50), cached=600))
    assert got.stop_reason == "tool_use" and [b.type for b in got.content] == ["text", "tool_use", "tool_use"]
    assert got.content[1].model_dump() == {"type": "tool_use", "id": "c1", "name": "read_file", "input": {"path": "a.md"}}
    assert got.content[2].input == {"invalid_arguments": "{not json"}            # the tool's schema check tells the model
    assert (got.usage.input_tokens, got.usage.cache_read_input_tokens, got.usage.output_tokens) == (400, 600, 50)
    assert from_chat(chat("Done.")).stop_reason == "end_turn"
    assert from_chat(chat("Cut", finish="length")).stop_reason == "max_tokens"
    assert from_chat(chat(None, finish="content_filter")).stop_reason == "refusal"


async def test_the_agent_loop_runs_on_openai_with_tools_approvals_and_usage(tmp_path):
    (tmp_path / "notes.md").write_text("Renewal call with Northwind on Thursday at 3pm.")
    fake = FakeOpenAI(reply(None, [("c1", "read_file", {"path": "notes.md"})], tokens=(900, 30)),
                      reply("The call is Thursday at 3pm.", tokens=(1000, 20), cached=800))
    registry = Registry(None)
    local_tools(registry, tmp_path)
    async with client_for(fake) as client:
        run = await Agent(client, "gpt-test", registry, {}, max_tokens=5000).run("When is the renewal call?")
    assert run.status == "done" and run.answer == "The call is Thursday at 3pm." and run.steps == 2
    assert (run.usage.input_tokens, run.usage.cache_read_tokens, run.usage.output_tokens) == (900 + 200, 800, 50)
    (path, key, first), (_, _, second) = fake.requests
    # OpenAI's own models take tool calls over the Responses API, and nothing is stored on its side.
    assert path == "/v1/responses" and key == "Bearer sk-test"
    assert first["model"] == "gpt-test" and first["max_output_tokens"] == 5000 and first["store"] is False and "cache_control" not in first
    assert first["instructions"].startswith("You are") and first["input"] == [{"role": "user", "content": "When is the renewal call?"}]
    assert {tool["name"] for tool in first["tools"]} >= {"read_file", "search_files", "write_file"} and first["tools"][0]["type"] == "function"
    assert second["input"][1] == {"type": "function_call", "call_id": "c1", "name": "read_file", "arguments": '{"path": "notes.md"}'}
    assert second["input"][2]["type"] == "function_call_output" and second["input"][2]["call_id"] == "c1"
    assert "Thursday at 3pm" in second["input"][2]["output"]
    # The history is kept in one shape whatever the provider, so a session can change provider.
    assert run.messages[1]["content"][0] == {"type": "tool_use", "id": "c1", "name": "read_file", "input": {"path": "notes.md"}}


async def test_web_research_uses_openais_web_search_and_keeps_the_sources(tmp_path):
    answer = {"output": [
        {"type": "web_search_call", "id": "ws1", "status": "completed"}, {"type": "web_search_call", "id": "ws2", "status": "completed"},
        {"type": "message", "content": [{"type": "output_text", "text": "Whisper large-v3 was released in November 2023.", "annotations": [
            {"type": "url_citation", "url": "https://example.org/whisper", "title": "Whisper v3 notes"}]}]}],
        "usage": {"input_tokens": 9000, "output_tokens": 300, "input_tokens_details": {"cached_tokens": 0}}}
    fake = FakeOpenAI(answer)
    async with client_for(fake) as client:
        agent = Agent(client, "gpt-test", Registry(None), {})
        agent.enable_web_research(None, max_searches=3)
        found = await agent.registry.tools["web_research"].handler({"question": "When was Whisper large-v3 released?", "sites": ["example.org"]})
    assert found == {"answer": "Whisper large-v3 was released in November 2023.", "searches": 2,
                     "sources": [{"title": "Whisper v3 notes", "url": "https://example.org/whisper"}]}
    path, _, sent = fake.requests[0]
    assert path == "/v1/responses" and sent["input"] == "When was Whisper large-v3 released?" and sent["max_tool_calls"] == 3 and sent["store"] is False
    assert sent["tools"] == [{"type": "web_search", "filters": {"allowed_domains": ["example.org"]}}]
    assert sent["instructions"].startswith("You research one question on the web") and "messages" not in sent
    assert agent.usage.searches == 2 and agent.usage.input_tokens == 9000        # the same model, so priced as the main one


async def _one(answer):
    async with client_for(FakeOpenAI(answer)) as client:
        return await client.messages.create(model="m", max_tokens=10, messages=[{"role": "user", "content": "hi"}])


async def test_failures_are_retried_or_explained():
    busy = (503, {"error": {"message": "overloaded"}})
    fake = FakeOpenAI(busy, (429, {"error": {"code": "rate_limit_exceeded"}}), reply("ok"))
    async with client_for(fake) as client:
        got = await client.messages.create(model="m", max_tokens=10, messages=[{"role": "user", "content": "hi"}])
    assert got.content[0].text == "ok" and got.stop_reason == "end_turn" and len(fake.requests) == 3
    assert (await _one(reply("Cut", incomplete="max_output_tokens"))).stop_reason == "max_tokens"

    for bad, said in [((401, {"error": {"message": "bad key"}}), "the API key was rejected. Check OPENAI_API_KEY."),
                        ((404, {"error": {"code": "model_not_found"}}), "the model was not found"),
                        ((429, {"error": {"code": "insufficient_quota"}}), "out of credit"),
                        ((400, {"error": {"code": "context_length_exceeded"}}), "too long for this model"),
                        ((400, {"error": {"message": "Unsupported parameter"}}), "answered 400: Unsupported parameter")]:
        fake = FakeOpenAI(bad)
        async with client_for(fake) as client:
            with pytest.raises(ModelError, match=said):
                await client.messages.create(model="m", max_tokens=10, messages=[{"role": "user", "content": "hi"}])
        assert len(fake.requests) == 1                                           # nothing here is worth trying again


async def test_a_compatible_server_is_spoken_to_over_chat_completions_and_needs_no_key(tmp_path):
    (tmp_path / "notes.md").write_text("Renewal call on Thursday at 3pm.")
    fake = FakeOpenAI(chat("Checking.", [("c1", "read_file", {"path": "notes.md"})]), chat("Thursday at 3pm."))
    registry = Registry(None)
    local_tools(registry, tmp_path)
    client = OpenAIClient(api_key="", base_url="http://localhost:11434/v1/", http=httpx2.AsyncClient(transport=httpx2.MockTransport(fake)))
    async with client:
        run = await Agent(client, "llama", registry, {}, max_tokens=64).run("When is the call?")
    assert run.answer == "Thursday at 3pm."
    (path, key, first), (_, _, second) = fake.requests
    assert path == "/v1/chat/completions" and key is None and first["max_tokens"] == 64
    assert first["messages"][0]["role"] == "system" and first["tools"][0]["function"]["name"]
    assert second["messages"][-2]["tool_calls"][0]["id"] == "c1" and second["messages"][-1]["role"] == "tool"


def test_thinking_from_another_provider_is_left_out_of_what_openai_is_sent():
    history = [{"role": "user", "content": "hi"},
               {"role": "assistant", "content": [{"type": "thinking", "thinking": "hm", "signature": "x"}, {"type": "text", "text": "Hello."}]}]
    assert to_response_items(history) == [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "Hello."}]


def test_the_provider_is_chosen_in_the_settings(project, monkeypatch, capsys):  # noqa: F811
    toml = project / "anton.toml"
    toml.write_text('provider = "openai"\nmodel = "gpt-test"\n')
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert anton(monkeypatch, "run", "hi") == 1
    assert "No OpenAI API key found. Put OPENAI_API_KEY=your-key" in capsys.readouterr().err

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    fake = FakeOpenAI(reply("ready"), reply("Thursday at 3pm."), (401, {"error": {"message": "bad key"}}))
    real = providers.OpenAIClient
    monkeypatch.setattr(cli.providers, "OpenAIClient", lambda **options: real(http=httpx2.AsyncClient(transport=httpx2.MockTransport(fake)), **options))
    assert anton(monkeypatch, "doctor", "--live") == 0
    out = capsys.readouterr().out
    assert "found, for OpenAI" in out and "gpt-test answered 'ready'" in out
    assert anton(monkeypatch, "run", "When is the renewal call?", "--quiet") == 0
    assert capsys.readouterr().out.strip() == "Thursday at 3pm."
    assert fake.requests[1][2]["model"] == "gpt-test" and fake.requests[1][0] == "/v1/responses"
    assert anton(monkeypatch, "run", "again", "--quiet") == 1
    assert "the API key was rejected. Check OPENAI_API_KEY." in capsys.readouterr().err

    toml.write_text('provider = "gemini"\nmodel = "x"\n')
    assert anton(monkeypatch, "run", "hi") == 1
    assert "provider must be one of: anthropic, openai" in capsys.readouterr().err
