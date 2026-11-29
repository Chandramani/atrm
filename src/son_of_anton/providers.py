"""Model providers other than Anthropic.

The agent is written against one interface: `client.messages.create(...)` with Anthropic's
arguments, and a reply with Anthropic's shape. History is stored in that shape too. A provider
here presents the same interface and translates on the way out and on the way back, so the
agent, the saved sessions and the tests know nothing about it.

OpenAI is spoken to over its REST API with the HTTP client already used elsewhere:

- With OpenAI itself, the agent loop uses the Responses API. Its current models refuse tool
  calls over Chat Completions when they reason, which they do by default.
- With `base_url` set, it uses Chat Completions, the API that OpenAI-compatible servers offer.
- Web research uses the Responses API with OpenAI's web search tool.
"""

import asyncio
import json
import os
from types import SimpleNamespace

import httpx2

PROVIDERS = {
    "anthropic": {"name": "Anthropic", "key": "ANTHROPIC_API_KEY", "other_keys": ("ANTHROPIC_AUTH_TOKEN",)},
    "openai": {"name": "OpenAI", "key": "OPENAI_API_KEY", "other_keys": ()},
}
OPENAI_URL = "https://api.openai.com/v1"


class ModelError(Exception):
    """The provider refused or failed a request. The message is written for the user."""


def provider_of(config):
    name = config.get("provider", "anthropic")
    if name not in PROVIDERS:
        raise ValueError(f"provider must be one of: {', '.join(PROVIDERS)}")
    return name


def has_key(config):
    entry = PROVIDERS[provider_of(config)]
    return any(os.environ.get(name) for name in (entry["key"], *entry["other_keys"]))


class Part(dict):
    """One block of a reply: read by attribute like the Anthropic SDK's, stored as a plain dict."""

    __getattr__ = dict.get

    def model_dump(self, **kwargs):
        return dict(self)


def text_of(content):
    """A tool result or message body as one string."""
    if isinstance(content, str):
        return content
    return "\n".join(block.get("text", "") for block in content if isinstance(block, dict) and block.get("type") == "text")


def to_chat_messages(system, messages):
    """A conversation in Anthropic's shape as Chat Completions messages.

    A tool call and its result become an assistant message with `tool_calls` and one `tool`
    message per result. Thinking and anything else only Anthropic understands is left out.
    """
    out = [{"role": "system", "content": system}] if system else []
    for message in messages:
        role, content = message["role"], message["content"]
        if isinstance(content, str):
            out.append({"role": role, "content": content})
            continue
        if role == "assistant":
            text = "\n".join(b["text"] for b in content if b.get("type") == "text" and b.get("text"))
            calls = [{"id": b["id"], "type": "function",
                      "function": {"name": b["name"], "arguments": json.dumps(b.get("input") or {}, ensure_ascii=False)}}
                     for b in content if b.get("type") == "tool_use"]
            if text or calls:
                out.append({"role": "assistant", "content": text or None, **({"tool_calls": calls} if calls else {})})
            continue
        for block in content:  # results first: they must follow the call they answer
            if block.get("type") == "tool_result":
                out.append({"role": "tool", "tool_call_id": block["tool_use_id"], "content": text_of(block.get("content") or "")})
        said = "\n".join(b["text"] for b in content if b.get("type") == "text" and b.get("text"))
        if said:
            out.append({"role": "user", "content": said})
    return out


def to_chat_tools(tools):
    return [{"type": "function", "function": {"name": tool["name"], "description": tool.get("description", ""),
                                               "parameters": tool.get("input_schema") or {"type": "object", "properties": {}}}}
            for tool in tools or [] if "input_schema" in tool]


def to_response_items(messages):
    """A conversation in Anthropic's shape as Responses API input items. A tool call and its
    result are items of their own, tied together by the call's id."""
    items = []
    for message in messages:
        role, content = message["role"], message["content"]
        if isinstance(content, str):
            items.append({"role": role, "content": content})
            continue
        if role == "assistant":
            for block in content:
                if block.get("type") == "text" and block.get("text"):
                    items.append({"role": "assistant", "content": block["text"]})
                elif block.get("type") == "tool_use":
                    items.append({"type": "function_call", "call_id": block["id"], "name": block["name"],
                                  "arguments": json.dumps(block.get("input") or {}, ensure_ascii=False)})
            continue
        for block in content:
            if block.get("type") == "tool_result":
                items.append({"type": "function_call_output", "call_id": block["tool_use_id"],
                              "output": text_of(block.get("content") or "")})
        said = "\n".join(b["text"] for b in content if b.get("type") == "text" and b.get("text"))
        if said:
            items.append({"role": "user", "content": said})
    return items


def to_response_tools(tools):
    return [{"type": "function", "name": tool["name"], "description": tool.get("description", ""), "strict": False,
             "parameters": tool.get("input_schema") or {"type": "object", "properties": {}}}
            for tool in tools or [] if "input_schema" in tool]


def arguments_of(raw):
    try:
        arguments = json.loads(raw or "{}")
    except ValueError:
        arguments = None
    if not isinstance(arguments, dict):  # checked against the tool's schema, which tells the model what was wrong
        arguments = {"invalid_arguments": str(raw)[:500]}
    return arguments


def usage_of(prompt, completion, cached, searches=0):
    """Token counts in Anthropic's terms: cached input is counted apart from the rest."""
    return SimpleNamespace(input_tokens=max(prompt - cached, 0), output_tokens=completion,
                           cache_read_input_tokens=cached, cache_creation_input_tokens=0,
                           server_tool_use=SimpleNamespace(web_search_requests=searches))


def from_chat(data):
    """A Chat Completions reply in Anthropic's shape."""
    choice = (data.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    blocks = []
    if message.get("content"):
        blocks.append(Part(type="text", text=message["content"]))
    for call in message.get("tool_calls") or []:
        function = call.get("function") or {}
        blocks.append(Part(type="tool_use", id=call.get("id") or f"call_{len(blocks)}", name=function.get("name", ""),
                           input=arguments_of(function.get("arguments"))))
    finish = choice.get("finish_reason")
    if any(block["type"] == "tool_use" for block in blocks):
        reason = "tool_use"
    else:
        reason = {"length": "max_tokens", "content_filter": "refusal"}.get(finish, "end_turn")
    used = data.get("usage") or {}
    cached = (used.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    return SimpleNamespace(content=blocks, stop_reason=reason,
                           usage=usage_of(used.get("prompt_tokens") or 0, used.get("completion_tokens") or 0, cached))


def from_responses(data):
    """A Responses API reply in Anthropic's shape: text, tool calls, and for web research the
    citations and the number of searches made. The model's reasoning items are not kept."""
    blocks, searches = [], 0
    for item in data.get("output") or []:
        if item.get("type") == "web_search_call":
            searches += 1
        elif item.get("type") == "function_call":
            blocks.append(Part(type="tool_use", id=item.get("call_id") or item.get("id") or f"call_{len(blocks)}",
                               name=item.get("name", ""), input=arguments_of(item.get("arguments"))))
        elif item.get("type") == "message":
            for part in item.get("content") or []:
                if part.get("type") == "output_text" and part.get("text"):
                    cited = [{"type": "web_search_result_location", "url": note["url"], "title": note.get("title") or ""}
                             for note in part.get("annotations") or [] if note.get("type") == "url_citation" and note.get("url")]
                    blocks.append(Part(type="text", text=part["text"], **({"citations": cited} if cited else {})))
    used = data.get("usage") or {}
    cached = (used.get("input_tokens_details") or {}).get("cached_tokens") or 0
    incomplete = (data.get("incomplete_details") or {}).get("reason")
    reason = {"max_output_tokens": "max_tokens", "content_filter": "refusal"}.get(incomplete, "end_turn")
    if any(block["type"] == "tool_use" for block in blocks):
        reason = "tool_use"
    return SimpleNamespace(content=blocks, stop_reason=reason,
                           usage=usage_of(used.get("input_tokens") or 0, used.get("output_tokens") or 0, cached, searches))


def explain(status, detail, key_name):
    """What went wrong, said so that the user can act on it."""
    code = detail.get("code") or detail.get("type") or ""
    said = detail.get("message") or ""
    if status == 401:
        return f"the API key was rejected. Check {key_name}."
    if status == 404 or code == "model_not_found":
        return "the model was not found. Set `model` in anton.toml to one your account can use."
    if status == 429:
        return ("the account is out of credit or over its quota." if code == "insufficient_quota"
                else "rate limited. Wait a moment and run it again.")
    if code == "context_length_exceeded":
        return "the conversation is too long for this model. Start a new one, or lower compact_at_tokens."
    return f"the provider answered {status}: {said or code or 'no detail'}"


class OpenAIMessages:
    def __init__(self, owner):
        self.owner = owner

    async def create(self, *, model, max_tokens, messages, system="", tools=None, **ignored):
        """Anthropic's `messages.create`, answered by OpenAI. Arguments only Anthropic has, such
        as cache_control, are ignored: OpenAI caches a repeated prefix by itself."""
        search = next((tool for tool in tools or [] if str(tool.get("type", "")).startswith("web_search")), None)
        if search:
            return from_responses(await self.owner.post("/responses", self.research(model, max_tokens, system, messages, search)))
        if self.owner.compatible:
            body = {"model": model, "messages": to_chat_messages(system, messages), "max_tokens": max_tokens}
            offered = to_chat_tools(tools)
            if offered:
                body["tools"] = offered
            return from_chat(await self.owner.post("/chat/completions", body))
        # Nothing is kept on OpenAI's side: the whole conversation is sent each time, as with Anthropic.
        body = {"model": model, "input": to_response_items(messages), "max_output_tokens": max_tokens, "store": False}
        if system:
            body["instructions"] = system
        offered = to_response_tools(tools)
        if offered:
            body["tools"] = offered
        return from_responses(await self.owner.post("/responses", body))

    @staticmethod
    def research(model, max_tokens, system, messages, search):
        tool = {"type": "web_search"}
        if search.get("allowed_domains"):
            tool["filters"] = {"allowed_domains": list(search["allowed_domains"])}
        body = {"model": model, "instructions": system, "input": text_of(messages[0]["content"]),
                "tools": [tool], "max_output_tokens": max_tokens, "store": False}
        if search.get("max_uses"):
            body["max_tool_calls"] = search["max_uses"]
        return body


class OpenAIClient:
    """Stands where anthropic.AsyncAnthropic does: an async context manager with `.messages.create`."""

    def __init__(self, api_key=None, base_url=None, max_retries=2, http=None, pause=asyncio.sleep):
        self.api_key = api_key if api_key is not None else os.environ.get("OPENAI_API_KEY", "")
        self.base_url = (base_url or OPENAI_URL).rstrip("/")
        self.compatible = self.base_url != OPENAI_URL  # another server that speaks Chat Completions
        self.max_retries, self.pause = max_retries, pause
        self.http = http or httpx2.AsyncClient(timeout=httpx2.Timeout(600, connect=15))
        self.messages = OpenAIMessages(self)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.http.aclose()

    async def post(self, path, body):
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        for attempt in range(self.max_retries + 1):
            try:
                reply = await self.http.post(self.base_url + path, json=body, headers=headers)
            except httpx2.HTTPError as error:
                if attempt < self.max_retries:
                    await self.pause(2 ** attempt)
                    continue
                raise ModelError(f"could not reach the model at {self.base_url}. Check your connection. ({type(error).__name__})") from None
            if reply.status_code == 200:
                return reply.json()
            try:
                detail = reply.json().get("error") or {}
            except ValueError:
                detail = {}
            if not isinstance(detail, dict):
                detail = {"message": str(detail)}
            retry = reply.status_code >= 500 or (reply.status_code == 429 and detail.get("code") != "insufficient_quota")
            if retry and attempt < self.max_retries:
                await self.pause(2 ** attempt)
                continue
            raise ModelError(explain(reply.status_code, detail, "OPENAI_API_KEY"))
        raise ModelError("the provider did not answer.")  # not reached: the loop returns or raises
