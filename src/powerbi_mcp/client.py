import asyncio
import json
import os
from typing import Any, Dict, List, Optional

from config.settings import settings


class PowerBIMCPClient:
    '''Minimal stdio MCP client for the Microsoft Power BI Modeling MCP server.'''

    def __init__(self):
        self.transport = settings.powerbi_mcp_transport
        self.process: Optional[asyncio.subprocess.Process] = None
        self._reader_task: Optional[asyncio.Task] = None
        self._stderr_task: Optional[asyncio.Task] = None
        self._pending: Dict[int, asyncio.Future] = {}
        self._request_id = 0
        self._stderr_lines: List[str] = []
        self._stdout_buffer = ''

    async def __aenter__(self):
        if self.transport != 'stdio':
            raise ValueError('This build currently supports only stdio Power BI MCP transport.')
        if not settings.powerbi_modeling_mcp_command:
            raise ValueError('POWERBI_MODELING_MCP_COMMAND must be set when POWERBI_MCP_TRANSPORT=stdio.')

        args = list(settings.powerbi_modeling_mcp_args)
        if settings.powerbi_modeling_mcp_skip_confirmation:
            skip_flags = {'--skip-confirmation', '--skipconfirmation'}
            if not any(flag in skip_flags for flag in args):
                args.append('--skip-confirmation')

        self.process = await asyncio.create_subprocess_exec(
            settings.powerbi_modeling_mcp_command,
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=dict(os.environ),
        )
        self._reader_task = asyncio.create_task(self._read_loop())
        self._stderr_task = asyncio.create_task(self._read_stderr_loop())
        await self._initialize_session()
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if self.process is not None:
            if self.process.returncode is None:
                self.process.terminate()
                try:
                    await asyncio.wait_for(self.process.wait(), timeout=5)
                except asyncio.TimeoutError:
                    self.process.kill()
                    await self.process.wait()
            self.process = None

        for task in (self._reader_task, self._stderr_task):
            if task is not None:
                task.cancel()
        self._reader_task = None
        self._stderr_task = None
        self._pending.clear()

    async def list_tools(self) -> List[Dict[str, Any]]:
        result = await self._send_request('tools/list', {})
        return [
            {
                'name': tool.get('name'),
                'description': tool.get('description'),
                'input_schema': tool.get('inputSchema') or tool.get('input_schema'),
            }
            for tool in result.get('tools', [])
        ]

    async def list_prompts(self) -> List[Dict[str, Any]]:
        result = await self._send_request('prompts/list', {})
        return [
            {
                'name': prompt.get('name'),
                'description': prompt.get('description'),
                'arguments': prompt.get('arguments'),
            }
            for prompt in result.get('prompts', [])
        ]

    async def get_prompt(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        result = await self._send_request(
            'prompts/get',
            {
                'name': name,
                'arguments': arguments or {},
            },
        )
        return {
            'name': result.get('name', name),
            'description': result.get('description'),
            'messages': result.get('messages', []),
        }

    async def call_tool(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        result = await self._send_request(
            'tools/call',
            {
                'name': name,
                'arguments': arguments or {},
            },
        )
        return {
            'name': name,
            'arguments': arguments or {},
            'is_error': bool(result.get('isError') or result.get('is_error')),
            'structured_content': result.get('structuredContent') or result.get('structured_content'),
            'content': [self._normalize_content_item(item) for item in result.get('content', [])],
        }

    async def _initialize_session(self) -> None:
        await self._send_request(
            'initialize',
            {
                'protocolVersion': '2025-06-18',
                'capabilities': {},
                'clientInfo': {
                    'name': 'automatedagent',
                    'version': settings.app_version,
                },
            },
        )
        await self._send_notification('notifications/initialized', {})

    async def _send_request(self, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
        request_id = self._request_id
        self._request_id += 1
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        self._pending[request_id] = future

        await self._write_message(
            {
                'jsonrpc': '2.0',
                'id': request_id,
                'method': method,
                'params': params,
            }
        )

        try:
            response = await asyncio.wait_for(future, timeout=60)
        except asyncio.TimeoutError as exc:
            raise RuntimeError(f'MCP request timed out for method {method}. {self._stderr_summary()}') from exc
        finally:
            self._pending.pop(request_id, None)

        if 'error' in response:
            error = response['error']
            message = error.get('message') if isinstance(error, dict) else str(error)
            raise RuntimeError(f'MCP error for {method}: {message}')
        return response.get('result', {})

    async def _send_notification(self, method: str, params: Dict[str, Any]) -> None:
        await self._write_message(
            {
                'jsonrpc': '2.0',
                'method': method,
                'params': params,
            }
        )

    async def _write_message(self, message: Dict[str, Any]) -> None:
        if self.process is None or self.process.stdin is None:
            raise RuntimeError('Power BI MCP process is not running.')
        payload = (json.dumps(message) + '\n').encode('utf-8')
        self.process.stdin.write(payload)
        await self.process.stdin.drain()

    async def _read_loop(self) -> None:
        if self.process is None or self.process.stdout is None:
            return
        try:
            while True:
                chunk = await self.process.stdout.read(65536)
                if not chunk:
                    break
                self._stdout_buffer += chunk.decode('utf-8', errors='replace')
                lines = self._stdout_buffer.split('\n')
                self._stdout_buffer = lines.pop()

                for line in lines:
                    message = self._parse_message_line(line)
                    if message is None:
                        continue
                    response_id = message.get('id')
                    if response_id is None:
                        continue
                    future = self._pending.get(response_id)
                    if future is not None and not future.done():
                        future.set_result(message)

            final_message = self._parse_message_line(self._stdout_buffer)
            if final_message is not None:
                response_id = final_message.get('id')
                future = self._pending.get(response_id) if response_id is not None else None
                if future is not None and not future.done():
                    future.set_result(final_message)
        except asyncio.CancelledError:
            return
        except Exception as exc:
            for future in list(self._pending.values()):
                if not future.done():
                    future.set_exception(exc)

    async def _read_stderr_loop(self) -> None:
        if self.process is None or self.process.stderr is None:
            return
        try:
            while True:
                line = await self.process.stderr.readline()
                if not line:
                    break
                text = line.decode('utf-8', errors='replace').strip()
                if text:
                    self._stderr_lines.append(text)
                    if len(self._stderr_lines) > 20:
                        self._stderr_lines = self._stderr_lines[-20:]
        except asyncio.CancelledError:
            return

    def _parse_message_line(self, line: str) -> Optional[Dict[str, Any]]:
        text = line.strip()
        if not text:
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            # The server writes diagnostics to stderr, but tolerate any stray stdout lines.
            return None

    def _normalize_content_item(self, item: Any) -> Dict[str, Any]:
        if item is None:
            return {'type': 'unknown', 'value': None}
        if isinstance(item, dict):
            item_type = item.get('type', 'text')
            if item_type == 'text':
                return {'type': 'text', 'value': item.get('text')}
            if 'data' in item:
                return {'type': item_type, 'value': item.get('data')}
            return {'type': item_type, 'value': item}
        if isinstance(item, str):
            return {'type': 'text', 'value': item}
        return {'type': item.__class__.__name__, 'value': str(item)}

    def _stderr_summary(self) -> str:
        if not self._stderr_lines:
            return ''
        return f'Last stderr lines: {" | ".join(self._stderr_lines[-5:])}'
