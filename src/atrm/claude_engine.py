"""Claude Code's signed-in local CLI with a private MCP bridge to ATRM tools."""
import asyncio
import json
import os
import signal
import sys
import tempfile
import uuid
from contextlib import suppress
from pathlib import Path

from .codex_engine import CodexClient
from .local_engines import claude_environment
from .providers import ModelError


class ClaudeClient(CodexClient):
    """Claude Code in print mode with no built-in tools. ATRM's tools reach it through a private MCP
    server whose every call is a request back to this process, where ATRM runs it."""
    name = 'Claude Code'

    def __init__(self, model, timeout=1800, executable=None):
        if executable is None:
            from .local_engines import find_executable
            executable = find_executable('claude-code')
        super().__init__(model, timeout, executable)

    async def turn(self, system, prompt, tools=(), on_tool=None, on_text=None, schema=None):
        with tempfile.TemporaryDirectory(prefix='atrm-claude-') as directory:
            root = Path(directory)
            root.chmod(0o700)
            socket = str(root / 'bridge.sock')
            lock, tasks, failure = asyncio.Lock(), set(), []
            held = []  # the latest text, until the next event shows whether it was the final answer

            def release(final):
                if held and on_text:
                    on_text(held.pop(), final)
                held.clear()

            async def connected(reader, writer):
                task = asyncio.current_task()
                tasks.add(task)
                try:
                    value = json.loads(await reader.readline())
                    if value.get('method') == 'list':
                        result = {'tools': list(tools)}
                    elif value.get('method') == 'call' and on_tool:
                        async with lock:
                            release(False)  # text before a tool call is commentary, not the answer
                            result = await on_tool({'tool': value['name'], 'arguments': value['arguments'],
                                                    'callId': uuid.uuid4().hex})
                    else:
                        result = {'error': 'Unknown or unavailable ATRM bridge operation'}
                    writer.write(json.dumps(result, ensure_ascii=False).encode() + b'\n')
                    await writer.drain()
                except (ValueError, KeyError, OSError) as exc:
                    with suppress(OSError):
                        writer.write(json.dumps({'error': str(exc)}).encode() + b'\n')
                        await writer.drain()
                except Exception as exc:  # noqa: BLE001 - ATRM stopped the task: end the turn, not just this call
                    failure.append(exc)
                    with suppress(OSError):
                        writer.write(json.dumps({'error': str(exc)}).encode() + b'\n')
                        await writer.drain()
                    if process and process.returncode is None:
                        with suppress(ProcessLookupError):
                            os.killpg(process.pid, signal.SIGTERM)
                finally:
                    tasks.discard(task)
                    writer.close()
                    await writer.wait_closed()

            server = await asyncio.start_unix_server(connected, path=socket, limit=8_000_000)
            mcp = {'mcpServers': {'atrm': {'command': sys.executable,
                              'args': ['-m', 'atrm.engine_mcp', socket]}}}
            args = [self.executable, '-p', '--verbose', '--output-format', 'stream-json',
                    '--no-session-persistence', '--restricted', '--setting-sources', '',
                    '--tools', '', '--strict-mcp-config', '--mcp-config', json.dumps(mcp),
                    '--allowedTools', 'mcp__atrm__*', '--permission-prompts', 'none',
                    '--model', self.model, '--system-prompt', system + '\nUse only ATRM MCP tools. A refused tool must never be retried through another route.']
            if schema:
                args += ['--json-schema', json.dumps(schema)]
            env = claude_environment()
            env['PYTHONPATH'] = str(Path(__file__).parent.parent) + os.pathsep + env.get('PYTHONPATH', '')
            # A tool call can wait on a person approving it in the page or the terminal.
            env['MCP_TOOL_TIMEOUT'] = str(self.timeout * 1000)
            env['MCP_TIMEOUT'] = '30000'
            process = None
            errors = (root / 'stderr.log').open('wb')  # its own complaints, for the error message
            try:
                async with server, asyncio.timeout(self.timeout):
                    process = await asyncio.create_subprocess_exec(*args, cwd=root, env=env,
                                   stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                   stderr=errors, start_new_session=True, limit=8_000_000)
                    process.stdin.write(prompt.encode())
                    await process.stdin.drain()
                    process.stdin.close()
                    texts, result, totals, last_context = [], None, None, None
                    while line := await process.stdout.readline():
                        try:
                            event = json.loads(line)
                        except ValueError as exc:
                            raise ModelError('Invalid Claude Code event stream') from exc
                        if event.get('type') == 'assistant':
                            current = context_size(event.get('message', {}).get('usage'))
                            if current is not None:
                                last_context = current
                            for block in event.get('message', {}).get('content', []):
                                if block.get('type') == 'text' and block.get('text'):
                                    texts.append(block['text'])
                                    release(False)
                                    held.append(block['text'])
                        elif event.get('type') == 'result':
                            result = event
                            usage = event.get('usage')
                            if usage:
                                read = usage.get('cache_read_input_tokens', 0)
                                totals = {'total': {'inputTokens': usage.get('input_tokens', 0) + read + usage.get('cache_creation_input_tokens', 0),
                                                   'cachedInputTokens': read, 'outputTokens': usage.get('output_tokens', 0)},
                                          # The result usage is cumulative across internal requests.
                                          # Prefer the last assistant request; aggregate usage is only
                                          # a conservative fallback for older CLI event streams.
                                          'last': {'totalTokens': last_context if last_context is not None else context_size(usage),
                                                   'estimated': last_context is None}}
                    await process.wait()
                    if failure:
                        raise failure[0]
                    if process.returncode or not result or result.get('is_error'):
                        message = (result or {}).get('result') or '; '.join((result or {}).get('errors', []))
                        errors.flush()
                        said = (root / 'stderr.log').read_text(errors='replace').strip().splitlines()[-3:]
                        raise ModelError(str(message or ' '.join(said) or 'Claude Code stopped without a result. '
                                             'Check `claude auth status` in a terminal.'))
                    answer = json.dumps(result['structured_output']) if 'structured_output' in result else result.get('result') or '\n\n'.join(texts)
                    if held and held[-1] != answer and answer not in texts:
                        release(False)
                    if held:
                        release(True)
                    elif on_text and answer and answer not in texts:
                        on_text(answer, True)
                    return answer, totals
            finally:
                errors.close()
                server.close()
                await server.wait_closed()
                for task in list(tasks):
                    task.cancel()
                await asyncio.gather(*list(tasks), return_exceptions=True)
                if process and process.returncode is None:
                    with suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGTERM)
                    try:
                        await asyncio.wait_for(process.wait(), 5)
                    except TimeoutError:
                        with suppress(ProcessLookupError):
                            os.killpg(process.pid, signal.SIGKILL)
                        await process.wait()


def context_size(usage):
    """Request size including cached input. Missing usage is unknown, never an invented zero."""
    fields = ('input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens', 'output_tokens')
    if not isinstance(usage, dict) or 'input_tokens' not in usage or 'output_tokens' not in usage:
        return None
    values = [usage.get(key, 0) for key in fields]
    if any(type(value) is not int or value < 0 for value in values):
        return None
    return sum(values)
