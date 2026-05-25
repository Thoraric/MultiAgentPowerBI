import asyncio
import re
import requests
from requests import Response
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from azure.core.exceptions import AzureError

from config.settings import settings
from src.azure_ai.clients.blob_storage_client import get_blob_storage_client
from src.azure_ai.foundry.foundry_client import FoundryClient
from src.company_assistant.learning import OrchestratorLearningStore
from src.pbip_editor.parsers.pbip_parser import PBIPParser
from src.powerbi_mcp.service import PowerBIMCPService
from src.project_store.git_version_store import GitVersionStore
from src.project_store.registry import ProjectRegistry
from src.report_editor import ReportEditorService


class ManagedProjectService:
    '''Coordinates versioned PBIP storage and Azure AI context management.'''

    PARTITION_BLOCK_PATTERN = re.compile(r'partition\s+.+?= m[\s\S]*$', flags=re.MULTILINE)

    def __init__(self):
        Path(settings.app_data_path).mkdir(parents=True, exist_ok=True)
        Path(settings.context_cache_path).mkdir(parents=True, exist_ok=True)
        self.registry = ProjectRegistry(settings.project_registry_path)
        self.version_store = GitVersionStore(settings.pbip_repository_path)
        self.parser = PBIPParser()
        self.report_editor = ReportEditorService()
        self.learning_store = OrchestratorLearningStore()

    def list_projects(self) -> List[Dict[str, Any]]:
        return self.registry.list_projects()

    def get_project(self, project_id: str) -> Dict[str, Any]:
        record = self.registry.get_project(project_id)
        if not record:
            raise KeyError(f'Unknown managed project: {project_id}')
        return record

    def project_root(self, project_id: str) -> Path:
        """Return the filesystem path to a managed project's root directory."""
        record = self.get_project(project_id)
        return Path(record['managed_path'])

    def register_project(
        self,
        project_id: str,
        source_path: str,
        display_name: Optional[str] = None,
        context_file_path: Optional[str] = None,
        commit_message: Optional[str] = None,
    ) -> Dict[str, Any]:
        now = self._timestamp()
        store_result = self.version_store.store_project(
            project_id,
            source_path,
            commit_message,
            post_copy=self._detach_local_file_bindings,
        )
        managed_path = store_result['managed_path']
        project = self.parser.parse(managed_path)
        existing = self.registry.get_project(project_id) or {}

        record: Dict[str, Any] = {
            'project_id': project_id,
            'display_name': display_name or existing.get('display_name') or project.name,
            'source_path': str(Path(source_path).resolve()),
            'managed_path': managed_path,
            'pbip_manifest_path': project.metadata.get('manifest_path'),
            'latest_commit': store_result['commit'],
            'created_at': existing.get('created_at', now),
            'updated_at': now,
            'summary': self._build_summary(project),
            'context': existing.get('context'),
            'metadata': {
                'format': project.metadata.get('format'),
                'external_bindings': project.metadata.get('external_bindings', []),
                'mcp': existing.get('metadata', {}).get('mcp', {}),
            },
        }
        self.registry.upsert_project(project_id, record)

        if context_file_path:
            try:
                record = self.attach_context_file(project_id, context_file_path)
            except (AzureError, RuntimeError, ValueError, FileNotFoundError) as exc:
                metadata = record.setdefault('metadata', {})
                metadata['context_error'] = self._normalize_context_error(exc)
                metadata['context_status'] = 'failed'
                record['updated_at'] = self._timestamp()
                self.registry.upsert_project(project_id, record)
        return record

    def attach_context_file(self, project_id: str, context_file_path: str) -> Dict[str, Any]:
        record = self.get_project(project_id)
        cached_file = self._cache_context_file(project_id, context_file_path)
        rag_file = self._prepare_rag_context(cached_file)

        blob_name = None
        blob_url = None
        try:
            blob_client = get_blob_storage_client(settings.azure_context_container_name)
            blob_name = f'{project_id}/{cached_file.name}'
            blob_url = blob_client.upload_file(str(cached_file), blob_name)
        except ValueError:
            blob_name = None
            blob_url = None

        old_context = record.get('context') or {}
        try:
            foundry_client = FoundryClient()
            indexed = foundry_client.index_context_file(project_id, str(rag_file))
        except AzureError as exc:
            raise RuntimeError(self._normalize_context_error(exc)) from exc

        if settings.ai_cleanup_temp_agents:
            foundry_client.safe_delete_context_resources(
                old_context.get('vector_store_id'),
                old_context.get('foundry_file_id'),
            )

        record['context'] = {
            'original_filename': Path(context_file_path).name,
            'local_cache_path': str(cached_file),
            'rag_cache_path': str(rag_file),
            'blob_name': blob_name,
            'blob_url': blob_url,
            'foundry_file_id': indexed['foundry_file_id'],
            'vector_store_id': indexed['vector_store_id'],
            'uploaded_at': self._timestamp(),
            'metadata': {
                'size_bytes': cached_file.stat().st_size,
                'rag_size_bytes': rag_file.stat().st_size,
            },
        }
        record['updated_at'] = self._timestamp()
        metadata = record.setdefault('metadata', {})
        metadata.pop('context_error', None)
        metadata['context_status'] = 'ready'
        self.registry.upsert_project(project_id, record)
        return record

    def list_versions(self, project_id: str) -> List[Dict[str, str]]:
        self.get_project(project_id)
        return self.version_store.list_versions(project_id)

    async def get_mcp_capabilities(self, project_id: str) -> Dict[str, Any]:
        record = self.get_project(project_id)
        mcp_service = PowerBIMCPService()
        return await mcp_service.get_capabilities(record['managed_path'])

    async def modify_project_with_mcp(
        self,
        project_id: str,
        instruction: str,
        commit_message: Optional[str] = None,
        max_steps: int = 8,
        hop_count: int = 0,
    ) -> Dict[str, Any]:
        if self._should_dispatch_modify_to_cloud_worker(hop_count):
            return await self._dispatch_modify_to_cloud_worker(
                project_id=project_id,
                instruction=instruction,
                commit_message=commit_message,
                max_steps=max_steps,
                hop_count=hop_count,
            )

        record = self.get_project(project_id)
        vector_store_id = (record.get('context') or {}).get('vector_store_id')

        if self.report_editor.is_report_instruction(instruction):
            modification_result = self.report_editor.apply_instruction(record['managed_path'], instruction)
            commit_message_text = commit_message or self._default_report_commit_message(project_id, instruction)
        else:
            mcp_service = PowerBIMCPService()
            modification_result = await mcp_service.modify_project(
                project_id=project_id,
                project_root=record['managed_path'],
                project_summary=record['summary'],
                instruction=instruction,
                vector_store_id=vector_store_id,
                max_steps=max_steps,
            )
            commit_message_text = commit_message or self._default_mcp_commit_message(project_id, instruction)

        change_commit = self.version_store.commit_project(project_id, commit_message_text)

        refreshed_project = self.parser.parse(record['managed_path'])
        record['summary'] = self._build_summary(refreshed_project)
        record['latest_commit'] = change_commit or record.get('latest_commit') or self.version_store.head_commit()
        record['updated_at'] = self._timestamp()
        metadata = record.setdefault('metadata', {})
        metadata['format'] = refreshed_project.metadata.get('format')
        metadata['external_bindings'] = refreshed_project.metadata.get('external_bindings', [])
        if modification_result.get('transport'):
            metadata['mcp'] = {
                'last_transport': modification_result['transport'],
                'last_semantic_model_path': modification_result['semantic_model_path'],
                'last_modified_at': record['updated_at'],
                'last_tool_count': len(modification_result['tool_trace']),
                'last_remaining_risks': modification_result.get('remaining_risks', []),
            }
        else:
            metadata['report_editor'] = {
                'last_modified_at': record['updated_at'],
                'last_tool_count': len(modification_result.get('tool_trace', [])),
                'last_remaining_risks': modification_result.get('remaining_risks', []),
            }
        self.registry.upsert_project(project_id, record)

        return {
            'project_id': project_id,
            'status': modification_result['status'],
            'changed': bool(change_commit),
            'commit': record.get('latest_commit'),
            'summary': modification_result['summary'],
            'tool_trace': modification_result['tool_trace'],
            'remaining_risks': modification_result.get('remaining_risks', []),
            'updated_project': record,
        }

    def _should_dispatch_modify_to_cloud_worker(self, hop_count: int) -> bool:
        return (
            settings.powerbi_mcp_execution_target == 'cloud_worker'
            and hop_count <= 0
        )

    async def _dispatch_modify_to_cloud_worker(
        self,
        project_id: str,
        instruction: str,
        commit_message: Optional[str],
        max_steps: int,
        hop_count: int,
    ) -> Dict[str, Any]:
        base_url = (settings.powerbi_mcp_worker_base_url or '').strip().rstrip('/')
        if not base_url:
            raise ValueError(
                'POWERBI_MCP_WORKER_BASE_URL must be set when POWERBI_MCP_EXECUTION_TARGET=cloud_worker.'
            )

        # Validate project exists on this host before forwarding for a clearer 404 if project_id is unknown.
        self.get_project(project_id)

        url = f'{base_url}/api/ai/projects/{project_id}/modify'
        headers = {
            'Content-Type': 'application/json',
            'X-Coassist-MCP-Hop': str(hop_count + 1),
        }
        if settings.powerbi_mcp_worker_api_key:
            headers['X-Coassist-Worker-Key'] = settings.powerbi_mcp_worker_api_key

        payload = {
            'instruction': instruction,
            'commit_message': commit_message,
            'max_steps': max_steps,
        }

        response: Response = await asyncio.to_thread(
            requests.post,
            url,
            headers=headers,
            json=payload,
            timeout=settings.powerbi_mcp_worker_timeout_seconds,
        )
        if response.status_code >= 400:
            detail = response.text.strip()
            if not detail:
                detail = f'HTTP {response.status_code} from cloud worker.'
            raise RuntimeError(f'Cloud worker modify dispatch failed: {detail}')

        try:
            result = response.json()
        except ValueError as exc:
            raise RuntimeError('Cloud worker returned a non-JSON modify response.') from exc

        if isinstance(result, dict):
            metadata = result.setdefault('dispatch', {})
            metadata.update(
                {
                    'target': 'cloud_worker',
                    'worker_base_url': base_url,
                    'worker_endpoint': url,
                }
            )
        return result

    def query_project(
        self,
        project_id: str,
        question: str,
        conversation_scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        record = self.get_project(project_id)
        vector_store_id = (record.get('context') or {}).get('vector_store_id')
        learned_lessons = self.learning_store.load_recent_lessons(project_id)
        foundry_client = FoundryClient()
        result = foundry_client.answer_project_question(
            project_summary=record['summary'],
            question=question,
            vector_store_id=vector_store_id,
            project_id=project_id,
            learned_lessons=learned_lessons,
            session_scope=conversation_scope,
        )
        result['commit'] = record.get('latest_commit')
        return result

    def analyze_project(
        self,
        project_id: str,
        focus: str = 'architecture',
        conversation_scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        record = self.get_project(project_id)
        vector_store_id = (record.get('context') or {}).get('vector_store_id')
        learned_lessons = self.learning_store.load_recent_lessons(project_id)
        foundry_client = FoundryClient()
        return foundry_client.analyze_project_summary(
            project_summary=record['summary'],
            focus=focus,
            vector_store_id=vector_store_id,
            project_id=project_id,
            learned_lessons=learned_lessons,
            session_scope=conversation_scope,
        )

    def generate_measure(
        self,
        project_id: str,
        table_name: str,
        requirement: str,
        conversation_scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        record = self.get_project(project_id)
        vector_store_id = (record.get('context') or {}).get('vector_store_id')
        learned_lessons = self.learning_store.load_recent_lessons(project_id)
        foundry_client = FoundryClient()
        return foundry_client.generate_measure(
            project_summary=record['summary'],
            table_name=table_name,
            requirement=requirement,
            vector_store_id=vector_store_id,
            project_id=project_id,
            learned_lessons=learned_lessons,
            session_scope=conversation_scope,
        )

    def evaluate_project_quality(
        self,
        project_id: str,
        conversation_scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        record = self.get_project(project_id)
        vector_store_id = (record.get('context') or {}).get('vector_store_id')
        learned_lessons = self.learning_store.load_recent_lessons(project_id)
        foundry_client = FoundryClient()
        return foundry_client.evaluate_project_quality(
            project_summary=record['summary'],
            vector_store_id=vector_store_id,
            project_id=project_id,
            learned_lessons=learned_lessons,
            session_scope=conversation_scope,
        )

    def optimize_project(
        self,
        project_id: str,
        conversation_scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        record = self.get_project(project_id)
        vector_store_id = (record.get('context') or {}).get('vector_store_id')
        learned_lessons = self.learning_store.load_recent_lessons(project_id)
        foundry_client = FoundryClient()
        return foundry_client.optimize_project(
            project_summary=record['summary'],
            vector_store_id=vector_store_id,
            project_id=project_id,
            learned_lessons=learned_lessons,
            session_scope=conversation_scope,
        )

    def _cache_context_file(self, project_id: str, context_file_path: str) -> Path:
        source = Path(context_file_path).resolve()
        if not source.exists() or not source.is_file():
            raise FileNotFoundError(f'Context file not found: {context_file_path}')

        cache_dir = Path(settings.context_cache_path) / project_id
        cache_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        destination = cache_dir / f'{timestamp}_{source.name}'
        destination.write_bytes(source.read_bytes())
        return destination

    def _prepare_rag_context(self, cached_file: Path) -> Path:
        suffix = cached_file.suffix.lower()
        if suffix in {'.txt', '.md', '.json', '.csv'}:
            return cached_file
        if suffix not in {'.xlsx', '.xls'}:
            return cached_file

        try:
            import pandas as pd
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError('pandas is required to transform spreadsheet context into RAG-friendly text.') from exc

        workbook = pd.read_excel(cached_file, sheet_name=None)
        rag_path = cached_file.with_suffix('.rag.md')
        parts: List[str] = []
        for sheet_name, dataframe in workbook.items():
            parts.append(f'# Sheet: {sheet_name}')
            parts.append('')
            parts.append(f'Columns: {", ".join(str(column) for column in dataframe.columns)}')
            parts.append('')
            parts.append(dataframe.fillna('').to_csv(index=False))
            parts.append('')
        rag_path.write_text('\n'.join(parts), encoding='utf-8')
        return rag_path

    def _detach_local_file_bindings(self, project_root: Path) -> None:
        for table_file in project_root.rglob('*.tmdl'):
            content = table_file.read_text(encoding='utf-8')
            if 'File.Contents(' not in content:
                continue

            columns: List[str] = []
            for line in content.splitlines():
                stripped = line.strip()
                if stripped.startswith('column '):
                    columns.append(self.parser._parse_identifier(stripped[len('column '):]))

            table_name = table_file.stem
            placeholder_headers = ',\n'.join(f'\t\t\t\t            "{column}"' for column in columns)
            replacement = (
                f'partition {table_name} = m\n'
                '\t\tmode: import\n'
                '\t\tsource =\n'
                '\t\t\t\tlet\n'
                '\t\t\t\t    Source = #table(\n'
                '\t\t\t\t    {\n'
                f'{placeholder_headers}\n'
                '\t\t\t\t    },\n'
                '\t\t\t\t    {}\n'
                '\t\t\t\t    )\n'
                '\t\t\t\tin\n'
                '\t\t\t\t    Source\n\n'
                'annotation PBI_NavigationStepName = ExternalContextManagedByAutomatedAgent\n\n'
                'annotation PBI_ResultType = Table\n'
            )
            sanitized = self.PARTITION_BLOCK_PATTERN.sub(replacement, content)
            table_file.write_text(sanitized, encoding='utf-8')

    def _build_summary(self, project) -> Dict[str, Any]:
        return {
            'name': project.name,
            'path': project.path,
            'version': project.version,
            'counts': {
                'data_sources': len(project.data_sources),
                'tables': len(project.tables),
                'measures': sum(len(table.measures) for table in project.tables),
                'relationships': len(project.relationships),
                'reports': len(project.reports),
            },
            'data_sources': [
                {
                    'name': ds.name,
                    'type': ds.type,
                    'connection_string': ds.connection_string,
                }
                for ds in project.data_sources
            ],
            'tables': [
                {
                    'name': table.name,
                    'source': table.source,
                    'columns': table.columns,
                    'measures': [measure.name for measure in table.measures],
                }
                for table in project.tables
            ],
            'relationships': [
                {
                    'name': rel.name,
                    'from_table': rel.from_table,
                    'from_column': rel.from_column,
                    'to_table': rel.to_table,
                    'to_column': rel.to_column,
                    'cardinality': rel.cardinality,
                }
                for rel in project.relationships
            ],
            'reports': [
                {
                    'name': report.name,
                    'pages': report.pages,
                    'metadata': report.metadata,
                }
                for report in project.reports
            ],
            'metadata': project.metadata,
            'external_bindings': project.metadata.get('external_bindings', []),
        }

    def _default_mcp_commit_message(self, project_id: str, instruction: str) -> str:
        compact_instruction = ' '.join(instruction.split())
        if len(compact_instruction) > 72:
            compact_instruction = f'{compact_instruction[:69]}...'
        return f'MCP update {project_id}: {compact_instruction}'

    def _default_report_commit_message(self, project_id: str, instruction: str) -> str:
        compact_instruction = ' '.join(instruction.split())
        if len(compact_instruction) > 72:
            compact_instruction = f'{compact_instruction[:69]}...'
        return f'Report update {project_id}: {compact_instruction}'

    def _normalize_context_error(self, exc: Exception) -> str:
        message = str(exc).strip() or exc.__class__.__name__
        if 'Microsoft.CognitiveServices/accounts/AIServices/assets/write' in message:
            return (
                'Context indexing failed because the current Azure identity does not have '
                'Azure AI Foundry file upload permissions yet. Grant the Azure AI User role '
                'on the Foundry project and then retry the context upload.'
            )
        return f'Context indexing failed: {message}'

    def _timestamp(self) -> str:
        return datetime.now(timezone.utc).isoformat()
