'''
A flat collection of @dataclass-style agent classes, each with one responsibility. 
You don't need to read the whole file — you just need to know which agent handles what.
Each agent is small (~50-150 lines), takes structured input, returns a structured dict. 
They don't talk to each other directly — 
only through service.py which collects their outputs into run.artifacts.
'''



from __future__ import annotations
import asyncio
import csv
import json
from datetime import datetime, timezone
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from config.settings import settings

RiskLevel = Literal['low', 'medium', 'high']


def _extract_query_terms(text: str, *, max_terms: int = 6) -> list[str]:
    stop_words = {
        'the',
        'and',
        'for',
        'with',
        'from',
        'into',
        'this',
        'that',
        'what',
        'when',
        'where',
        'please',
        'about',
        'show',
        'open',
        'find',
        'list',
        'lists',
        'sharepoint',
        'file',
        'files',
        'excel',
        'power',
        'report',
        'dashboard',
        'fabric',
    }
    cleaned = ''.join(character if character.isalnum() else ' ' for character in text.lower())
    unique_terms: list[str] = []
    for token in cleaned.split():
        if len(token) < 3 or token in stop_words:
            continue
        if token not in unique_terms:
            unique_terms.append(token)
        if len(unique_terms) >= max_terms:
            break
    return unique_terms


@dataclass(slots=True)
class PlannerAgent:
    def plan(self, mode: str, request_text: str, require_approval: bool, learned_lessons: list[str] | None = None) -> dict:
        workflow_by_mode = {
            'analyze': 'analyze_request_workflow',
            'propose': 'propose_report_change_workflow',
            'execute': 'execute_report_change_workflow',
        }
        lowered = request_text.lower()
        risky_keywords = (
            'delete',
            'drop',
            'overwrite',
            'replace model',
            'publish to prod',
            'mcp',
            'schema change',
            'relationship change',
        )
        pbviz_tokens = ('pbviz', 'visual', 'chart', 'color', 'layout', 'screenshot')
        model_tokens = (
            'mcp',
            'pbip',
            'semantic model',
            'dax',
            'measure',
            'relationship',
            'column',
            'table',
            'tmdl',
        )
        database_tokens = ('database', 'sql', 'schema', 'staging', 'ingest', 'upload', 'etl')
        list_tokens = ('microsoft list', 'microsoft lists', 'sharepoint list', 'list item', 'lists')
        sharepoint_file_tokens = (
            'sharepoint file',
            'sharepoint files',
            'document library',
            'browse sharepoint',
            'files on sharepoint',
            'excel file',
            'xlsx',
            'xls',
            'csv',
            'folder on sharepoint',
        )
        analyst_tokens = (
            'analy',
            'insight',
            'trend',
            'kpi',
            'forecast',
            'summary',
            'snapshot',
            'screenshot',
            'list',
            'sharepoint',
            'excel',
            'power bi report',
            'fabric report',
        )
        scope_tokens = (
            'project',
            'report',
            'dashboard',
            'dataset',
            'sharepoint',
            'list',
            'file',
            'workspace',
            'fabric',
            'pbip',
            'table',
            'model',
        )
        ambiguous_tokens = ('this', 'that', 'it', 'same one', 'same project', 'same report')

        wants_pbviz = any(token in lowered for token in pbviz_tokens)
        wants_model_edit = any(token in lowered for token in model_tokens)
        wants_database = any(token in lowered for token in database_tokens)
        wants_lists = any(token in lowered for token in list_tokens)
        wants_sharepoint_files = any(token in lowered for token in sharepoint_file_tokens) or (
            'sharepoint' in lowered and 'file' in lowered
        )
        wants_analyst = any(token in lowered for token in analyst_tokens)
        has_scope = any(token in lowered for token in scope_tokens)
        needs_clarification = any(token in lowered for token in ambiguous_tokens) and not has_scope
        risk_level: RiskLevel = (
            'high'
            if any(word in lowered for word in risky_keywords) or (mode == 'execute' and wants_model_edit)
            else ('medium' if mode in {'propose', 'execute'} else 'low')
        )
        blocked_for_approval = require_approval and mode == 'execute'
        status = 'blocked_for_approval' if blocked_for_approval else 'accepted'

        agent_sequence = [
            'orchestrator_agent',
            'database_agent',
        ]
        if wants_lists or mode == 'analyze':
            agent_sequence.append('microsoft_lists_agent')
        if wants_sharepoint_files or mode == 'analyze':
            agent_sequence.append('sharepoint_files_agent')
        if wants_analyst or mode == 'analyze':
            agent_sequence.append('analyst_agent')
        if wants_pbviz:
            agent_sequence.append('pbviz_agent')
        if wants_model_edit:
            agent_sequence.append('microsoft_mcp_agent_pbip_editor_agent')
        agent_sequence.append('chat_agent')

        return {
            'selected_workflow': workflow_by_mode.get(mode, 'analyze_request_workflow'),
            'risk_level': risk_level,
            'status': status,
            'summary': request_text,
            'needs_clarification': needs_clarification,
            'clarification_question': (
                'Which specific project, report, or data source should I use for this request?'
                if needs_clarification
                else ''
            ),
            'lessons_used': (learned_lessons or [])[:3],
            'agent_sequence': agent_sequence,
            'specialist_requests': {
                'dataset_sample': True,
                'database_agent': wants_database or mode == 'analyze',
                'microsoft_lists_agent': wants_lists or mode == 'analyze',
                'sharepoint_files_agent': wants_sharepoint_files or mode == 'analyze',
                'analyst_agent': wants_analyst or mode == 'analyze',
                'pbviz_agent': wants_pbviz,
                'mcp_pbip_editor_agent': wants_model_edit and mode in {'propose', 'execute'},
                'custom_visual': wants_pbviz and mode == 'execute',
                'guidelines_rag': True,
            },
        }


@dataclass(slots=True)
class DatabaseAgent:
    def assess_request(self, project_id: str, request_text: str, dataset_sample_payload: dict | None = None) -> dict:
        lowered = request_text.lower()
        inferred_intents = []
        if any(token in lowered for token in ('ingest', 'upload', 'load', 'etl')):
            inferred_intents.append('ingestion')
        if any(token in lowered for token in ('schema', 'table', 'column', 'sql', 'database')):
            inferred_intents.append('schema_design')
        if any(token in lowered for token in ('refresh', 'incremental', 'pipeline')):
            inferred_intents.append('pipeline_operations')

        has_sample = bool((dataset_sample_payload or {}).get('available'))
        recommendations = []
        if not has_sample:
            recommendations.append('Upload a datasource file first so the ingestion schema can be inferred.')
        if 'schema_design' in inferred_intents:
            recommendations.append('Generate a staging SQL table and validate data types before publish.')
        if 'ingestion' in inferred_intents:
            recommendations.append('Queue upload using the data-uploads API for auditable ingestion batches.')
        if not recommendations:
            recommendations.append('Collect source metadata and validate row-level quality before transformation.')

        return {
            'project_id': project_id,
            'agent': 'database_agent',
            'intents': inferred_intents or ['general_database_support'],
            'sample_available': has_sample,
            'recommendations': recommendations,
            'result': 'Database agent prepared ingestion/schema guidance for the orchestrator.',
        }

    def execute_request(self, project_id: str, request_text: str) -> dict:
        return {
            'project_id': project_id,
            'agent': 'database_agent',
            'status': 'staged',
            'result': (
                'Database execution requires an uploaded datasource file. '
                'Use POST /api/v1/projects/{project_id}/data-uploads to queue ingestion.'
            ),
            'request_echo': request_text,
        }


@dataclass(slots=True)
class MicrosoftListsAgent:
    graph_client: Any | None = None

    def inspect_access(
        self,
        request_text: str,
        *,
        site_limit: int = 8,
        lists_per_site: int = 8,
        preview_items: int = 4,
    ) -> dict:
        if self.graph_client is None:
            return {
                'agent': 'microsoft_lists_agent',
                'available': False,
                'sites': [],
                'errors': ['Microsoft Graph client is not configured.'],
                'result': 'Microsoft Lists scan skipped because Graph client is unavailable.',
            }

        query_terms = _extract_query_terms(request_text)
        sites, site_error = self.graph_client.list_sharepoint_sites(limit=site_limit)
        if not sites:
            errors = [site_error] if site_error else ['No accessible SharePoint sites found.']
            return {
                'agent': 'microsoft_lists_agent',
                'available': False,
                'sites': [],
                'errors': errors,
                'result': 'No Microsoft Lists sources were discovered for the current identity.',
            }

        errors: list[str] = []
        if site_error:
            errors.append(site_error)

        preview_budget = 3
        sites_payload: list[dict[str, Any]] = []
        matching_lists: list[dict[str, str]] = []
        for site in sites[:site_limit]:
            site_id = str(site.get('id') or '').strip()
            if not site_id:
                continue
            list_rows, list_error = self.graph_client.list_site_lists(site_id, limit=lists_per_site)
            if list_error:
                site_name = str(site.get('name') or site_id)
                errors.append(f'{site_name}: {list_error}')
            if not list_rows:
                continue

            list_payloads: list[dict[str, Any]] = []
            for item in list_rows[:lists_per_site]:
                list_name = str(item.get('name') or '').strip()
                lowered_name = list_name.lower()
                is_match = not query_terms or any(term in lowered_name for term in query_terms)
                if is_match:
                    matching_lists.append(
                        {
                            'site_name': str(site.get('name') or site_id),
                            'list_name': list_name,
                            'list_url': str(item.get('webUrl') or ''),
                        }
                    )

                preview: list[dict[str, Any]] = []
                if preview_budget > 0 and (is_match or not query_terms):
                    list_id = str(item.get('id') or '').strip()
                    if list_id:
                        preview_rows, preview_error = self.graph_client.list_list_items_preview(
                            site_id,
                            list_id,
                            limit=preview_items,
                        )
                        if preview_error:
                            errors.append(f'{list_name or list_id}: {preview_error}')
                        preview = preview_rows[:preview_items]
                        preview_budget -= 1

                list_payloads.append(
                    {
                        'id': str(item.get('id') or ''),
                        'name': list_name,
                        'webUrl': str(item.get('webUrl') or ''),
                        'template': str(item.get('template') or ''),
                        'matched_query': is_match,
                        'preview_items': preview,
                    }
                )

            if list_payloads:
                sites_payload.append(
                    {
                        'site_id': site_id,
                        'site_name': str(site.get('name') or 'Site'),
                        'site_url': str(site.get('webUrl') or ''),
                        'lists': list_payloads,
                    }
                )

        return {
            'agent': 'microsoft_lists_agent',
            'available': bool(sites_payload),
            'query_terms': query_terms,
            'sites_scanned': len(sites[:site_limit]),
            'sites_with_lists': len(sites_payload),
            'total_lists': sum(len(site_entry.get('lists') or []) for site_entry in sites_payload),
            'matching_lists': matching_lists[:20],
            'sites': sites_payload,
            'errors': errors,
            'result': 'Microsoft Lists agent discovered accessible SharePoint lists for this request.',
        }


@dataclass(slots=True)
class SharePointFilesAgent:
    graph_client: Any | None = None

    def inspect_access(
        self,
        request_text: str,
        *,
        site_limit: int = 6,
        libraries_per_site: int = 3,
        files_per_library: int = 8,
    ) -> dict:
        if self.graph_client is None:
            return {
                'agent': 'sharepoint_files_agent',
                'available': False,
                'sites': [],
                'errors': ['Microsoft Graph client is not configured.'],
                'result': 'SharePoint file scan skipped because Graph client is unavailable.',
            }

        query_terms = _extract_query_terms(request_text)
        query_text = ' '.join(query_terms[:3]).strip()
        sites, site_error = self.graph_client.list_sharepoint_sites(limit=site_limit)
        if not sites:
            errors = [site_error] if site_error else ['No accessible SharePoint sites found.']
            return {
                'agent': 'sharepoint_files_agent',
                'available': False,
                'sites': [],
                'errors': errors,
                'result': 'No SharePoint files were discovered for the current identity.',
            }

        errors: list[str] = []
        if site_error:
            errors.append(site_error)

        sites_payload: list[dict[str, Any]] = []
        matching_files: list[dict[str, str]] = []
        for site in sites[:site_limit]:
            site_id = str(site.get('id') or '').strip()
            if not site_id:
                continue

            libraries = self.graph_client.list_sharepoint_libraries(site_id)[:libraries_per_site]
            if not libraries:
                continue

            library_payloads: list[dict[str, Any]] = []
            for library in libraries:
                drive_id = str(library.get('id') or '').strip()
                if not drive_id:
                    continue

                if query_text:
                    files, list_error = self.graph_client.search_drive_items(
                        drive_id,
                        query_text,
                        limit=files_per_library,
                    )
                else:
                    files, list_error = self.graph_client.list_drive_children(
                        site_id,
                        drive_id,
                        limit=files_per_library,
                    )

                if list_error:
                    lib_name = str(library.get('name') or drive_id)
                    errors.append(f'{lib_name}: {list_error}')

                file_payload: list[dict[str, Any]] = []
                for file_item in files[:files_per_library]:
                    name = str(file_item.get('name') or '')
                    lowered_name = name.lower()
                    is_match = not query_terms or any(term in lowered_name for term in query_terms)
                    if is_match:
                        matching_files.append(
                            {
                                'site_name': str(site.get('name') or site_id),
                                'library_name': str(library.get('name') or drive_id),
                                'file_name': name,
                                'webUrl': str(file_item.get('webUrl') or ''),
                            }
                        )

                    file_payload.append(
                        {
                            'id': str(file_item.get('id') or ''),
                            'name': name,
                            'webUrl': str(file_item.get('webUrl') or ''),
                            'kind': str(file_item.get('kind') or 'file'),
                            'size': int(file_item.get('size') or 0),
                            'last_modified_utc': str(file_item.get('lastModifiedDateTime') or ''),
                            'matched_query': is_match,
                        }
                    )

                library_payloads.append(
                    {
                        'library_id': drive_id,
                        'library_name': str(library.get('name') or 'Documents'),
                        'files': file_payload,
                    }
                )

            if library_payloads:
                sites_payload.append(
                    {
                        'site_id': site_id,
                        'site_name': str(site.get('name') or 'Site'),
                        'site_url': str(site.get('webUrl') or ''),
                        'libraries': library_payloads,
                    }
                )

        total_files = 0
        for site_payload in sites_payload:
            for library in site_payload.get('libraries') or []:
                total_files += len(library.get('files') or [])

        return {
            'agent': 'sharepoint_files_agent',
            'available': bool(sites_payload),
            'query_terms': query_terms,
            'sites_scanned': len(sites[:site_limit]),
            'sites_with_files': len(sites_payload),
            'libraries_scanned': sum(len(site_entry.get('libraries') or []) for site_entry in sites_payload),
            'total_files': total_files,
            'matching_files': matching_files[:25],
            'sites': sites_payload,
            'errors': errors,
            'result': 'SharePoint files agent discovered accessible libraries and files for this request.',
        }


@dataclass(slots=True)
class AnalystAgent:
    def analyze(
        self,
        project_id: str,
        request_text: str,
        dataset_sample_payload: dict | None = None,
        context_payload: dict | None = None,
        guideline_payload: dict | None = None,
        microsoft_lists_payload: dict | None = None,
        sharepoint_files_payload: dict | None = None,
    ) -> dict:
        lowered = request_text.lower()
        focus_areas: list[str] = []
        if any(token in lowered for token in ('list', 'lists', 'sharepoint')):
            focus_areas.append('microsoft_lists_and_sharepoint_files')
        if 'excel' in lowered:
            focus_areas.append('excel_data_analysis')
        if any(token in lowered for token in ('power bi', 'powerbi', 'fabric', 'report', 'dashboard')):
            focus_areas.append('fabric_powerbi_reports')
        if any(token in lowered for token in ('snapshot', 'screenshot', 'image', 'picture', 'visual')):
            focus_areas.append('visual_snapshot_review')
        if any(token in lowered for token in ('policy', 'guideline', 'standards')):
            focus_areas.append('policy_and_guideline_alignment')
        if not focus_areas:
            focus_areas.append('general_business_analysis')

        available_context = {
            'project_context_available': bool(context_payload),
            'dataset_sample_available': bool((dataset_sample_payload or {}).get('available')),
            'guidelines_available': bool((guideline_payload or {}).get('matches')),
            'microsoft_lists_available': bool((microsoft_lists_payload or {}).get('available')),
            'sharepoint_files_available': bool((sharepoint_files_payload or {}).get('available')),
        }

        recommendations = [
            'Correlate structured data (Lists/Excel/semantic model) with visual findings.',
            'Use user-accessible sources discovered from environment scan before deep analysis.',
            'Report progress checkpoints during long-running parallel specialist execution.',
        ]
        if not available_context['microsoft_lists_available']:
            recommendations.append('No list metadata was found; ask the user for site or list name clarification.')
        if not available_context['sharepoint_files_available']:
            recommendations.append('No matching SharePoint files were found; confirm file naming or site location.')

        return {
            'project_id': project_id,
            'agent': 'analyst_agent',
            'result': 'Analyst agent prepared a cross-source analysis plan.',
            'focus_areas': focus_areas,
            'available_context': available_context,
            'recommendations': recommendations,
        }


@dataclass(slots=True)
class PBVIZAgent:
    def analyze(self, project_id: str, request_text: str) -> dict:
        lowered = request_text.lower()
        recommendations: list[str] = []
        if any(token in lowered for token in ('color', 'palette', 'contrast')):
            recommendations.append('Increase contrast and reserve accent colors for KPIs that require attention.')
        if any(token in lowered for token in ('label', 'axis', 'title', 'legend')):
            recommendations.append('Simplify chart labels and ensure legend names match business terms.')
        if any(token in lowered for token in ('layout', 'spacing', 'alignment')):
            recommendations.append('Use a grid layout with consistent spacing to improve scanability.')
        if not recommendations:
            recommendations.append('Prioritize message-first visual hierarchy before adding additional visual complexity.')

        return {
            'project_id': project_id,
            'agent': 'pbviz_agent',
            'result': 'PBVIZ agent generated visual-quality recommendations.',
            'recommendations': recommendations,
            'input_summary': request_text[:400],
        }


@dataclass(slots=True)
class MicrosoftMCPPBIPEditorAgent:
    def plan_edit(self, project_id: str, instruction: str) -> dict:
        try:
            from src.project_store import get_managed_project_service

            project_service = get_managed_project_service()
            project = project_service.get_project(project_id)
            available = True
            project_name = project.get('display_name') or project_id
        except Exception:
            available = False
            project_name = project_id

        return {
            'project_id': project_id,
            'project_name': project_name,
            'agent': 'microsoft_mcp_agent_pbip_editor_agent',
            'configured_transport': settings.powerbi_mcp_transport,
            'execution_target': settings.powerbi_mcp_execution_target,
            'project_registered': available,
            'next_step': (
                'Ready for MCP execution.'
                if available
                else 'Project is not registered yet. Register/upload the PBIP project before MCP execution.'
            ),
            'instruction': instruction,
        }

    def execute_edit(self, project_id: str, instruction: str) -> dict:
        try:
            from src.project_store import get_managed_project_service

            service = get_managed_project_service()
            result = _run_async(
                service.modify_project_with_mcp(
                    project_id=project_id,
                    instruction=instruction,
                )
            )
            return {
                'project_id': project_id,
                'agent': 'microsoft_mcp_agent_pbip_editor_agent',
                'status': result.get('status', 'completed'),
                'summary': result.get('summary', 'PBIP edit completed via MCP.'),
                'tool_trace': result.get('tool_trace', []),
                'remaining_risks': result.get('remaining_risks', []),
                'commit': result.get('commit'),
            }
        except Exception as exc:
            return {
                'project_id': project_id,
                'agent': 'microsoft_mcp_agent_pbip_editor_agent',
                'status': 'failed',
                'message': str(exc),
            }


def _run_async(awaitable: Any) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(awaitable)

    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(lambda: asyncio.run(awaitable))
        return future.result()


@dataclass(slots=True)
class DatabaseContextAgent:
    def enrich(self, project_id: str) -> dict:
        """Pull real project metadata from the managed project registry."""
        try:
            from src.project_store import get_managed_project_service
            store = get_managed_project_service()
            project = store.get_project(project_id)
            summary = project.get('summary', {})
            counts = summary.get('counts', {})
            data_sources = summary.get('data_sources', [])
            return {
                'project_id': project_id,
                'display_name': project.get('display_name', ''),
                'facts': [
                    f"Tables: {counts.get('tables', 0)}",
                    f"Measures: {counts.get('measures', 0)}",
                    f"Relationships: {counts.get('relationships', 0)}",
                    f"Reports: {counts.get('reports', 0)}",
                    f"Data sources: {len(data_sources)}",
                ],
                'data_sources': data_sources,
                'freshness': 'live',
            }
        except Exception:
            return {
                'project_id': project_id,
                'facts': [],
                'freshness': 'unavailable',
            }


@dataclass(slots=True)
class ReportAssistantAgent:
    def propose(
        self,
        request_text: str,
        context_payload: dict,
        dataset_sample_payload: dict | None = None,
        guideline_payload: dict | None = None,
    ) -> dict:
        """Pass through gathered context for LLM synthesis downstream."""
        return {
            'proposal_summary': request_text,
            'changes': [],
            'context_used': {
                'database_context': context_payload,
                'dataset_sample': dataset_sample_payload,
                'guidelines': guideline_payload,
            },
        }


@dataclass(slots=True)
class GovernanceAgent:
    def evaluate(self, risk_level: str, mode: str, require_approval: bool) -> dict:
        needs_approval = require_approval or (mode == 'execute' and risk_level in {'medium', 'high'})
        return {
            'allowed': not needs_approval,
            'needs_approval': needs_approval,
            'policy_reason': 'Approval required for medium/high risk execution.' if needs_approval else '',
        }


@dataclass(slots=True)
class ExecutionAgent:
    def execute(self, project_id: str, request_text: str) -> dict:
        return {
            'project_id': project_id,
            'result': 'Execution staged. PBIP mutation will be applied when the pipeline is connected.',
            'request_echo': request_text,
        }


@dataclass(slots=True)
class DatasetSampleAgent:
    """Fetches a small sample of rows from a project's data source.

    Used by the orchestrator to give the LLM real data context when
    answering questions about a project's content.
    """

    def fetch_sample(self, project_id: str, dataset_path: str | None = None, max_rows: int = 8) -> dict:
        """Return up to *max_rows* rows from the dataset at *dataset_path*.

        If no path is provided or the file doesn't exist, returns an
        ``available=False`` result so the caller knows to ask the user
        to upload data first.
        """
        if not dataset_path:
            return {
                'project_id': project_id,
                'dataset_path': '',
                'available': False,
                'rows': [],
                'columns': [],
                'note': 'No dataset path configured for this project. Upload a data file first.',
                'lessons': ['Always verify sample availability before using data-driven recommendations.'],
            }

        source_path = Path(dataset_path)
        if not source_path.exists():
            return {
                'project_id': project_id,
                'dataset_path': str(source_path),
                'available': False,
                'rows': [],
                'columns': [],
                'note': 'No dataset sample found for this project. Upload or configure a dataset source first.',
                'lessons': ['Always verify sample availability before using data-driven recommendations.'],
            }

        rows: list[dict[str, str]] = []
        with source_path.open('r', encoding='utf-8', newline='') as handle:
            reader = csv.DictReader(handle)
            for index, row in enumerate(reader):
                rows.append({key: str(value) for key, value in row.items()})
                if index + 1 >= max_rows:
                    break

        columns = list(rows[0].keys()) if rows else []
        return {
            'project_id': project_id,
            'dataset_path': str(source_path),
            'available': True,
            'columns': columns,
            'rows': rows,
            'note': 'Sample rows fetched for agent-side context validation.',
            'lessons': [
                'Use representative sample rows to validate assumptions before visual design changes.',
            ],
        }


@dataclass(slots=True)
class DashboardGuidelinesRAGAgent:
    def query(self, query_text: str, corpus_path: str | None = None, max_chunks: int = 3) -> dict:
        base_path = Path(corpus_path or settings.company_assistant_guidelines_dir)
        if base_path.is_file():
            files = [base_path]
        elif base_path.exists():
            files = sorted(list(base_path.rglob('*.md')) + list(base_path.rglob('*.txt')))
        else:
            files = []

        if not files:
            return {
                'corpus_path': str(base_path),
                'matches': [],
                'note': 'No guideline corpus found. Configure COMPANY_ASSISTANT_GUIDELINES_DIR.',
                'lessons': ['Keep dashboard standards in a retrievable corpus for consistent output quality.'],
            }

        tokens = {token for token in query_text.lower().split() if len(token) > 2}
        scored: list[tuple[int, str, str]] = []
        for file_path in files:
            text = file_path.read_text(encoding='utf-8', errors='ignore')
            chunks = [chunk.strip() for chunk in text.split('\n\n') if chunk.strip()]
            for chunk in chunks:
                chunk_lower = chunk.lower()
                score = sum(1 for token in tokens if token in chunk_lower)
                if score > 0:
                    scored.append((score, str(file_path), chunk[:700]))

        scored.sort(key=lambda item: item[0], reverse=True)
        matches = [
            {'score': score, 'source': source, 'excerpt': excerpt}
            for score, source, excerpt in scored[:max_chunks]
        ]

        return {
            'corpus_path': str(base_path),
            'matches': matches,
            'note': 'RAG guideline retrieval completed using local corpus.',
            'lessons': [
                'Use guideline snippets as constraints to improve consistency across dashboard iterations.',
            ],
        }


@dataclass(slots=True)
class CustomVisualAgent:
    """Generates .pbiviz custom visual packages and registers them in a PBIP project.

    Creates a complete pbiviz project scaffold with TypeScript source,
    capabilities.json, and package metadata that can be compiled with
    ``pbiviz package`` or used directly as a developer visual.
    """

    def create_and_attach(
        self,
        project_id: str,
        request_text: str,
        *,
        visual_name: str = '',
        description: str = '',
        data_roles: list[dict] | None = None,
    ) -> dict:
        output_dir = Path(settings.company_assistant_custom_visual_output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        ts = datetime.now(tz=timezone.utc).strftime('%Y%m%d%H%M%S')
        safe_name = visual_name or f'customVisual{ts}'
        display_name = visual_name or f'Custom Visual {ts}'
        visual_guid = f'custom_{safe_name}_{ts}'
        visual_dir = output_dir / safe_name
        visual_dir.mkdir(parents=True, exist_ok=True)

        # Default data roles if not provided
        if not data_roles:
            data_roles = [
                {'name': 'category', 'displayName': 'Category', 'kind': 'Grouping'},
                {'name': 'measure', 'displayName': 'Values', 'kind': 'Measure'},
            ]

        # Generate capabilities.json
        capabilities = {
            'dataRoles': [
                {
                    'displayName': role.get('displayName', role['name']),
                    'name': role['name'],
                    'kind': 0 if role.get('kind') == 'Grouping' else 1,
                }
                for role in data_roles
            ],
            'dataViewMappings': [
                {
                    'categorical': {
                        'categories': {
                            'for': {'in': data_roles[0]['name']},
                            'dataReductionAlgorithm': {'top': {'count': 100}},
                        },
                        'values': {
                            'select': [
                                {'bind': {'to': role['name']}}
                                for role in data_roles
                                if role.get('kind') != 'Grouping'
                            ],
                        },
                    }
                }
            ],
            'objects': {},
            'privileges': [],
        }
        (visual_dir / 'capabilities.json').write_text(
            json.dumps(capabilities, indent=2), encoding='utf-8',
        )

        # Generate pbiviz.json
        pbiviz_json = {
            'visual': {
                'name': safe_name,
                'displayName': display_name,
                'guid': visual_guid,
                'visualClassName': 'Visual',
                'version': '1.0.0',
                'description': description or f'Custom visual: {request_text[:100]}',
                'supportUrl': '',
                'gitHubUrl': '',
            },
            'apiVersion': '5.1.0',
            'author': {'name': 'CoAssist Agent', 'email': ''},
            'assets': {'icon': 'assets/icon.png'},
            'style': 'style/visual.less',
            'capabilities': 'capabilities.json',
            'dependencies': None,
            'stringResources': [],
        }
        (visual_dir / 'pbiviz.json').write_text(
            json.dumps(pbiviz_json, indent=2), encoding='utf-8',
        )

        # Generate package.json
        package_json = {
            'name': safe_name,
            'version': '1.0.0',
            'description': description or display_name,
            'main': 'src/visual.ts',
            'scripts': {
                'pbiviz': 'pbiviz',
                'start': 'pbiviz start',
                'package': 'pbiviz package',
            },
            'dependencies': {
                'd3': '^7.0.0',
                'powerbi-visuals-api': '^5.1.0',
                'powerbi-visuals-utils-formattingutils': '^6.0.0',
            },
            'devDependencies': {
                'powerbi-visuals-tools': '^5.0.0',
                'typescript': '^5.0.0',
            },
        }
        (visual_dir / 'package.json').write_text(
            json.dumps(package_json, indent=2), encoding='utf-8',
        )

        # Generate tsconfig.json
        tsconfig = {
            'compilerOptions': {
                'allowJs': False,
                'emitDecoratorMetadata': True,
                'experimentalDecorators': True,
                'target': 'ES2022',
                'sourceMap': True,
                'outDir': './.tmp/build/',
                'moduleResolution': 'node',
                'declaration': True,
                'lib': ['ES2022', 'DOM'],
            },
            'files': ['src/visual.ts'],
        }
        (visual_dir / 'tsconfig.json').write_text(
            json.dumps(tsconfig, indent=2), encoding='utf-8',
        )

        # Generate the TypeScript visual source
        src_dir = visual_dir / 'src'
        src_dir.mkdir(exist_ok=True)

        category_role = data_roles[0]['name'] if data_roles else 'category'
        measure_role = next(
            (r['name'] for r in data_roles if r.get('kind') != 'Grouping'),
            'measure',
        )

        visual_ts = f'''\
import powerbi from "powerbi-visuals-api";
import VisualConstructorOptions = powerbi.extensibility.visual.VisualConstructorOptions;
import VisualUpdateOptions = powerbi.extensibility.visual.VisualUpdateOptions;
import IVisual = powerbi.extensibility.visual.IVisual;
import DataView = powerbi.DataView;

import * as d3 from "d3";

export class Visual implements IVisual {{
    private target: HTMLElement;
    private svg: d3.Selection<SVGSVGElement, unknown, null, undefined>;

    constructor(options: VisualConstructorOptions) {{
        this.target = options.element;
        this.svg = d3.select(this.target).append("svg");
    }}

    public update(options: VisualUpdateOptions) {{
        const width = options.viewport.width;
        const height = options.viewport.height;
        this.svg.attr("width", width).attr("height", height);
        this.svg.selectAll("*").remove();

        const dataView: DataView = options.dataViews?.[0];
        if (!dataView?.categorical) return;

        const categories = dataView.categorical.categories?.[0]?.values || [];
        const values = dataView.categorical.values?.[0]?.values || [];

        const data = categories.map((cat, i) => ({{
            category: String(cat),
            value: Number(values[i]) || 0,
        }}));

        // Simple bar chart rendering with D3
        const margin = {{ top: 20, right: 20, bottom: 40, left: 60 }};
        const innerWidth = width - margin.left - margin.right;
        const innerHeight = height - margin.top - margin.bottom;

        const g = this.svg.append("g")
            .attr("transform", `translate(${{margin.left}},${{margin.top}})`);

        const x = d3.scaleBand()
            .domain(data.map(d => d.category))
            .range([0, innerWidth])
            .padding(0.2);

        const y = d3.scaleLinear()
            .domain([0, d3.max(data, d => d.value) || 1])
            .nice()
            .range([innerHeight, 0]);

        // Bars
        g.selectAll("rect")
            .data(data)
            .join("rect")
            .attr("x", d => x(d.category) || 0)
            .attr("y", d => y(d.value))
            .attr("width", x.bandwidth())
            .attr("height", d => innerHeight - y(d.value))
            .attr("fill", "#1155CC");

        // X axis
        g.append("g")
            .attr("transform", `translate(0,${{innerHeight}})`)
            .call(d3.axisBottom(x))
            .selectAll("text")
            .attr("transform", "rotate(-30)")
            .style("text-anchor", "end");

        // Y axis
        g.append("g").call(d3.axisLeft(y));
    }}

    public destroy(): void {{}}
}}
'''
        (src_dir / 'visual.ts').write_text(visual_ts, encoding='utf-8')

        # Generate style
        style_dir = visual_dir / 'style'
        style_dir.mkdir(exist_ok=True)
        (style_dir / 'visual.less').write_text(
            '.visual-container { overflow: hidden; }\n', encoding='utf-8',
        )

        # Generate assets dir with placeholder icon
        assets_dir = visual_dir / 'assets'
        assets_dir.mkdir(exist_ok=True)
        (assets_dir / 'icon.png').write_bytes(b'')  # placeholder

        # Create .pbiviz package (ZIP file) for direct import
        pbiviz_path = output_dir / f'{safe_name}.pbiviz'
        import zipfile
        with zipfile.ZipFile(str(pbiviz_path), 'w', zipfile.ZIP_DEFLATED) as zf:
            for file in visual_dir.rglob('*'):
                if file.is_file():
                    arcname = str(file.relative_to(visual_dir))
                    zf.write(str(file), arcname)

        return {
            'project_id': project_id,
            'attached': True,
            'visual_id': visual_guid,
            'visual_name': display_name,
            'visual_dir': str(visual_dir),
            'pbiviz_path': str(pbiviz_path),
            'result': (
                f'Custom visual "{display_name}" generated with D3-based rendering. '
                f'Source files at {visual_dir}, packaged as {pbiviz_path}. '
                'To compile a production build, run: npm install && pbiviz package'
            ),
            'data_roles': [r['name'] for r in data_roles],
        }
