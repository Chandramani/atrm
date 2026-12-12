"""ATRM over the AG-UI protocol, for a web interface.

One endpoint, POST /agent, takes an AG-UI run request and streams back AG-UI events: text, tool
calls and their results, sub-agents, and state. An action that needs approval ends the run with an
interrupt; the next request on the same thread carries the answer and the task carries on.

The server listens on this machine only. Every request must carry the token that was issued when
the server started and is given only to the page it serves, so another site open in the browser
cannot drive the agent.
"""

import asyncio
import copy
import hmac
import json
import re
import secrets
import time
import uuid
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from ag_ui.core import (
    Interrupt,
    MessagesSnapshotEvent,
    RunAgentInput,
    RunErrorEvent,
    RunFinishedEvent,
    RunFinishedInterruptOutcome,
    RunFinishedSuccessOutcome,
    RunStartedEvent,
    StateSnapshotEvent,
    SubagentFinishedEvent,
    SubagentFinishedSuccessOutcome,
    SubagentStartedEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
    TokenUsage,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
)
from ag_ui.encoder import EventEncoder
from starlette.applications import Starlette
from starlette.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    Response,
    StreamingResponse,
)
from starlette.routing import Route

from . import auth, cli, providers, settings, skills
from .mcp import MCPConnections
from .paths import config_path as default_config_path
from .paths import state_dir
from .safety import ActionLog
from .tools import Registry

WEB = Path(__file__).parent / "web"
# The page may load nothing from anywhere but this server. An answer or a drawn interface that
# names an outside image or address cannot make the browser fetch it, which would otherwise be a
# way to carry data out without anyone clicking anything.
CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
       "connect-src 'self'; font-src 'self' data:; frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'")
APPROVAL_SCHEMA = {"type": "object", "required": ["approved"],
                   "properties": {"approved": {"type": "boolean"}, "always": {"type": "boolean"}}}


class Thread:
    """One conversation in the web interface: its live session, the task in progress, and any
    approval that is waiting for an answer."""

    def __init__(self, thread_id, live_factory):
        self.thread_id = thread_id
        self.name = "ui-" + (re.sub(r"[^a-zA-Z0-9_-]", "", thread_id)[:40] or "session")
        self.live_factory = live_factory
        self.stack = AsyncExitStack()
        self.live = None
        self.queue = asyncio.Queue()
        self.task = None
        self.waiting = {}  # interrupt id -> the future the paused action is waiting on
        self.tools = {}  # tool call id -> what the interface should know about its result
        self.usage = {}
        self.delegations = {}  # sub-agent number -> the delegate call that started it
        self.step_message = None  # the message id that tool calls in the current step attach to

    async def open(self):
        if self.live is None:
            self.live = await self.stack.enter_async_context(
                self.live_factory(self.name, self.approve, self.observe))
        return self.live

    def busy(self):
        return bool(self.task and not self.task.done()) or bool(self.waiting)

    async def reload(self):
        """Open the session again with the current settings. Its history is on disk, so the
        conversation carries on. Does nothing while a task is running."""
        if self.busy():
            return False
        await self.stack.aclose()
        self.stack, self.live = AsyncExitStack(), None
        await self.open()
        return True

    async def close(self):
        if self.task and not self.task.done():
            self.task.cancel()
        for future in self.waiting.values():
            future.cancel()
        await self.stack.aclose()

    # ----------------------------------------------------- what the agent tells us

    def emit(self, event):
        self.queue.put_nowait(("event", event))

    def observe(self, event):
        """Turn one thing the agent did into the AG-UI events that describe it."""
        sub = f"{self.thread_id}-sub-{event['subagent']}" if event.get("subagent") else None
        kind = event["type"]
        if kind == "text":
            if not event["text"].strip() or sub:
                return  # a sub-agent's reply is shown on its own card, as the result of the delegate call
            message = str(uuid.uuid4())
            self.step_message = None if event.get("final") else message
            self.emit(TextMessageStartEvent(message_id=message, role="assistant"))
            self.emit(TextMessageContentEvent(message_id=message, delta=event["text"]))
            self.emit(TextMessageEndEvent(message_id=message))
        elif kind == "tool_start":
            if event.get("subagent"):  # known from the start, so the interface can show whose step it is
                self.tools[event["id"]] = {"note": "", "outside": False, "failed": False, "subagent": event["subagent"]}
                # The card of the delegate call says what its sub-agent is doing right now.
                progress = self.tools.get(self.delegations.get(event["subagent"]), {}).get("progress")
                if progress:
                    target = next((str(v) for v in event["input"].values() if isinstance(v, str)), "")
                    progress.update(steps=progress["steps"] + 1, tool=event["name"], target=cli.brief(target, 60))
                self.emit(StateSnapshotEvent(snapshot=self.state()))
            self.emit(ToolCallStartEvent(tool_call_id=event["id"], tool_call_name=event["name"],
                                         parent_message_id=None if sub else self.step_message, subagent_run_id=sub))
            self.emit(ToolCallArgsEvent(tool_call_id=event["id"], subagent_run_id=sub,
                                        delta=json.dumps(event["input"], ensure_ascii=False)))
            self.emit(ToolCallEndEvent(tool_call_id=event["id"], subagent_run_id=sub))
        elif kind == "tool_end":
            self.tools[event["id"]] = {"note": event.get("note") or "", "outside": bool(event.get("outside")),
                                       "failed": bool(event.get("failed")), "subagent": event.get("subagent")}
            self.emit(ToolCallResultEvent(message_id=str(uuid.uuid4()), tool_call_id=event["id"], role="tool",
                                          content=event["content"], subagent_run_id=sub))
            self.emit(StateSnapshotEvent(snapshot=self.state()))
        elif kind == "subagent_start":
            if event.get("call_id"):
                self.delegations[event["number"]] = event["call_id"]
                self.tools[event["call_id"]] = {"note": "", "outside": False, "failed": False, "subagent": None,
                                                "progress": {"number": event["number"], "steps": 0, "tool": "", "target": ""}}
                self.emit(StateSnapshotEvent(snapshot=self.state()))
            self.emit(SubagentStartedEvent(subagent_run_id=f"{self.thread_id}-sub-{event['number']}",
                                           name=f"Sub-agent {event['number']}", description=event["task"][:500],
                                           parent_tool_call_id=event.get("call_id")))
        elif kind == "subagent_end":
            self.emit(SubagentFinishedEvent(subagent_run_id=f"{self.thread_id}-sub-{event['number']}",
                                            outcome=SubagentFinishedSuccessOutcome(type="success")))

    async def approve(self, name, arguments, reason=""):
        """Pause on an action that needs a person: end the run with an interrupt and wait."""
        from .agent import CURRENT_CALL

        # The pause is not tied to the tool call in the protocol's own fields. A client that sees a
        # "tool_call" interrupt takes the person's answer to be that call's result and then ignores
        # the real one, so a refused action would be drawn as if it had run.
        interrupt = Interrupt(
            id=str(uuid.uuid4()), reason="approval",
            message=f"ATRM wants to run {name}.", response_schema=APPROVAL_SCHEMA,
            metadata={"tool": name, "tool_call_id": CURRENT_CALL.get(), "arguments": arguments,
                      "reasons": reason.splitlines()})
        future = asyncio.get_running_loop().create_future()
        self.waiting[interrupt.id] = future
        self.queue.put_nowait(("interrupt", interrupt))
        try:
            return await future
        finally:
            self.waiting.pop(interrupt.id, None)

    def state(self):
        """What the bar above the conversation shows: the session's safety state, its tools and what it has used."""
        live, taint = self.live, self.live.taint
        return {"session": self.name, "engine": live.config.get("engine", "api"), "model": live.config["model"],
                "outside_content": taint.source, "private_data": taint.private,
                "tools": copy.deepcopy(self.tools), "usage": dict(self.usage)}

    # ------------------------------------------------------------ running a task

    def start(self, task, skill=None):
        if self.task and not self.task.done():
            raise RuntimeError("ATRM is still working on the previous message in this conversation.")
        while not self.queue.empty():  # what a stopped run left behind, with nobody listening
            self.queue.get_nowait()
        self.task = asyncio.create_task(self._run(task, skill))

    async def stop(self):
        """Stop the task in progress: the model call, the tool or the sub-agents it is waiting on,
        and any approval it is waiting for. Steps already finished stay saved. Returns whether
        there was anything to stop."""
        if not self.busy():
            return False
        for future in self.waiting.values():
            future.cancel()
        self.waiting.clear()
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)  # wait until it has really ended
        self.queue.put_nowait(("stopped", None))
        return True

    async def _run(self, task, skill):
        try:
            result = await self.live.ask(task, skill)
            used = result.usage
            cost = used.cost(self.live.pricing)
            self.usage = {"engine": self.live.config.get("engine", "api"),
                          "accounting": "subscription usage; no API bill" if self.live.config.get("engine", "api") != "api" else "API token estimate",
                          "usage_complete": getattr(self.live.agent, "usage_complete", True),
                          "steps": result.steps, "searches": used.searches,
                          "input_tokens": used.input_tokens + used.cache_read_tokens + used.cache_write_tokens + used.side_input_tokens,
                          "cached_tokens": used.cache_read_tokens, "output_tokens": used.output_tokens + used.side_output_tokens,
                          "cost": round(cost, 4) if cost is not None else None, "status": result.status}
            budget = getattr(self.live, "budget", None)
            if budget is not None:  # read-only: what this task's request budget used and has left
                summary = budget.summary()
                self.usage["budget"] = {key: summary[key] for key in
                                        ("budget_id", "state", "stop_reason", "used", "limits", "remaining", "note")}
            self.queue.put_nowait(("finished", result))
        except cli.MODEL_ERRORS as error:
            self.queue.put_nowait(("error", cli.explain(error)))
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - reported to the interface, not raised into the server
            self.queue.put_nowait(("error", f"{type(error).__name__}: {error}"))

    def resume(self, entries):
        """Deliver the person's answers to the actions that were waiting for them."""
        answered = {entry.interrupt_id: entry for entry in entries}
        if set(answered) != set(self.waiting):
            raise RuntimeError("That approval is no longer waiting. It may have expired when the server restarted.")
        for interrupt_id, entry in answered.items():
            payload = entry.payload if isinstance(entry.payload, dict) else {}
            approved = entry.status == "resolved" and payload.get("approved") is True
            self.waiting[interrupt_id].set_result("always" if approved and payload.get("always") else approved)

    async def stream(self, run_id, encoder):
        """The events of one run, ending when the task finishes, fails, or needs an approval."""
        finished = False
        try:
            yield encoder.encode(RunStartedEvent(thread_id=self.thread_id, run_id=run_id))
            yield encoder.encode(StateSnapshotEvent(snapshot=self.state()))
            while True:
                kind, payload = await self.queue.get()
                if kind == "event":
                    yield encoder.encode(payload)
                    continue
                finished = True
                if kind == "interrupt":
                    yield encoder.encode(RunFinishedEvent(
                        thread_id=self.thread_id, run_id=run_id,
                        outcome=RunFinishedInterruptOutcome(type="interrupt", interrupts=[payload])))
                elif kind == "finished":
                    yield encoder.encode(StateSnapshotEvent(snapshot=self.state()))
                    used = payload.usage
                    yield encoder.encode(RunFinishedEvent(
                        thread_id=self.thread_id, run_id=run_id, outcome=RunFinishedSuccessOutcome(type="success"),
                        result={"status": payload.status, "steps": payload.steps},
                        usage=[TokenUsage(provider=self.live.config.get("provider", "anthropic"), model=self.live.config["model"],
                                          input_tokens=used.input_tokens, output_tokens=used.output_tokens,
                                          cached_input_tokens=used.cache_read_tokens,
                                          cache_write_input_tokens=used.cache_write_tokens)]))
                elif kind == "stopped":
                    yield encoder.encode(StateSnapshotEvent(snapshot=self.state()))
                    yield encoder.encode(RunFinishedEvent(thread_id=self.thread_id, run_id=run_id, result={"status": "stopped"},
                                                          outcome=RunFinishedSuccessOutcome(type="success")))
                else:
                    yield encoder.encode(RunErrorEvent(message=payload))
                return
        finally:
            if not finished and self.task and not self.task.done():
                self.task.cancel()  # the page went away mid-task; finished steps are already saved


def as_shown(history, thread_id, pending=None):
    """A saved conversation as the messages a chat shows: what was asked, what was said, each tool
    call with its result. Thinking is left out, and so is the bookkeeping around summaries.

    `pending` maps the id of a call that has no result yet to what the run journal knows about it.
    A call it does not cover is shown as having an unknown outcome, never as not run."""
    from .run_journal import UNKNOWN

    pending = pending or {}
    shown, answered = [], set()
    for message in history:
        if message["role"] == "user" and isinstance(message["content"], list):
            answered.update(block.get("tool_use_id") for block in message["content"] if block.get("type") == "tool_result")
    for index, message in enumerate(history):
        content, base = message["content"], f"{thread_id}-{index}"
        if isinstance(content, str):
            if content.startswith("Continue the task you were given:") or content == "Understood. I will continue from that summary.":
                continue
            if content.startswith("Summary of our earlier conversation"):
                shown.append({"id": base, "role": "assistant", "content": "*Earlier messages were summarised to save space.*\n\n"
                              + content.split("\n\n", 1)[-1]})
            else:
                shown.append({"id": base, "role": message["role"], "content": content})
            continue
        if message["role"] == "assistant":
            text = "\n".join(block["text"] for block in content if block.get("type") == "text")
            calls = [block for block in content if block.get("type") == "tool_use"]
            entry = {"id": base, "role": "assistant", "content": text}
            if calls:
                entry["tool_calls"] = [{"id": call["id"], "type": "function", "function": {
                    "name": call["name"], "arguments": json.dumps(call["input"], ensure_ascii=False)}} for call in calls]
            if text or calls:
                shown.append(entry)
            for call in calls:  # a call that never got a result was interrupted
                if call["id"] not in answered:
                    shown.append({"id": f"{base}-{call['id']}", "role": "tool", "tool_call_id": call["id"],
                                  "content": pending.get(call["id"], json.dumps({"error": UNKNOWN}))})
        else:
            for number, block in enumerate(content):
                if block.get("type") == "tool_result":
                    result = block.get("content")
                    shown.append({"id": f"{base}-{number}", "role": "tool", "tool_call_id": block["tool_use_id"],
                                  "content": result if isinstance(result, str) else json.dumps(result)})
    return shown


def shown_result(content):
    """A recovered result as the chat shows it: a stored result unchanged, an outcome note as an error."""
    from .run_journal import NOT_RUN, UNKNOWN

    if not isinstance(content, str):
        return json.dumps(content)
    return json.dumps({"error": content}) if content == NOT_RUN or content.startswith(UNKNOWN) else content


def title_of(history):
    """A conversation's name in the list: the first thing that was asked."""
    for message in history:
        content = message["content"]
        if message["role"] == "user" and isinstance(content, str) and not content.startswith(
                ("Summary of our earlier conversation", "Continue the task you were given:")):
            return cli.brief(content, 70)
    return "Conversation"


def task_from(run_input):
    """The text of the newest user message in a run request."""
    for message in reversed(run_input.messages):
        if message.role == "user":
            content = message.content
            if isinstance(content, str):
                return content.strip()
            return " ".join(getattr(part, "text", "") for part in content).strip()
    return ""


def create_app(config, base, token=None, dev_origin=None, live_factory=None, max_threads=8, config_path=None,
               open_browser=None):
    """The web application. `live_factory(name, approve, observe)` opens a session; the default
    builds a real one, and tests pass their own."""
    token = token or secrets.token_urlsafe(24)
    threads = {}
    config_path = Path(config_path or default_config_path(base))

    def default_factory(name, approve, observe):
        return cli.open_session(config, base, name, approve, attended=True, observe=observe, present=True)

    live_factory = live_factory or default_factory

    def allowed(request):
        """Only the page this server handed its token to may talk to it."""
        origin = request.headers.get("origin")
        own = {f"http://{request.headers.get('host', '')}"} | ({dev_origin} if dev_origin else set())
        if origin and origin not in own:
            return False
        return hmac.compare_digest(request.headers.get("x-atrm-token", ""), token)

    def cors(response, request):
        if dev_origin and request.headers.get("origin") == dev_origin:
            response.headers["access-control-allow-origin"] = dev_origin
            response.headers["access-control-allow-headers"] = "content-type, accept, x-atrm-token"
            response.headers["access-control-allow-methods"] = "GET, POST, PATCH, DELETE, OPTIONS"
        return response

    async def thread_for(thread_id):
        if thread_id not in threads:
            while len(threads) >= max_threads:  # the oldest idle conversation makes room
                idle = next((k for k, t in threads.items() if not (t.task and not t.task.done())), None)
                if idle is None:
                    raise RuntimeError("Too many conversations are running. Wait for one to finish.")
                await threads.pop(idle).close()
            threads[thread_id] = Thread(thread_id, live_factory)
        await threads[thread_id].open()
        return threads[thread_id]

    async def agent(request):
        if request.method == "OPTIONS":
            return cors(Response(status_code=204), request)
        if not allowed(request):
            return JSONResponse({"error": "This request did not come from ATRM's own page."}, status_code=403)
        run_input = RunAgentInput.model_validate(await request.json())
        encoder = EventEncoder(accept=request.headers.get("accept"))

        async def failed(message):
            yield encoder.encode(RunStartedEvent(thread_id=run_input.thread_id, run_id=run_input.run_id))
            yield encoder.encode(RunErrorEvent(message=message))

        try:
            thread = await thread_for(run_input.thread_id)
            if run_input.resume:
                thread.resume(run_input.resume)
            elif thread.waiting:
                raise RuntimeError("An action is waiting for your approval. Answer it before sending a new message.")
            else:
                task = task_from(run_input)
                if not task:
                    raise RuntimeError("There was no message to act on.")
                props = run_input.forwarded_props if isinstance(run_input.forwarded_props, dict) else {}
                skill = props.get("skill") or None
                if skill and skill not in thread.live.skills:
                    raise RuntimeError(f"Unknown skill: {skill}.")
                thread.start(task, skill)
            body = thread.stream(run_input.run_id, encoder)
        except cli.UserError as error:
            body = failed(str(error))
        except Exception as error:  # noqa: BLE001 - shown in the chat
            body = failed(str(error) or type(error).__name__)
        return cors(StreamingResponse(body, media_type=encoder.get_content_type(),
                                      headers={"cache-control": "no-store"}), request)

    sessions = state_dir(base) / "sessions"

    def session_file(thread_id):
        return sessions / f"ui-{re.sub(r'[^a-zA-Z0-9_-]', '', thread_id)[:40] or 'session'}.json"

    # Names and pins the user gave their conversations, kept beside the sessions and not in them.
    labels_file = state_dir(base) / "conversations.json"
    try:
        labels = json.loads(labels_file.read_text()) if labels_file.exists() else {}
    except ValueError:
        labels = {}
    if not isinstance(labels, dict):
        labels = {}

    def save_labels():
        labels_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        labels_file.write_text(json.dumps(labels, ensure_ascii=False, indent=1))
        labels_file.chmod(0o600)

    async def connect(request):
        """Replay a saved conversation to a page that has just opened it."""
        if request.method == "OPTIONS":
            return cors(Response(status_code=204), request)
        if not allowed(request):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        run_input = RunAgentInput.model_validate(await request.json())
        encoder = EventEncoder(accept=request.headers.get("accept"))
        thread_id = run_input.thread_id
        thread = threads.get(thread_id)
        if thread and thread.waiting:
            # The page that was showing an approval has gone, so the paused action is abandoned.
            # Its call is left without a result, which is recorded as interrupted.
            if thread.task:
                thread.task.cancel()
            thread.waiting.clear()
            thread.queue = asyncio.Queue()
        path = session_file(thread_id)
        history, _ = cli.load_session(path)
        pending = {}
        if history and (state_dir(base) / "run-journal.sqlite").exists():
            # Read-only: what the journal knows about calls left without a result.
            blocks, _ = cli.open_journal(base, path.stem, lock=False).outcomes(history)
            pending = {b["tool_use_id"]: shown_result(b["content"]) for b in blocks}

        async def replay():
            yield encoder.encode(RunStartedEvent(thread_id=thread_id, run_id=run_input.run_id))
            if history:
                yield encoder.encode(MessagesSnapshotEvent(messages=as_shown(history, thread_id, pending)))
            yield encoder.encode(StateSnapshotEvent(snapshot={
                "session": path.stem, "model": config["model"], "outside_content": cli.session_taint(path),
                "private_data": bool(history), "tools": thread.tools if thread else {},
                "usage": thread.usage if thread else {}}))
            yield encoder.encode(RunFinishedEvent(thread_id=thread_id, run_id=run_input.run_id,
                                                  outcome=RunFinishedSuccessOutcome(type="success")))

        return cors(StreamingResponse(replay(), media_type=encoder.get_content_type(),
                                      headers={"cache-control": "no-store"}), request)

    async def conversations(request):
        """The saved web conversations, newest first."""
        if request.method == "OPTIONS":
            return cors(Response(status_code=204), request)
        if not allowed(request):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        found = []
        for path in sessions.glob("ui-*.json") if sessions.is_dir() else []:
            if "." in path.stem:  # an archived transcript, kept beside the session it came from
                continue
            history, _ = cli.load_session(path)
            asked = sum(1 for m in history if m["role"] == "user" and isinstance(m["content"], str))
            if history:
                label = labels.get(path.stem[3:], {})
                found.append({"thread": path.stem[3:], "title": label.get("title") or title_of(history),
                              "pinned": bool(label.get("pinned")), "updated": path.stat().st_mtime,
                              "messages": asked, "outside_content": bool(cli.session_taint(path))})
        return cors(JSONResponse({"conversations": sorted(found, key=lambda c: -c["updated"])[:100]}), request)

    async def stop(request):
        """Stop the task a conversation is working on. The work on this machine ends, not just the page's view of it."""
        if request.method == "OPTIONS":
            return cors(Response(status_code=204), request)
        if not allowed(request):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        thread = threads.get(request.path_params["thread"])
        return cors(JSONResponse({"stopped": bool(thread) and await thread.stop()}), request)

    async def relabel(request):
        """Rename a conversation, or pin it to the top of the list."""
        if not allowed(request):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        thread_id = session_file(request.path_params["thread"]).stem[3:]
        if not session_file(thread_id).exists():
            return cors(JSONResponse({"error": "There is no such conversation."}, status_code=404), request)
        try:
            given = await request.json()
        except ValueError:
            given = None
        if not isinstance(given, dict):
            return cors(JSONResponse({"error": "Send the new title or whether it is pinned."}, status_code=400), request)
        label = dict(labels.get(thread_id, {}))
        if "title" in given:  # an empty title goes back to the first thing that was asked
            label["title"] = " ".join(str(given["title"]).split())[:120]
        if "pinned" in given:
            label["pinned"] = bool(given["pinned"])
        label = {key: value for key, value in label.items() if value}
        labels.pop(thread_id, None)
        if label:
            labels[thread_id] = label
        save_labels()
        return cors(JSONResponse({"thread": thread_id, **label}), request)

    async def forget(request):
        """Delete a conversation: its transcript, archives, scratchpad and quarantined originals."""
        import shutil

        if request.method == "OPTIONS":
            return cors(Response(status_code=204), request)
        if request.method == "PATCH":
            return await relabel(request)
        if not allowed(request):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        thread_id = request.path_params["thread"]
        path = session_file(thread_id)
        thread = threads.get(thread_id)
        if thread and thread.busy():
            return cors(JSONResponse({"error": "That conversation is in the middle of a task."}, status_code=400), request)
        if thread:
            await threads.pop(thread_id).close()
        removed = False
        for item in sessions.glob(f"{path.stem}*.json") if sessions.is_dir() else []:
            if item.stem == path.stem or item.stem.startswith(path.stem + "."):
                item.unlink()
                removed = True
        for folder in ("scratch", "quarantine"):
            shutil.rmtree(state_dir(base) / folder / path.stem, ignore_errors=True)
        if (state_dir(base) / "run-journal.sqlite").exists():
            cli.open_journal(base, path.stem, lock=False).forget()
        if labels.pop(path.stem[3:], None) is not None:
            save_labels()
        return cors(JSONResponse({"removed": removed}), request)

    def attention():
        """What the sidebar flags: interrupted calls waiting to be checked, and paused admissions."""
        found = {"unresolved_calls": 0, "paused": False}
        try:
            if (state_dir(base) / "run-journal.sqlite").exists():
                found["unresolved_calls"] = len(cli.open_journal(base, "", lock=False).status())
            if (state_dir(base) / "operations.json").exists():
                from .local_ops import LocalOperations
                ops = LocalOperations(state_dir(base) / "operations.json", config.get("max_steps", 20))
                found["paused"] = bool(ops.inspect().get("paused"))
        except Exception:  # noqa: BLE001 - a flag in the sidebar must never break the page
            pass
        return found

    async def info(request):
        """What the details drawer shows about the setup: tools, skills, memory and recent actions."""
        if request.method == "OPTIONS":
            return cors(Response(status_code=204), request)
        if not allowed(request):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        thread = threads.get(request.query_params.get("thread", ""))
        data = {"model": config["model"], "workspace": str(base / config.get("workspace", "workspace")),
                "actions": ActionLog(state_dir(base) / "actions.log").recent(15)[::-1]}
        if thread and thread.live:
            live = thread.live
            data["session"] = thread.name
            data["skills"] = [{"name": name, "description": skill["description"]} for name, skill in live.skills.items()]
            data["tools"] = [{"name": t.name, "asks": t.requires_approval and t.name not in live.registry.auto_approve,
                              "outside": t.untrusted, "sends": t.network} for t in live.registry.tools.values()]
            data["memory"] = [m for m in (live.store.active() if live.store else []) if m["kind"] != "episode"]
            data["google"] = live.google_services
            connections = getattr(live, "connections", None)
            data["mcp"] = {"connected": sorted(connections.connected) if connections else [],
                           "failed": dict(connections.failed) if connections else {}}
        data["connections"] = listed(thread)
        data["google_status"] = google_status()
        data["attention"] = attention()
        return cors(JSONResponse(data), request)

    async def workspace_feature(request):
        if request.method == "OPTIONS":
            return cors(Response(status_code=204), request)
        if not allowed(request):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        from .google import GoogleError
        from .local_ops import OperationsError
        from .web_features import dispatch

        try:
            if int(request.headers.get("content-length", "0")) > 100000:
                raise ValueError("Request exceeds 100 KB")
            raw = await request.body()
            if len(raw) > 100000:
                raise ValueError("Request exceeds 100 KB")
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError("Expected an object")
            result = await dispatch(request.path_params["area"], body, config, base)
            return cors(JSONResponse(result), request)
        except (ValueError, LookupError, OSError, GoogleError, OperationsError, cli.UserError) as error:
            return cors(JSONResponse({"error": str(error)}, status_code=400), request)

    async def body_of(request):
        raw = await request.body()
        if len(raw) > 100000:
            raise cli.UserError("Request exceeds 100 KB")
        body = json.loads(raw or b"{}")
        if not isinstance(body, dict):
            raise cli.UserError("Expected an object")
        return body

    def checked(handler):
        """A JSON endpoint for the page: its token is required, and a mistake is a 400 with the reason."""
        async def wrapped(request):
            if request.method == "OPTIONS":
                return cors(Response(status_code=204), request)
            if not allowed(request):
                return JSONResponse({"error": "forbidden"}, status_code=403)
            try:
                return cors(JSONResponse(await handler(request)), request)
            except (ValueError, LookupError, cli.UserError, RuntimeError) as error:
                return cors(JSONResponse({"error": str(error) or type(error).__name__}, status_code=400), request)
            except cli.MODEL_ERRORS as error:
                return cors(JSONResponse({"error": cli.explain(error)}, status_code=400), request)
        return wrapped

    @checked
    async def doctor(request):
        """The setup check, as `atrm doctor` runs it. `live` also makes one small model call."""
        body = await body_of(request)
        rows = await cli.checkup(config, base, config_path.name if config_path else "atrm.toml",
                                 live=body.get("live") is True)
        return {"checks": rows, "problems": sum(row["state"] == "fail" for row in rows)}

    @checked
    async def context(request):
        """What would be sent for a message in this conversation, without calling the model."""
        body = await body_of(request)
        task = body.get("task") if isinstance(body.get("task"), str) else ""
        thread = await thread_for(request.query_params.get("thread") or "preview")
        if thread.busy():
            raise cli.UserError("ATRM is working in this conversation. Preview it when the task has finished.")
        live = thread.live
        skill = body.get("skill") or None
        if skill and skill not in live.skills:
            raise cli.UserError(f"Unknown skill: {skill}.")
        scope = live.registry.scope
        try:
            report = cli.context_report(live.agent, task or "(no message yet)", skill, live.registry)
        finally:
            live.registry.scope = scope
        return {**report, "history_tokens": live.context_tokens, "history_messages": len(live.messages),
                "compact_at": live.compact_at}

    @checked
    async def compact(request):
        """Summarise this conversation's history to save space. The full transcript is kept on disk."""
        thread = threads.get(request.path_params["thread"])
        if thread is None:
            if not session_file(request.path_params["thread"]).exists():
                raise cli.UserError("This conversation has no history to summarise yet.")
            thread = await thread_for(request.path_params["thread"])
        if thread.busy():
            raise cli.UserError("ATRM is working in this conversation. Summarise it when the task has finished.")
        live = await thread.open()
        if len(live.messages) < 4:
            raise cli.UserError("This conversation is too short to need a summary.")
        label = labels.setdefault(thread.name[3:], {})
        if not label.get("title"):  # the list names a conversation by its first message, which the summary replaces
            label["title"] = title_of(live.messages)
            save_labels()
        thread.task = asyncio.create_task(live.summarise())  # counts as busy, so no message starts meanwhile
        before, after = await thread.task
        return {"before": before, "after": after}

    @checked
    async def actions(request):
        """The record of actions that changed or sent something, newest first."""
        try:
            count = min(max(int(request.query_params.get("count", "100")), 1), 1000)
        except ValueError:
            count = 100
        return {"actions": ActionLog(state_dir(base) / "actions.log").recent(count)[::-1]}

    # ------------------------------------------------------------ MCP connections

    def listed(thread=None):
        """Every MCP server in the settings, with how it stands in this conversation."""
        live = getattr(thread, "live", None)
        connections = getattr(live, "connections", None)
        return [settings.describe(name, block, getattr(connections, "connected", None), getattr(connections, "failed", None))
                for name, block in config.get("mcp_servers", {}).items()]

    async def probe(name, block, interactive=False):
        """Try a connection and say what it offers. `interactive` allows a browser sign-in."""
        registry = Registry(None)
        attempt = MCPConnections({name: block}, registry, base, connect_timeout=330 if interactive else 20,
                                 warn=lambda message: None, interactive=interactive,
                                 token_store=config.get("token_store", "keychain"))
        async with attempt:
            if name in attempt.failed:
                return {"ok": False, "reason": attempt.failed[name], "tools": []}
            return {"ok": True, "reason": "", "tools": [
                {"name": local.split("__", 1)[1], "description": (registry.tools[local].description or "")[:240]}
                for local in attempt.connected[name]]}

    async def apply_settings():
        """Read the settings again and reopen every idle conversation with them."""
        fresh, _ = cli.load_config(config_path)
        config.clear()
        config.update(fresh)
        waiting = [thread.name for thread in threads.values() if not await thread.reload()]
        return waiting

    def guarded(handler):
        async def wrapped(request):
            if request.method == "OPTIONS":
                return cors(Response(status_code=204), request)
            if not allowed(request):
                return JSONResponse({"error": "forbidden"}, status_code=403)
            try:
                return cors(await handler(request), request)
            except (settings.SettingsError, cli.UserError, skills.SkillError) as error:
                return cors(JSONResponse({"error": str(error)}, status_code=400), request)
        return wrapped

    @guarded
    async def runtime_settings(request):
        import tomlkit

        from .local_ops import atomic

        defaults = {"max_steps": 20, "max_tokens": 16000, "memory": True,
                    "present_results": True, "require_local_revisions": False}
        # More that the page may change. None of these decides what runs without asking.
        numbers = {"compact_at_tokens": (150000, 1000, 2000000), "memory_budget_tokens": (1500, 0, 100000),
                   "offload_chars": (8000, 500, 1000000), "max_tools": (40, 1, 500),
                   "web_research_max_searches": (3, 1, 20), "subagent_max_steps": (10, 1, 100),
                   "max_subagents": (8, 1, 50)}
        switches = {"record_episodes": True, "web_research": True, "subagents": True}
        extra = {**{key: value[0] for key, value in numbers.items()}, **switches}
        # The rules for approvals and outside content are shown, and changed only in the settings file.
        fixed = {"auto_approve_tools": [], "allow_after_untrusted": [], "max_actions_after_untrusted": 0,
                 "untrusted_paths": [], "quarantine_outside_content": "auto", "egress_max_chars": 300}
        def snapshot():
            return {**{key: config.get(key, value) for key, value in {**defaults, **extra}.items()},
                    "subagent_model": config.get("subagent_model") or "",
                    "require_action_grants": config.get("google", {}).get("require_action_grants", False),
                    "budget": config.get("budget", {}),
                    "approval_rules": {key: config.get(key, value) for key, value in fixed.items()},
                    "settings_file": str(config_path) if config_path else ""}
        if request.method == "GET":
            return JSONResponse(snapshot())
        body = await request.json()
        if isinstance(body, dict):
            body = {key: value for key, value in body.items() if key not in ("approval_rules", "settings_file")}
        if not isinstance(body, dict) or set(body) - {*defaults, *extra, "subagent_model", "require_action_grants", "budget"}:
            raise settings.SettingsError("Unsupported runtime setting")
        values = {**snapshot(), **body}
        for key, high in (("max_steps", 100), ("max_tokens", 200000)):
            if type(values[key]) is not int or not 1 <= values[key] <= high:
                raise settings.SettingsError(f"{key} must be a whole number from 1 to {high}")
        for key, (_, low, high) in numbers.items():
            if type(values[key]) is not int or not low <= values[key] <= high:
                raise settings.SettingsError(f"{key} must be a whole number from {low:,} to {high:,}")
        for key in ("memory", "present_results", "require_local_revisions", "require_action_grants", *switches):
            if type(values[key]) is not bool:
                raise settings.SettingsError(f"{key} must be a boolean")
        if not isinstance(values["subagent_model"], str) or len(values["subagent_model"]) > 200:
            raise settings.SettingsError("subagent_model must be a model name, or empty to use the main model")
        if not isinstance(values["budget"], dict):
            raise settings.SettingsError("Request budget must be an object")
        try:
            cli.budget_policy({"budget": values["budget"]})
        except cli.UserError as error:
            raise settings.SettingsError(str(error)) from None
        if config.get("engine", "api") != "api" and cli.budget_policy({"budget": values["budget"]}) is not None:
            raise settings.SettingsError("API request budgets are unavailable with native engines; subscription limits still apply")
        if values["require_action_grants"] and not config.get("google"):
            raise settings.SettingsError("Configure Google before enabling exact Google action grants")
        document = tomlkit.parse(config_path.read_text())
        for key in defaults:
            document[key] = values[key]
        for key, default in extra.items():  # written only once it is set, so the file stays short
            if key in document or values[key] != default:
                document[key] = values[key]
        if values["subagent_model"].strip():
            document["subagent_model"] = values["subagent_model"].strip()
        elif "subagent_model" in document:
            del document["subagent_model"]
        document["budget"] = values["budget"]
        if "google" in document:
            document["google"]["require_action_grants"] = values["require_action_grants"]
        atomic(config_path, tomlkit.dumps(document).encode())
        waiting = await apply_settings()
        return JSONResponse({**snapshot(), "waiting_sessions": waiting})

    def prepared(body):
        """The settings block for what the interface sent, with any typed token made available."""
        import os

        name = body.get("name", "")
        existing = config.get("mcp_servers", {}).get(name, {})
        given = dict(body.get("settings") or {})
        given["keep_token"] = bool(existing.get("headers"))  # an empty token box keeps the saved one
        block, token = settings.clean(name, given)
        if token:
            os.environ[token[0]] = token[1]
        return name, block, token

    @guarded
    async def connections(request):
        thread = threads.get(request.query_params.get("thread", ""))
        if request.method == "GET":
            return JSONResponse({"connections": listed(thread)})
        name, block, token = prepared(await request.json())
        if token:
            settings.set_secret(base / ".env", *token)
        settings.save_server(config_path, name, block)
        busy = await apply_settings()
        return JSONResponse({"connections": listed(thread), "busy": busy})

    @guarded
    async def test_connection(request):
        name, block, _ = prepared(await request.json())
        return JSONResponse(await probe(name, block))

    @guarded
    async def sign_in(request):
        name = request.path_params["name"]
        block = config.get("mcp_servers", {}).get(name)
        if block is None or block.get("auth") != "oauth":
            raise settings.SettingsError(f"{name} is not a saved connection that signs in through the browser.")
        result = await probe(name, block, interactive=True)
        if result["ok"]:
            await apply_settings()
        return JSONResponse(result)

    @guarded
    async def remove_connection(request):
        name = request.path_params["name"]
        if not settings.remove_server(config_path, name):
            raise settings.SettingsError(f"There is no connection called {name}.")
        busy = await apply_settings()
        return JSONResponse({"connections": listed(threads.get(request.query_params.get("thread", ""))), "busy": busy})

    # ----------------------------------------------------------------------- model

    async def model_status():
        from .local_engines import LOCAL, status

        # Each local engine's install and sign-in state, checked without using any of its quota.
        local = await asyncio.gather(*(status(name, config) for name in LOCAL))
        chosen = providers.provider_of(config)
        return {"engine": config.get("engine", "api"), "local_engines": dict(zip(LOCAL, local, strict=True)),
                "provider": chosen, "model": config["model"], "priced": cli.prices(config) is not None,
                "prices_are_for": (config.get("pricing") or {}).get("for_model") if cli.prices(config) is None else None,
                "providers": [{"id": name, "name": entry["name"], "key": entry["key"],
                               "has_key": providers.has_key({"provider": name})}
                              for name, entry in providers.PROVIDERS.items()]}

    @guarded
    async def model(request):
        """Which provider and model he runs on (GET), or a change of them (POST). A key typed in
        the page goes to the private .env file and is never sent back."""
        import os

        if request.method == "GET":
            return JSONResponse(await model_status())
        given = await request.json()
        from .local_engines import ENGINES, status

        engine = given.get("engine", "api")
        if engine not in ENGINES:
            raise settings.SettingsError(f"Choose one of: {', '.join(ENGINES)}.")
        if engine != "api" and not str(given.get("model", "")).strip():
            given["model"] = ENGINES[engine]["default_model"]
        chosen, name = given.get("provider"), " ".join(str(given.get("model", "")).split())
        if chosen not in providers.PROVIDERS:
            raise settings.SettingsError(f"Choose one of: {', '.join(providers.PROVIDERS)}.")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}", name):
            raise settings.SettingsError("Enter the model's name as the provider writes it, for example claude-sonnet-5-5.")
        entry = providers.PROVIDERS[chosen]
        key = str(given.get("api_key") or "").strip()
        if key and (len(key) > 400 or not re.fullmatch(r"[\x21-\x7e]+", key)):
            raise settings.SettingsError("That does not look like an API key.")
        if engine != "api" and key:
            raise settings.SettingsError(f"{ENGINES[engine]['name']} uses its own sign-in, not an API key.")
        if engine != "api":
            native = await status(engine, config)
            if not native["installed"] or not native["signed_in"]:
                raise settings.SettingsError(native["message"])
            if cli.budget_policy(config) is not None:
                raise settings.SettingsError("Turn off the request budget first: it meters API requests and cannot "
                                             f"meter {ENGINES[engine]['name']}'s. Your plan's own limits apply.")
        if engine == "api" and not key and not providers.has_key({"provider": chosen}) and not (chosen == "openai" and config.get("base_url")):
            raise settings.SettingsError(f"There is no {entry['name']} API key yet. Paste one here, or add {entry['key']} to the .env file.")
        if any(thread.busy() for thread in threads.values()):
            raise settings.SettingsError("A conversation is in the middle of a task. Change the model when it has finished.")
        if key:
            settings.set_secret(base / ".env", entry["key"], key)
            os.environ[entry["key"]] = key
        settings.save_model(config_path, chosen, name, engine=engine)
        await apply_settings()
        return JSONResponse(await model_status())

    # ---------------------------------------------------------------------- skills

    def skills_folder():
        return base / config.get("skills_dir", "skills")

    def skill_list():
        try:
            found = skills.load_skills(skills_folder())
        except (ValueError, KeyError, TypeError) as error:  # a file edited by hand into something unreadable
            raise settings.SettingsError(f"A skill file could not be read: {error}") from None
        built_in = skills.load_skills()
        return [{"name": name, "description": skill["description"], "instructions": skill["instructions"].strip(),
                 "tools": skill["tools"] or [], "builtin": skill["builtin"], "replaces_builtin": not skill["builtin"] and name in built_in}
                for name, skill in sorted(found.items())]

    @guarded
    async def skill_set(request):
        """The skills he can follow (GET), or one of your own added or changed (POST)."""
        if request.method == "POST":
            name, text = skills.clean_skill(await request.json())
            skills.save_skill(skills_folder(), name, text)
            await apply_settings()
        return JSONResponse({"skills": skill_list()})

    @guarded
    async def skill_remove(request):
        if not skills.remove_skill(skills_folder(), request.path_params["name"]):
            raise settings.SettingsError("That is not one of your own skills. Built-in skills cannot be deleted, only replaced.")
        await apply_settings()
        return JSONResponse({"skills": skill_list()})

    # ---------------------------------------------------------------------- Google

    def google_status():
        """How the Google connection stands: not set up, set up but signed out, or connected."""
        section = config.get("google")
        if not section:
            return {"state": "not_set_up", "services": [], "reason": ""}
        try:
            client = cli.google_client(config, base)
        except cli.UserError as error:
            return {"state": "not_set_up", "services": [], "reason": str(error)}
        try:
            wanted = section.get("services", list(settings.GOOGLE_SERVICES))
            services = [name for name in client.services() if name in wanted]
        except (auth.LoginRequired, ValueError, KeyError) as error:  # such as a token that can do more than read
            return {"state": "signed_out", "services": [], "reason": str(error)}
        return {"state": "connected" if services else "signed_out", "services": services, "reason": "",
                "write_services": client.writable(), "configured_writes": section.get("write_services", [])}

    signing_in = asyncio.Lock()

    @guarded
    async def google(request):
        """Save the OAuth client (POST), or disconnect (DELETE): access is revoked and the tokens removed."""
        if request.method == "GET":
            return JSONResponse(google_status())
        if request.method == "DELETE":
            client = cli.google_client(config, base)
            if client is not None:
                try:
                    await client.logout()
                finally:
                    await client.http.aclose()
            busy = await apply_settings()
            return JSONResponse({**google_status(), "busy": busy})
        client, services = settings.clean_google(await request.json())
        settings.save_google(config_path, client, services)
        busy = await apply_settings()
        return JSONResponse({**google_status(), "busy": busy})

    @guarded
    async def google_permissions(request):
        settings.save_google_writes(config_path, (await request.json()).get("write_services", []))
        busy = await apply_settings()
        return JSONResponse({**google_status(), "busy": busy})

    @guarded
    async def google_sign_in(request):
        """Sign in through the browser on this machine, asking only for the configured read and write permissions."""
        from .auth import DEFAULT_PORT, LoginRequired
        from .google import wanted_scopes

        client = cli.google_client(config, base)
        if client is None:
            raise settings.SettingsError("Add the Google OAuth client first.")
        if signing_in.locked():
            raise settings.SettingsError("A Google sign-in is already open in your browser. Finish it there.")
        section = config["google"]
        try:
            async with signing_in:
                await client.login(wanted_scopes(section), int(section.get("oauth_port", DEFAULT_PORT)),
                                   open_browser=open_browser, say=lambda text: None)
        except (LoginRequired, TimeoutError, OSError) as error:
            raise settings.SettingsError(f"Could not sign in to Google: {error}") from None
        finally:
            await client.http.aclose()
        busy = await apply_settings()
        return JSONResponse({**google_status(), "busy": busy})

    async def page(request):
        index = WEB / "index.html"
        if not index.exists():
            return HTMLResponse("<h1>ATRM</h1><p>The web interface has not been built. "
                                "Run <code>npm install &amp;&amp; npm run build</code> in the <code>web</code> folder.</p>",
                                status_code=503)
        return HTMLResponse(index.read_text().replace("__ATRM_TOKEN__", token),
                            headers={"cache-control": "no-store", "content-security-policy": CSP,
                                     "referrer-policy": "no-referrer", "x-content-type-options": "nosniff"})

    async def asset(request):
        target = (WEB / "assets" / request.path_params["path"]).resolve()
        if not target.is_relative_to((WEB / "assets").resolve()) or not target.is_file():
            return Response(status_code=404)
        return FileResponse(target)

    @asynccontextmanager
    async def lifespan(app):
        yield
        for thread in list(threads.values()):  # close every session's connections on the way out
            await thread.close()

    app = Starlette(routes=[Route("/agent", agent, methods=["POST", "OPTIONS"]),
                            Route("/agent/connect", connect, methods=["POST", "OPTIONS"]),
                            Route("/api/conversations", conversations, methods=["GET", "OPTIONS"]),
                            Route("/api/conversations/{thread}/stop", stop, methods=["POST", "OPTIONS"]),
                            Route("/api/conversations/{thread}/compact", compact, methods=["POST", "OPTIONS"]),
                            Route("/api/conversations/{thread}", forget, methods=["DELETE", "PATCH", "OPTIONS"]),
                            Route("/api/workspace/{area}", workspace_feature, methods=["POST", "OPTIONS"]),
                            Route("/api/info", info, methods=["GET", "OPTIONS"]),
                            Route("/api/doctor", doctor, methods=["POST", "OPTIONS"]),
                            Route("/api/context", context, methods=["POST", "OPTIONS"]),
                            Route("/api/actions", actions, methods=["GET", "OPTIONS"]),
                            Route("/api/runtime-settings", runtime_settings, methods=["GET", "POST", "OPTIONS"]),
                            Route("/api/model", model, methods=["GET", "POST", "OPTIONS"]),
                            Route("/api/skills", skill_set, methods=["GET", "POST", "OPTIONS"]),
                            Route("/api/skills/{name}", skill_remove, methods=["DELETE", "OPTIONS"]),
                            Route("/api/google", google, methods=["GET", "POST", "DELETE", "OPTIONS"]),
                            Route("/api/google/login", google_sign_in, methods=["POST", "OPTIONS"]),
                            Route("/api/google/permissions", google_permissions, methods=["POST", "OPTIONS"]),
                            Route("/api/connections", connections, methods=["GET", "POST", "OPTIONS"]),
                            Route("/api/connections/test", test_connection, methods=["POST", "OPTIONS"]),
                            Route("/api/connections/{name}/login", sign_in, methods=["POST", "OPTIONS"]),
                            Route("/api/connections/{name}", remove_connection, methods=["DELETE", "OPTIONS"]),
                            Route("/assets/{path:path}", asset), Route("/", page)],
                    lifespan=lifespan)
    app.state.token, app.state.threads, app.state.started = token, threads, time.time()
    return app


async def serve(config, base, port=8765, open_browser=True, dev=False, config_path=None):
    """Run the web interface on this machine until interrupted."""
    import uvicorn

    dev_origin = "http://localhost:5173" if dev else None
    app = create_app(config, base, dev_origin=dev_origin, config_path=config_path)
    address = f"http://127.0.0.1:{port}"
    print(f"ATRM is at {address}  (Ctrl-C to stop)")
    if dev:
        print(f"Development: run `npm run dev` in web/ with VITE_ATRM_TOKEN={app.state.token}")
    elif open_browser:
        import webbrowser

        asyncio.get_running_loop().call_later(0.8, webbrowser.open, address)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    await server.serve()
    return 0
