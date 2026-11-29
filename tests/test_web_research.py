import sys
from unittest.mock import AsyncMock

from conftest import call, fake_client, response, text
from test_cli import anton, project  # noqa: F401 - project is a fixture
from test_subagents import is_sub, last_results, scripted

from son_of_anton.agent import RESEARCH_SYSTEM, Agent
from son_of_anton.tools import Registry, local_tools

SEARCH = {"type": "server_tool_use", "id": "s1", "name": "web_search", "input": {"query": "whisper large v3 release"}}
RESULTS = {"type": "web_search_tool_result", "tool_use_id": "s1", "content": [
    {"type": "web_search_result", "url": "https://example.org/whisper", "title": "Whisper v3 notes", "encrypted_content": "x"},
    {"type": "web_search_result", "url": "https://news.example.com/asr", "title": "ASR roundup", "encrypted_content": "y"}]}
ANSWER = {"type": "text", "text": "Whisper large-v3 was released in November 2023.",
          "citations": [{"type": "web_search_result_location", "url": "https://example.org/whisper", "title": "Whisper v3 notes", "cited_text": "..."}]}


def is_research(kwargs):
    return kwargs["system"] == RESEARCH_SYSTEM


async def test_a_question_is_answered_by_a_call_that_has_web_search_and_nothing_else(tmp_path):
    registry = Registry(None)
    local_tools(registry, tmp_path)
    seen = []

    def answer(kwargs):
        if is_research(kwargs):
            seen.append(kwargs)
            if len(seen) == 1:
                return response([text("Searching. "), SEARCH], "pause_turn", tokens=(300, 20))
            return response([RESULTS, ANSWER], tokens=(900, 60))
        if not last_results(kwargs):
            return response([call("web_research", {"question": "When was Whisper large-v3 released?", "sites": ["https://Example.org/docs"]})],
                            "tool_use", tokens=(100, 10))
        return response([text("It was released in November 2023.")], tokens=(120, 10))

    agent = Agent(scripted(answer), "main-model", registry, {})
    agent.enable_web_research(model="small-model", max_searches=3)
    tool = registry.tools["web_research"]
    assert (tool.requires_approval, tool.untrusted, tool.private, tool.network) == (False, True, False, True)
    run = await agent.run("When was Whisper large-v3 released?")

    first, second = seen
    assert first["model"] == "small-model" and first["messages"][0] == {"role": "user", "content": "When was Whisper large-v3 released?"}
    assert first["tools"] == [{"type": "web_search_20250305", "name": "web_search", "max_uses": 3, "allowed_domains": ["example.org"]}]
    assert second["messages"][1]["role"] == "assistant" and second["messages"][1]["content"][1]["type"] == "server_tool_use"
    recorded = run.messages[2]["content"][0]["content"]
    assert recorded.startswith('<untrusted id="') and 'source="web_research"' in recorded
    assert "Whisper large-v3 was released in November 2023." in recorded and "Searching." in recorded
    assert '"url": "https://example.org/whisper"' in recorded and '"url": "https://news.example.com/asr"' in recorded
    assert '"searches": 1' in recorded
    assert registry.taint.source == "web_research" and not registry.taint.private     # public pages, not the user's data
    # The researcher ran on another model, so its tokens are kept apart and priced as the small model's.
    assert (run.usage.input_tokens, run.usage.side_input_tokens, run.usage.side_output_tokens) == (100 + 120, 300 + 900, 20 + 60)
    prices = {"input": 2.0, "output": 10.0}
    run.usage.searches = 2
    assert abs(run.usage.cost(prices) - ((220 * 2.0 + 20 * 10.0 + 1200 * 0.10 + 80 * 0.50) / 1e6 + 2 * 0.01)) < 1e-9

    empty = Agent(fake_client(response([])), "m", Registry(None), {})
    empty.enable_web_research()
    assert await empty.registry.execute("web_research", {"question": "x"}) == {"error": "The web research returned no answer."}


async def test_the_question_is_reviewed_once_private_data_and_outside_content_are_in_play(tmp_path):
    approval = AsyncMock(return_value=False)
    registry = Registry(approval, egress_max_chars=300)
    local_tools(registry, tmp_path / "workspace")
    (tmp_path / "workspace/plan.md").write_text("Our floor price for Northwind is 42,000 dollars, never to be disclosed to them at all.")
    model = fake_client(repeat=response([ANSWER]))
    agent = Agent(model, "m", registry, {})
    agent.enable_web_research()
    history = []
    registry.history = lambda: history

    assert "answer" in await registry.execute("web_research", {"question": "Latest news about Northwind?"})
    approval.assert_not_awaited()                                   # nothing of the user's has been read yet
    await registry.execute("read_file", {"path": "plan.md"})
    refused = await registry.execute("web_research", {"question": "Northwind pricing benchmarks"})
    assert "web_research can send data to another system" in refused["error"] and approval.await_count == 1
    assert model.messages.create.await_count == 1                   # the refused question never left


def test_web_research_is_offered_by_default_and_can_be_switched_off(project, monkeypatch):  # noqa: F811
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)

    def answer(kwargs):
        if is_research(kwargs):
            return response([ANSWER])
        if is_sub(kwargs):
            return response([text("unused")])
        if not last_results(kwargs):
            return response([call("web_research", {"question": "When was Whisper large-v3 released?"})], "tool_use")
        return response([text("November 2023.")])

    model = scripted(answer)
    assert anton(monkeypatch, "run", "When was Whisper large-v3 released?", scripted=model) == 0
    sent = model.messages.create.await_args_list[0].kwargs
    assert "web_research" in {t["name"] for t in sent["tools"]} and "you have the web_research tool" in sent["system"]
    (project / "anton.toml").write_text('model = "m"\nweb_research = false\n')
    off = fake_client(response([text("ok")]))
    assert anton(monkeypatch, "run", "hi", "--new", scripted=off) == 0
    assert "web_research" not in {t["name"] for t in off.messages.create.await_args.kwargs["tools"]}


def test_searches_the_provider_billed_are_counted_and_priced():
    from types import SimpleNamespace

    from son_of_anton.agent import Usage

    used = Usage()
    used.add(SimpleNamespace(input_tokens=1000, output_tokens=100, server_tool_use=SimpleNamespace(web_search_requests=2)))
    total = Usage()
    total.absorb(used, side=True)
    assert (total.searches, total.input_tokens, total.side_input_tokens) == (2, 0, 1000)
    assert abs(total.cost({"input": 2.0, "output": 10.0, "web_search": 0.02}) - ((1000 * 0.10 + 100 * 0.50) / 1e6 + 0.04)) < 1e-9
