import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from config.pbip_config import pbip_config
from config.settings import settings
from src.azure_ai.foundry.foundry_client import FoundryClient
from src.powerbi_mcp.client import PowerBIMCPClient


class PowerBIMCPService:
    '''Coordinates MCP-backed Power BI semantic model modifications.'''

    UNSUPPORTED_REPORT_TERMS = (
        'dashboard',
        'report canvas',
        'report layout',
    )

    def __init__(self, foundry_client: Optional[FoundryClient] = None):
        self._foundry_client = foundry_client

    async def get_capabilities(self, project_root: str) -> Dict[str, Any]:
        self._ensure_configured()
        semantic_model_path = self._resolve_semantic_model_path(project_root)

        async with PowerBIMCPClient() as client:
            tools = await client.list_tools()
            prompts = await client.list_prompts()
            connect_prompt = await self._load_connect_prompt(client, prompts, semantic_model_path)

        return {
            'configured': True,
            'transport': settings.powerbi_mcp_transport,
            'semantic_model_path': str(semantic_model_path),
            'tools': tools,
            'prompts': prompts,
            'connect_prompt': connect_prompt,
        }

    async def modify_project(
        self,
        project_id: str,
        project_root: str,
        project_summary: Dict[str, Any],
        instruction: str,
        vector_store_id: Optional[str] = None,
        max_steps: int = 8,
    ) -> Dict[str, Any]:
        self._ensure_configured()
        self._ensure_supported_instruction(instruction)
        step_limit = max(1, min(max_steps, 12))
        semantic_model_path = self._resolve_semantic_model_path(project_root)
        foundry_client = self._get_foundry_client()

        async with PowerBIMCPClient() as client:
            tools = await client.list_tools()
            prompts = await client.list_prompts()
            connect_prompt = await self._load_connect_prompt(client, prompts, semantic_model_path)
            transcript: List[Dict[str, Any]] = []
            final_response: Optional[Dict[str, Any]] = None
            connection_name = await self._connect_to_semantic_model(client, tools, semantic_model_path, transcript)

            for _ in range(step_limit):
                next_step = foundry_client.plan_powerbi_mcp_step(
                    project_id=project_id,
                    instruction=instruction,
                    project_summary=project_summary,
                    semantic_model_path=str(semantic_model_path),
                    tools=tools,
                    prompts=prompts,
                    connect_prompt=connect_prompt,
                    transcript=transcript,
                    vector_store_id=vector_store_id,
                )

                status = (next_step.get('status') or '').lower()
                if status == 'completed':
                    final_response = next_step
                    break
                if status == 'error':
                    raise RuntimeError(next_step.get('message') or 'Power BI MCP planning failed.')
                if status != 'call_tool':
                    raise RuntimeError('Azure AI returned an invalid MCP planning step.')

                tool_name = next_step.get('tool_name')
                tool_arguments = self._normalize_tool_arguments(tool_name, next_step.get('arguments') or {})
                if not tool_name:
                    raise RuntimeError('Azure AI returned a tool call without a tool name.')

                tool_result = await client.call_tool(tool_name, tool_arguments)
                transcript.append(
                    {
                        'tool_name': tool_name,
                        'arguments': tool_arguments,
                        'reason': next_step.get('reason'),
                        'result': self._summarize_tool_result(tool_result),
                    }
                )

            if final_response is None:
                raise RuntimeError('Power BI MCP execution reached the step limit before finishing.')

            if len(transcript) > 1:
                await self._export_semantic_model(client, connection_name, semantic_model_path, transcript)

        return {
            'status': 'completed',
            'summary': final_response.get('summary') or 'Power BI project updated via MCP.',
            'transport': settings.powerbi_mcp_transport,
            'semantic_model_path': str(semantic_model_path),
            'tool_trace': transcript,
            'remaining_risks': final_response.get('remaining_risks') or [],
        }

    def _ensure_configured(self) -> None:
        transport = settings.powerbi_mcp_transport
        if transport == 'stdio':
            if not settings.powerbi_modeling_mcp_command:
                raise ValueError(
                    'Power BI MCP is not configured. Set POWERBI_MODELING_MCP_COMMAND '
                    'to the Microsoft Power BI Modeling MCP executable.'
                )
            if not settings.powerbi_modeling_mcp_skip_confirmation:
                raise ValueError(
                    'POWERBI_MODELING_MCP_SKIP_CONFIRMATION must be true for unattended API-driven edits.'
                )
            return
        raise ValueError(
            'This build currently supports only the stdio Microsoft Power BI Modeling MCP server.'
        )

    def _get_foundry_client(self) -> FoundryClient:
        if self._foundry_client is None:
            self._foundry_client = FoundryClient()
        return self._foundry_client

    async def _load_connect_prompt(
        self,
        client: PowerBIMCPClient,
        prompts: List[Dict[str, Any]],
        semantic_model_path: Path,
    ) -> Optional[Dict[str, Any]]:
        candidate_names = [
            prompt['name']
            for prompt in prompts
            if prompt.get('name') and 'pbip' in prompt['name'].lower()
        ]
        if 'ConnectToPBIP' in candidate_names:
            candidate_names = ['ConnectToPBIP', *[name for name in candidate_names if name != 'ConnectToPBIP']]

        for prompt_name in candidate_names:
            try:
                return await client.get_prompt(prompt_name, {'path': str(semantic_model_path)})
            except Exception:
                continue
        return None

    async def _connect_to_semantic_model(
        self,
        client: PowerBIMCPClient,
        tools: List[Dict[str, Any]],
        semantic_model_path: Path,
        transcript: List[Dict[str, Any]],
    ) -> str:
        if not any(tool.get('name') == 'connection_operations' for tool in tools):
            raise RuntimeError('The MCP server did not expose the connection_operations tool.')

        tool_arguments = {
            'request': {
                'operation': 'ConnectFolder',
                'folderPath': str(semantic_model_path),
            }
        }
        tool_result = await client.call_tool('connection_operations', tool_arguments)
        if tool_result.get('is_error'):
            summary = self._summarize_tool_result(tool_result)
            raise RuntimeError(
                f'Unable to connect the MCP server to the PBIP semantic model folder. {summary.get("content")}'
            )

        payload = self._extract_tool_payload(tool_result)
        if not payload.get('success'):
            raise RuntimeError(payload.get('message') or 'The MCP server could not connect to the PBIP folder.')
        connection_name = ((payload.get('data') or {}).get('connectionName') or '').strip()
        if not connection_name:
            raise RuntimeError('The MCP server connected to the PBIP folder but did not return a connection name.')

        transcript.append(
            {
                'tool_name': 'connection_operations',
                'arguments': tool_arguments,
                'reason': 'Connect the MCP session to the PBIP semantic model before planning edits.',
                'result': self._summarize_tool_result(tool_result),
            }
        )
        return connection_name

    async def _export_semantic_model(
        self,
        client: PowerBIMCPClient,
        connection_name: str,
        semantic_model_path: Path,
        transcript: List[Dict[str, Any]],
    ) -> None:
        tool_arguments = {
            'request': {
                'operation': 'ExportToTmdlFolder',
                'connectionName': connection_name,
                'tmdlFolderPath': str(semantic_model_path),
            }
        }
        tool_result = await client.call_tool('database_operations', tool_arguments)
        payload = self._extract_tool_payload(tool_result)
        if tool_result.get('is_error') or not payload.get('success', False):
            message = payload.get('message') or self._summarize_tool_result(tool_result).get('content')
            raise RuntimeError(f'Power BI MCP could not export the updated semantic model to the PBIP folder. {message}')

        transcript.append(
            {
                'tool_name': 'database_operations',
                'arguments': tool_arguments,
                'reason': 'Export the updated semantic model back to the PBIP TMDL folder.',
                'result': self._summarize_tool_result(tool_result),
            }
        )

    def _normalize_tool_arguments(self, tool_name: Optional[str], tool_arguments: Dict[str, Any]) -> Dict[str, Any]:
        if tool_name != 'measure_operations':
            return tool_arguments

        request = tool_arguments.get('request')
        if not isinstance(request, dict):
            return tool_arguments

        operation = str(request.get('operation') or request.get('Operation') or '').lower()
        if operation != 'create':
            return tool_arguments

        create_definition = request.get('createDefinition') or request.get('CreateDefinition')
        if not isinstance(create_definition, dict):
            create_definition = {}

        if not create_definition.get('name') and request.get('MeasureName'):
            create_definition['name'] = request.get('MeasureName')
        if not create_definition.get('tableName') and request.get('TableName'):
            create_definition['tableName'] = request.get('TableName')
        if not create_definition.get('expression') and request.get('Expression'):
            create_definition['expression'] = request.get('Expression')
        if not create_definition.get('formatString') and request.get('FormatString'):
            create_definition['formatString'] = request.get('FormatString')

        request['createDefinition'] = create_definition
        request.pop('CreateDefinition', None)
        return {'request': request}

    def _resolve_semantic_model_path(self, project_root: str) -> Path:
        root = Path(project_root).resolve()
        if not root.exists():
            raise FileNotFoundError(f'Managed PBIP project not found: {project_root}')

        semantic_model_candidates = sorted(root.glob('*.SemanticModel/definition'))
        if semantic_model_candidates:
            return semantic_model_candidates[0]

        legacy_model = root / pbip_config.model_folder
        if legacy_model.exists():
            return legacy_model

        raise FileNotFoundError(
            'No semantic model definition folder was found inside the managed PBIP project.'
        )

    def _ensure_supported_instruction(self, instruction: str) -> None:
        normalized = (instruction or '').lower()
        if any(term in normalized for term in self.UNSUPPORTED_REPORT_TERMS):
            raise ValueError(
                'This local MCP integration currently supports semantic model changes only '
                '(measures, tables, columns, relationships, calculations). It does not edit '
                'report visuals or page layouts yet. Try a measure- or model-focused request instead.'
            )

    def _summarize_tool_result(self, tool_result: Dict[str, Any]) -> Dict[str, Any]:
        text_parts: List[str] = []
        for item in tool_result.get('content', []):
            value = item.get('value') if isinstance(item, dict) else None
            if isinstance(value, str) and value.strip():
                text_parts.append(value.strip())

        return {
            'is_error': tool_result.get('is_error', False),
            'content': text_parts[:6],
            'structured_content': tool_result.get('structured_content'),
        }

    def _extract_tool_payload(self, tool_result: Dict[str, Any]) -> Dict[str, Any]:
        for item in tool_result.get('content', []):
            value = item.get('value') if isinstance(item, dict) else None
            if not isinstance(value, str) or not value.strip():
                continue
            try:
                return json.loads(value)
            except json.JSONDecodeError:
                continue
        return {}

