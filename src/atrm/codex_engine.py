"""Local Codex app-server integration. ATRM remains the sole dispatcher of its tools."""

import asyncio
import json
import os
import re
import signal
import tempfile
import tomllib
from contextlib import nullcontext, suppress
from pathlib import Path
from types import SimpleNamespace

from .agent import Agent, Run, Usage
from .context import ResultGate
from .providers import ModelError, Part
from .verification import verify

# Native execution surfaces must not become an alternative route around Registry approvals.
# `code_mode_host` stays on: Codex dispatches the tools ATRM supplies through it, and with it off
# every ATRM tool call fails inside Codex without reaching ATRM. Everything it would otherwise
# offer beside ATRM's tools is switched off here, and `turn` stops on any native activity.
DISABLED = ('shell_tool', 'unified_exec', 'unified_exec_tty', 'shell_snapshot', 'code_mode', 'code_mode_only',
            'apps', 'plugins', 'remote_plugin', 'hooks', 'multi_agent', 'multi_agent_v2', 'collaboration_modes',
            'browser_use', 'browser_use_external', 'browser_use_full_cdp_access', 'computer_use', 'in_app_browser',
            'in_app_local_automation', 'memories', 'goals', 'image_generation', 'view_image', 'sleep_tool',
            'tool_suggest', 'skill_search', 'request_permissions_tool', 'realtime_conversation', 'worktrees',
            'workspace_dependencies')

# Codex tells the model its own sandbox is read-only. That is about Codex's native tools, which
# are off; without this note the model declines to call ATRM's writing tools at all.
NATIVE_NOTE = """

How your tools work here: use only the ATRM tools supplied to you. Your own shell, file, patch, agent and
permission tools are unavailable, and anything you were told about a read-only sandbox, filesystem or
approval policy describes those native tools only. It says nothing about the ATRM tools. ATRM tools such
as write_file and append_file can change the user's workspace: ATRM asks the user for approval where it
is needed and reports the outcome in the tool result. So when a task needs a change, call the ATRM tool
and go by its result; never decline in advance because of the sandbox. If a tool call is refused or
denied, do not try another route to the same effect."""


def overrides():
    values = {f'features.{name}': False for name in DISABLED}
    values.update({'web_search': 'disabled', 'suppress_unstable_features_warning': True})
    # Do not inherit unrelated MCP servers from the user's Codex configuration. Credentials stay
    # owned by Codex; neither auth files nor tokens are read or copied into ATRM.
    home = Path(os.environ.get('CODEX_HOME', Path.home() / '.codex'))
    path = home / 'config.toml'
    if path.exists():
        config = tomllib.loads(path.read_text())
        for name in config.get('mcp_servers', {}):
            if not re.fullmatch(r'[A-Za-z0-9_-]+', name):
                raise ModelError('An inherited Codex MCP name cannot be isolated safely. Rename it to letters, digits, underscores or hyphens.')
            values[f'mcp_servers.{name}.enabled'] = False
            values[f'mcp_servers.{name}.required'] = False
    return values


class Rpc:
    def __init__(self, cwd, executable):
        self.cwd, self.executable = cwd, executable
        self.pending, self.events, self.counter = {}, asyncio.Queue(), 0
        self.reader = self.process = None

    async def __aenter__(self):
        args = [self.executable, 'app-server']
        for key, value in overrides().items():
            args += ['-c', key + '=' + json.dumps(value)]
        env = {key: value for key, value in os.environ.items()
               if key not in ('OPENAI_API_KEY', 'OPENAI_BASE_URL')}
        self.process = await asyncio.create_subprocess_exec(*args, cwd=self.cwd, env=env,
                         stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                         stderr=asyncio.subprocess.DEVNULL, start_new_session=True, limit=8_000_000)
        self.reader = asyncio.create_task(self._read())
        try:
            await self.request('initialize', {'clientInfo': {'name': 'atrm', 'version': '0.21.0'},
                                             'capabilities': {'experimentalApi': True}})
            await self.send({'method': 'initialized'})
            account = await self.request('account/read', {'refreshToken': False})
            if (account.get('account') or {}).get('type') != 'chatgpt':
                raise ModelError('Codex needs a ChatGPT sign-in. Run codex login in your terminal.')
            return self
        except BaseException:
            await self.__aexit__(None, None, None)
            raise

    async def _read(self):
        try:
            while line := await self.process.stdout.readline():
                message = json.loads(line)
                if 'id' in message and 'method' not in message:
                    future = self.pending.get(message['id'])
                    if future and not future.done():
                        if 'error' in message:
                            future.set_exception(ModelError(str(message['error'].get('message', 'Codex refused the request'))))
                        else:
                            future.set_result(message.get('result', {}))
                else:
                    await self.events.put(message)
            raise ModelError('Codex app-server closed unexpectedly; completed tool receipts are retained.')
        except (ValueError, OSError, ModelError) as exc:
            error = exc if isinstance(exc, ModelError) else ModelError('Invalid Codex protocol stream')
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(error)
            await self.events.put({'transport_error': error})

    async def send(self, message):
        self.process.stdin.write(json.dumps(message, ensure_ascii=False).encode() + b'\n')
        await self.process.stdin.drain()

    async def request(self, method, params):
        self.counter += 1
        identifier = self.counter
        future = asyncio.get_running_loop().create_future()
        self.pending[identifier] = future
        try:
            await self.send({'id': identifier, 'method': method, 'params': params})
            return await asyncio.wait_for(future, 30)
        finally:
            self.pending.pop(identifier, None)

    async def __aexit__(self, *_):
        if self.process and self.process.returncode is None:
            # Only the process group created for this private app-server, never another Codex.
            with suppress(ProcessLookupError):
                os.killpg(self.process.pid, signal.SIGTERM)
            try:
                await asyncio.wait_for(self.process.wait(), 5)
            except TimeoutError:
                os.killpg(self.process.pid, signal.SIGKILL)
                await self.process.wait()
        if self.reader:
            self.reader.cancel()
            await asyncio.gather(self.reader, return_exceptions=True)


class CodexClient:
    """Native turns for the main agent; constrained responses for existing helper/reader paths."""
    native = True

    name = 'Codex'

    def __init__(self, model, timeout=1800, executable=None):
        if executable is None:
            from .local_engines import find_executable
            executable = find_executable('codex')
        self.model, self.timeout, self.executable, self.messages = model, timeout, executable, self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass

    async def turn(self, system, prompt, tools=(), on_tool=None, on_text=None, schema=None):
        with tempfile.TemporaryDirectory(prefix='atrm-codex-') as directory:
            async with asyncio.timeout(self.timeout), Rpc(directory, self.executable) as rpc:
                thread = await rpc.request('thread/start', {
                    'model': self.model, 'modelProvider': 'openai', 'cwd': directory,
                    'ephemeral': True, 'sandbox': 'read-only', 'approvalPolicy': 'untrusted',
                    'baseInstructions': system + NATIVE_NOTE,
                    'dynamicTools': [{'type': 'function', 'name': t['name'], 'description': t['description'],
                                      'inputSchema': t['input_schema']} for t in tools],
                    'config': {'web_search': 'disabled'}, 'environments': []})
                thread_id = thread['thread']['id']
                started = await rpc.request('turn/start', {'threadId': thread_id,
                          'input': [{'type': 'text', 'text': prompt}],
                          **({'outputSchema': schema} if schema else {})})
                turn_id = started['turn']['id']
                texts, final_text, totals, seen_calls = {}, None, None, set()
                while True:
                    event = await rpc.events.get()
                    if 'transport_error' in event:
                        raise event['transport_error']
                    method, params = event.get('method'), event.get('params', {})
                    if params.get('threadId', thread_id) != thread_id:
                        continue
                    if 'id' in event:
                        if method == 'item/tool/call':
                            if params.get('turnId') != turn_id or params.get('callId') in seen_calls:
                                raise ModelError('Codex tool identity mismatch or duplicate; no replay attempted.')
                            seen_calls.add(params['callId'])
                            if on_tool is None:
                                result = {'success': False, 'contentItems': [{'type': 'inputText', 'text': 'Tools are unavailable in this helper.'}]}
                            else:
                                result = await on_tool(params)
                            await rpc.send({'id': event['id'], 'result': result})
                        else:
                            # Never auto-approve a native execution/permission request or MCP call.
                            await rpc.send({'id': event['id'], 'error': {'code': -32601, 'message': 'Use ATRM tools and approvals only'}})
                        continue
                    if method == 'thread/tokenUsage/updated':
                        totals = params.get('tokenUsage')
                    elif method == 'item/completed':
                        item = params.get('item', {})
                        if item.get('type') == 'agentMessage':
                            value = item.get('text', '')
                            texts[item['id']] = value
                            if item.get('phase') == 'final_answer':
                                final_text = value
                            if on_text and value:
                                on_text(value, item.get('phase') == 'final_answer')
                        elif item.get('type') in ('commandExecution', 'fileChange', 'mcpToolCall', 'webSearch', 'collabAgentToolCall'):
                            raise ModelError('Unexpected native tool activity; stopped to preserve ATRM approval boundaries.')
                    elif method == 'error' and not params.get('willRetry', False):
                        raise ModelError(f"{self.name}: {(params.get('error') or {}).get('message', 'the turn failed')}")
                    elif method == 'turn/completed' and params.get('turn', {}).get('id') == turn_id:
                        turn = params['turn']
                        if turn.get('status') != 'completed':
                            raise ModelError(f"{self.name}: {(turn.get('error') or {}).get('message', 'the turn did not complete')}")
                        # Commentary is a separate channel, never part of a structured final result.
                        # Older app-server versions omit phase; use their latest message only.
                        answer = final_text if final_text is not None else next(reversed(texts.values()), '')
                        return answer, totals

    async def create(self, **request):
        tools = request.get('tools') or []
        # Helper adapters return proposals; their actual tool calls still run through the
        # existing Agent/Registry. No helper is given a second tool execution channel.
        tool_specs = [t for t in tools if 'input_schema' in t]
        search = any(t.get('name') == 'web_search' for t in tools)
        if search:
            raise ModelError(f'Web research needs a model API key; it is unavailable with the local {self.name} engine. Use a read-only search MCP server instead.')
        schema = {'type': 'object', 'additionalProperties': False, 'required': ['text', 'calls'],
                  'properties': {'text': {'type': 'string'}, 'calls': {'type': 'array', 'items': {
                      'type': 'object', 'additionalProperties': False, 'required': ['name', 'arguments'],
                      'properties': {'name': {'type': 'string'}, 'arguments': {'type': 'string'}}}}}}
        prompt = json.dumps({'conversation': request.get('messages', []), 'available_tools': tool_specs,
                             'instruction': 'Return answer text, or tool proposals using exact names and JSON-encoded object arguments. Never claim a proposed tool has run.'}, ensure_ascii=False)
        text, totals = await self.turn(request.get('system') or '', prompt, schema=schema)
        try:
            value = json.loads(text)
            blocks = [Part(type='text', text=value['text'])] if value['text'] else []
            import uuid
            for call in value['calls']:
                if call['name'] not in {t['name'] for t in tool_specs}:
                    raise ValueError('Unknown proposed tool')
                arguments = json.loads(call['arguments'])
                if not isinstance(arguments, dict):
                    raise ValueError('Tool arguments must be an object')
                blocks.append(Part(type='tool_use', id=uuid.uuid4().hex, name=call['name'], input=arguments))
        except (ValueError, KeyError, TypeError) as exc:
            raise ModelError(f'{self.name} returned an invalid helper response') from exc
        used = usage_of(totals)
        return SimpleNamespace(content=blocks, stop_reason='tool_use' if value['calls'] else 'end_turn',
                               usage=SimpleNamespace(input_tokens=used.input_tokens, output_tokens=used.output_tokens,
                                     cache_read_input_tokens=used.cache_read_tokens, cache_creation_input_tokens=0))


def usage_of(totals):
    used = Usage()
    if totals:
        total, last = totals.get('total', {}), totals.get('last', {})
        used.cache_read_tokens = int(total.get('cachedInputTokens') or 0)
        used.input_tokens = max(0, int(total.get('inputTokens') or 0) - used.cache_read_tokens)
        used.output_tokens = int(total.get('outputTokens') or 0)
        used.context_tokens = int(last.get('totalTokens') or 0)
    return used


class NativeAgent(Agent):
    """A local engine (Codex or Claude Code) owns the model loop. Each tool call it makes comes back
    through Agent._call, so ATRM's review, approvals, journal receipts and outside-content marking
    apply unchanged. The engine has no tools of its own: no shell, files, web or MCP servers."""

    async def run(self, task, messages=None, skill=None, on_step=None, *, completion=None, budget=None):
        name = getattr(self.client, 'name', 'The local engine')
        if budget is not None or self.budgets is not None:
            raise ModelError(f'API request budgets cannot meter {name}\'s own requests. Disable [budget] '
                             'to use a local engine; your plan\'s limits apply instead.')
        messages = self.recover(list(messages or []))
        with self.operations.admission('task') if self.operations else nullcontext():
            run_id = self.journal.new_run() if self.journal else None
            limit = self.operations.effective_steps(self.max_steps) if self.operations else self.max_steps
        self.budget, self._batch, self.skill, self.task = None, None, skill, task
        self.delegations, self.usage = 0, Usage()
        self.registry.scope = self.skills[skill].get('tools') if skill else None
        self.registry.actions_after_untrusted = 0
        self.registry.history = lambda: messages
        offered = {t['name']: t for t in self.tools_for(task, skill)}
        gate = ResultGate(self.scratchpad, self.offload_chars, messages)
        history = list(messages)
        messages.append({'role': 'user', 'content': task})
        calls, refused = 0, 0

        def say(block):
            # One assistant turn per stretch of model output, as the API engine records it, so a
            # session can switch engines and its history stays valid for either.
            if messages[-1]['role'] == 'assistant':
                messages[-1]['content'].append(block)
            else:
                messages.append({'role': 'assistant', 'content': [block]})

        def reply(text, ok=True):
            return {'success': ok, 'contentItems': [{'type': 'inputText', 'text': text}]}

        async def execute(params):
            nonlocal calls, refused
            if calls >= limit:
                refused += 1
                if refused > 3:
                    raise ModelError(f'{name} kept calling tools after the {limit}-call limit; stopped.')
                return reply(f'Not run: this task has used its {limit} tool calls. Finish now with what you have, '
                             'and say what is left undone.', False)
            if params.get('tool') not in offered or not isinstance(params.get('arguments'), dict):
                return reply(f"Not run: {params.get('tool')!r} is not one of the tools offered, or its "
                             'arguments are not an object.', False)
            calls += 1
            call = {'type': 'tool_use', 'id': params['callId'], 'name': params['tool'], 'input': params['arguments']}
            say(call)
            self._batch = self.journal.admit(run_id, task, calls, [call], self.side_effect) if self.journal else None
            if on_step:
                on_step(messages, self.usage)  # saved before acting: a stop at an approval keeps the request
            block = await self._call(call, gate)
            messages.append({'role': 'user', 'content': [block]})
            if on_step:
                on_step(messages, self.usage)
            return reply(block['content'], not block.get('is_error', False))

        def text(value, final):
            say({'type': 'text', 'text': value})
            self.observe({'type': 'text', 'text': value, 'final': final})
            if on_step:
                on_step(messages, self.usage)

        answer, totals = await self.client.turn(self.system(skill), json.dumps(
            {'saved_conversation': history, 'current_request': task}, ensure_ascii=False),
            list(offered.values()), execute, text)
        if messages[-1]['role'] != 'assistant':
            # Something must close the turn, or the next task would start with two user turns.
            text(answer or f'{name} finished without a reply.', True)
        self.usage_complete = totals is not None
        used = usage_of(totals)
        self.usage.absorb(used)
        self.usage.context_tokens = used.context_tokens
        status = 'step_limit' if refused else 'done'
        return Run(answer, messages, status, max(calls, 1), self.usage, verify(completion))


CodexAgent = NativeAgent  # the name used before Claude Code was added
