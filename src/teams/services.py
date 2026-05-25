"""Service command execution for Teams conversational channels.

Handles all backend service calls:
- Data analysis (analyst runs)
- Report change requests
- Visual/screenshot analysis
- Run status, approval, and execution
- Progress reporting
- Staging table generation
- SharePoint file browsing and download
- Fabric workspace listing
"""

import asyncio
import logging
import os
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

from config.settings import settings
from src.company_assistant import get_company_assistant_service
from src.project_store import get_managed_project_service
from src.teams import formatters
from src.teams.data_utils import infer_schema_and_staging_sql
from src.teams.graph_client import MicrosoftGraphClient
from src.teams.session_store import SessionStore

logger = logging.getLogger(__name__)


def extract_run_context(run: Any) -> Dict[str, Any]:
    """Pull useful context from a RunRecord for LLM synthesis.

    Extracts dataset samples, dashboard guidelines, and project info
    from the run's artifact list so the LLM can compose a meaningful
    response from real data.
    """
    context: Dict[str, Any] = {}
    for artifact in run.artifacts or []:
        if not isinstance(artifact, dict):
            continue
        atype = artifact.get('type')
        payload = artifact.get('payload')
        if not payload:
            continue
        if atype == 'dataset_sample':
            context['dataset_sample'] = payload
        elif atype == 'dashboard_guidelines_rag':
            context['guidelines'] = payload
        elif atype == 'context_snapshot':
            context['project_info'] = payload
        elif atype == 'microsoft_lists_agent':
            context['microsoft_lists'] = payload
        elif atype == 'sharepoint_files_agent':
            context['sharepoint_files'] = payload
        elif atype == 'analyst_agent':
            context['analyst'] = payload
    return context


def build_reference_links(artifacts: Dict[str, Any]) -> List[str]:
    """Build clickable reference links from session artifacts.

    Returns a list of Markdown-formatted links to Fabric workspaces,
    SharePoint sites, reports, and other resources touched during
    the current session.
    """
    refs: List[str] = []

    # Fabric workspace link
    fabric_id = str(artifacts.get('fabric_workspace_id') or '').strip()
    fabric_name = str(artifacts.get('fabric_workspace_name') or '').strip()
    if fabric_id:
        url = f'https://app.powerbi.com/groups/{fabric_id}'
        refs.append(f'- Fabric workspace: [{fabric_name or fabric_id}]({url})')

    # SharePoint site link
    sp_url = str(artifacts.get('sharepoint_site_url') or '').strip()
    sp_name = str(artifacts.get('sharepoint_site_name') or '').strip()
    sp_lib = str(artifacts.get('sharepoint_library_name') or '').strip()
    if sp_url:
        label = sp_name or sp_url
        if sp_lib:
            label += f' / {sp_lib}'
        refs.append(f'- SharePoint: [{label}]({sp_url})')

    # Report name
    report = str(artifacts.get('report_name') or '').strip()
    if report:
        refs.append(f'- Report: `{report}`')

    return refs


def _artifact_payload(run: Any, artifact_type: str) -> Dict[str, Any]:
    for artifact in run.artifacts or []:
        if isinstance(artifact, dict) and artifact.get('type') == artifact_type:
            payload = artifact.get('payload')
            if isinstance(payload, dict):
                return payload
    return {}


class ServiceRunner:
    """Executes backend service commands and formats results.

    Each method corresponds to a user-facing action: running an analyst
    question, submitting a change request, checking task progress, etc.
    """

    # Max age in seconds for cached report definitions
    _CACHE_TTL = 300  # 5 minutes

    def __init__(
        self,
        sessions: SessionStore,
        chat_agent: Optional[Any] = None,
        graph: Optional[MicrosoftGraphClient] = None,
        messenger: Optional[Any] = None,
    ):
        self._sessions = sessions
        self._chat_agent = chat_agent
        self._graph = graph
        self._messenger = messenger
        self._skill_library = self._init_skill_library()
        # Cache for pulled Fabric report definitions:
        #   key: (workspace_id, report_id)
        #   value: {'parts': [...], 'model_parts': [...], 'temp_dir': Path,
        #           'project_dir': Path, 'report_dir': Path, 'ts': float}
        self._report_cache: Dict[tuple, Dict[str, Any]] = {}

    @staticmethod
    def _init_skill_library():
        try:
            from src.company_assistant.skill_library import SkillLibrary
            return SkillLibrary()
        except Exception:
            return None

    def _get_cached_report(
        self, workspace_id: str, report_id: str,
    ) -> Optional[Dict[str, Any]]:
        """Return cached report definition if still fresh, else None."""
        import time as _time
        key = (workspace_id, report_id)
        entry = self._report_cache.get(key)
        if entry and (_time.time() - entry['ts']) < self._CACHE_TTL:
            return entry
        # Expired — clean up temp dir
        if entry:
            shutil.rmtree(entry.get('temp_dir', ''), ignore_errors=True)
            self._report_cache.pop(key, None)
        return None

    def _put_cached_report(
        self, workspace_id: str, report_id: str,
        temp_dir: Path, project_dir: Path, report_dir: Path,
        report_parts: list, model_parts: list,
    ) -> None:
        """Store a pulled report definition in the cache."""
        import time as _time
        key = (workspace_id, report_id)
        # Evict old entry if present
        old = self._report_cache.pop(key, None)
        if old and str(old.get('temp_dir', '')) != str(temp_dir):
            shutil.rmtree(old.get('temp_dir', ''), ignore_errors=True)
        self._report_cache[key] = {
            'parts': report_parts,
            'model_parts': model_parts,
            'temp_dir': temp_dir,
            'project_dir': project_dir,
            'report_dir': report_dir,
            'ts': _time.time(),
        }

    def _invalidate_report_cache(self, workspace_id: str, report_id: str) -> None:
        """Remove a cached entry (e.g. after push or rollback)."""
        key = (workspace_id, report_id)
        entry = self._report_cache.pop(key, None)
        if entry:
            shutil.rmtree(entry.get('temp_dir', ''), ignore_errors=True)

    @staticmethod
    def _friendly_error(action_label: str, exc: Exception) -> str:
        """Translate a developer-facing exception into a user-friendly message."""
        msg = str(exc)
        # Common patterns → plain-English rewrites
        if 'not found' in msg.lower():
            if 'table' in msg.lower():
                return (
                    f"I couldn't {action_label} because the table mentioned "
                    f"doesn't exist in the semantic model. Please check the "
                    f"table name and try again."
                )
            if 'visual' in msg.lower() or 'page' in msg.lower():
                return (
                    f"I couldn't {action_label} because the visual or page "
                    f"wasn't found in the report. Try listing the workspace "
                    f"first, then retry."
                )
            return f"I couldn't {action_label}: the item wasn't found. {msg}"
        if 'permission' in msg.lower() or 'unauthorized' in msg.lower() or '401' in msg or '403' in msg:
            return (
                f"I don't have permission to {action_label}. Please check "
                f"that the service principal has Contributor access to the "
                f"Fabric workspace."
            )
        if 'timeout' in msg.lower() or 'timed out' in msg.lower():
            return (
                f"The request to {action_label} timed out. Fabric may be "
                f"busy — please try again in a moment."
            )
        if 'payload' in msg.lower() or 'decode' in msg.lower() or 'json' in msg.lower():
            return (
                f"I ran into a data format issue while trying to {action_label}. "
                f"The report definition may be in an unexpected format."
            )
        # Fallback: wrap the raw message
        return f"I wasn't able to {action_label}: {msg}"

    # -- analyst run ---------------------------------------------------------

    def run_analyst(
        self,
        session_key: str,
        question: str,
        conversation_manager: Any,
    ) -> str:
        """Submit an analysis question to the company assistant.

        Submits the question, extracts rich context (project info,
        columns, etc.), and uses the LLM to compose a natural
        synthesis of the results.

        Persists project context in the session for follow-up questions.
        """
        service = get_company_assistant_service()
        run = service.submit_request(
            project_id=settings.teams_bridge_default_project_id,
            mode='analyze',
            request_text=question,
            require_approval=settings.teams_bridge_default_require_approval,
            target_environment=settings.teams_bridge_default_target_environment,
            conversation_scope=session_key,
        )
        clarification = _artifact_payload(run, 'clarification_request')
        if clarification.get('question'):
            self._sessions.update(session_key, last_artifacts={'run_id': run.run_id})
            return f"Before I continue, I need one clarification:\n{clarification['question']}"

        # Extract context from run artifacts for session persistence
        run_context = extract_run_context(run)
        last_arts: Dict[str, Any] = {'run_id': run.run_id}

        pi = run_context.get('project_info') or {}
        project_name = pi.get('display_name', '')
        if project_name:
            last_arts['project_name'] = project_name

        ds = run_context.get('dataset_sample') or {}
        col_list = ds.get('columns', [])
        if col_list:
            last_arts['dataset_columns'] = col_list

        self._sessions.update(session_key, last_artifacts=last_arts)

        # Save compact summary for long-term context
        summary_detail = f"Analyzed: {question[:60]}"
        if project_name:
            summary_detail += f" | project={project_name}"
        if col_list:
            summary_detail += f" | cols={','.join(col_list[:5])}"
        conversation_manager.save_action_summary(session_key, 'run_analysis', summary_detail)

        # Use LLM synthesis if available, otherwise format raw results
        if self._chat_agent:
            history = conversation_manager.get_history(session_key)
            result = self._chat_agent.synthesize_analysis(question, run_context, history)
            conversation_manager.save_turn(session_key, question, result)
            return result

        return formatters.format_run_result(run)

    # -- change request ------------------------------------------------------

    # Patterns that indicate the user wants to ADD a new visual, not change an existing one
    _ADD_VISUAL_PATTERNS = (
        'add a ', 'add an ', 'i want a ', 'i need a ', 'put a ',
        'next to it', 'beside it', 'alongside', 'another ',
        'new chart', 'new visual', 'new pie', 'new bar', 'new line',
        'new card', 'new kpi', 'new table',
        'barchart', 'bar chart', 'piechart', 'pie chart',
        'linechart', 'line chart', 'donut', 'scatter',
        'treemap', 'funnel', 'gauge', 'waterfall', 'kpi', 'card',
    )

    def _looks_like_add_visual(self, text: str) -> Optional[str]:
        """Detect if a change_report request is actually an add-visual request.

        Returns the detected visual type if found, else None.
        """
        import re as _re
        low = text.lower()
        # Must mention adding something new
        has_add_intent = any(p in low for p in (
            'add a ', 'add an ', 'i want a ', 'i need a ', 'put a ',
            'next to', 'beside', 'alongside', 'another ', 'new ',
        ))
        if not has_add_intent:
            return None

        # Try to extract the visual type
        chart_pattern = _re.search(
            r'(pie\s*chart|bar\s*chart|column\s*chart|line\s*chart|area\s*chart|'
            r'donut\s*chart|scatter\s*chart|waterfall\s*chart|funnel\s*chart|'
            r'ribbon\s*chart|treemap|gauge|kpi|card|table|matrix|slicer|'
            r'clustered\s*bar|stacked\s*bar|clustered\s*column|stacked\s*column)',
            low,
        )
        if chart_pattern:
            return chart_pattern.group(0).strip()
        return None

    def run_change_request(
        self,
        session_key: str,
        request_text: str,
        conversation_manager: Any,
    ) -> str:
        """Modify an existing report — directly edit visuals via Fabric when possible.

        Tries the direct Fabric edit flow first (pull → apply_instruction → push).
        If the instruction looks like an "add visual" request that can't be parsed
        as a visual change, redirects to add_visual_to_report.
        Falls back to the analysis-only orchestrator path as a last resort.
        """
        last = (self._sessions.get(session_key) or {}).get('last_artifacts', {})
        report_name = last.get('report_name') or 'current report'
        workspace_id = last.get('fabric_workspace_id') or settings.fabric_default_workspace_id or ''
        report_id = last.get('fabric_report_id', '')

        # Try direct Fabric visual edit if we have a report in session
        if self._graph and workspace_id and report_id:
            try:
                result = self._change_visual_via_fabric(
                    session_key, request_text,
                    workspace_id=workspace_id, report_id=report_id,
                    report_name=report_name,
                    dataset_id=last.get('fabric_dataset_id', ''),
                )
                if result:
                    conversation_manager.save_turn(session_key, request_text, result)
                    return result
            except Exception as exc:
                logger.warning('Direct Fabric edit failed, falling back: %s', exc)

        # Before falling back to analysis-only, check if this is actually an
        # "add visual" request that was misrouted to change_report
        detected_type = self._looks_like_add_visual(request_text)
        if detected_type:
            logger.info(
                'change_report detected add-visual intent (%s), redirecting',
                detected_type,
            )
            return self.add_visual_to_report(
                session_key,
                visual_type=detected_type,
                fields={},
                report_name=report_name if report_name != 'current report' else '',
                instruction=request_text,
            )

        # Fallback: analysis-only orchestrator path
        service = get_company_assistant_service()
        data_context = self._build_change_request_context(session_key, last)
        enriched = f'Apply changes to "{report_name}":\n{request_text}'
        if data_context:
            enriched += f'\n\n{data_context}'

        run = service.submit_request(
            project_id=settings.teams_bridge_default_project_id,
            mode='analyze',
            request_text=enriched,
            require_approval=settings.teams_bridge_default_require_approval,
            target_environment=settings.teams_bridge_default_target_environment,
            conversation_scope=session_key,
        )
        clarification = _artifact_payload(run, 'clarification_request')
        if clarification.get('question'):
            self._sessions.update(session_key, last_artifacts={'run_id': run.run_id})
            return f"Before I continue, I need one clarification:\n{clarification['question']}"
        self._sessions.update(
            session_key, last_artifacts={'run_id': run.run_id, 'report_name': report_name},
        )

        if self._chat_agent:
            context = extract_run_context(run)
            history = conversation_manager.get_history(session_key)
            result = self._chat_agent.synthesize_analysis(enriched, context, history)
            conversation_manager.save_turn(session_key, request_text, result)
            return result

        return formatters.format_run_result(run)

    def _change_visual_via_fabric(
        self,
        session_key: str,
        instruction: str,
        *,
        workspace_id: str,
        report_id: str,
        report_name: str,
        dataset_id: str = '',
    ) -> Optional[str]:
        """Pull report from Fabric, apply a visual change instruction, push back.

        Uses ``ReportEditorService.apply_instruction()`` which handles chart
        type conversions, axis rebinding, and visual cloning.
        Returns the formatted result string, or None if the instruction
        cannot be parsed as a visual change (caller should fall back).
        """
        import base64
        from src.report_editor.service import ReportEditorService

        if self._messenger:
            self._messenger.send_text(
                session_key,
                f'\u2699\ufe0f Pulling report **{report_name}** from Fabric for editing...',
            )

        # Pull report
        report_parts, r_err = self._graph.pull_fabric_item_definition(
            workspace_id, report_id, item_type='reports',
        )
        if r_err:
            return self._friendly_error('pull the report from Fabric', Exception(r_err))

        # Save rollback snapshot
        self._save_rollback_snapshot(
            session_key, workspace_id, report_id, report_name, report_parts,
        )

        # Write to temp directory
        safe_name = report_name or 'report'
        temp_dir = Path(tempfile.mkdtemp(prefix='fabric-change-'))
        try:
            project_dir = temp_dir / safe_name
            project_dir.mkdir()
            report_dir = project_dir / f'{safe_name}.Report'
            for part in report_parts:
                part_path = report_dir / part.get('path', '')
                part_path.parent.mkdir(parents=True, exist_ok=True)
                payload = part.get('payload', '')
                if part.get('payloadType') == 'InlineBase64':
                    part_path.write_bytes(base64.b64decode(payload))
                else:
                    part_path.write_text(payload, encoding='utf-8')

            # Convert PBIR → PBIP for editing
            self._ensure_report_pages(report_dir)

            # Apply the instruction
            editor = ReportEditorService()
            try:
                result = editor.apply_instruction(
                    project_root=str(project_dir),
                    instruction=instruction,
                )
            except ValueError:
                # Instruction couldn't be parsed — let caller fall back
                return None

            if not result.get('changed'):
                return None

            # Convert PBIP → PBIR and push
            self._sync_pages_to_report_json(report_dir)

            if self._messenger:
                self._messenger.send_text(
                    session_key,
                    '\u2601\ufe0f Pushing changes back to Fabric...',
                )

            updated_parts = self._collect_fabric_parts(report_dir)
            push_err = self._graph.push_fabric_item_definition(
                workspace_id, report_id, 'reports', updated_parts,
            )
            if push_err:
                return f'Changes applied locally but failed to push to Fabric: {push_err}'

            self._sessions.update(session_key, last_artifacts={
                'fabric_workspace_id': workspace_id,
                'fabric_report_id': report_id,
                'fabric_report_name': report_name,
                'report_name': report_name,
                'fabric_dataset_id': dataset_id,
            })

            summary = result.get('summary', 'Visual updated.')
            response = f'**Report modified!**\n{summary}'
            response += f'\n\nChanges pushed to Fabric. Report **{report_name}** updated.'
            return response
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def _build_change_request_context(
        self, session_key: str, last: Dict[str, Any],
    ) -> str:
        """Build data-aware context for change_report requests.

        Pulls the semantic model definition from Fabric (if available) and
        optionally samples data values via DAX.  This gives the downstream
        agents knowledge of the actual table/column structure and data
        distributions when processing report modification requests.
        """
        import base64

        workspace_id = last.get('fabric_workspace_id') or settings.fabric_default_workspace_id or ''
        dataset_id = last.get('fabric_dataset_id', '')

        if not self._graph or not workspace_id or not dataset_id:
            return ''

        parts = []

        # Fetch semantic model definition for schema context
        try:
            model_parts, err = self._graph.pull_fabric_item_definition(
                workspace_id, dataset_id, item_type='semanticModels', fmt='TMDL',
            )
            if not err and model_parts:
                import tempfile
                temp_dir = Path(tempfile.mkdtemp(prefix='change-ctx-'))
                try:
                    model_dir = temp_dir / 'model.SemanticModel'
                    for part in model_parts:
                        part_path = model_dir / part.get('path', '')
                        part_path.parent.mkdir(parents=True, exist_ok=True)
                        payload = part.get('payload', '')
                        if part.get('payloadType') == 'InlineBase64':
                            part_path.write_bytes(base64.b64decode(payload))
                        else:
                            part_path.write_text(payload, encoding='utf-8')

                    model_summary = self._summarise_tmdl(temp_dir)
                    if model_summary:
                        parts.append('--- Semantic Model Schema ---')
                        parts.append(model_summary)

                        # Optional: DAX data sample
                        data_sample = self._sample_dataset_values(
                            workspace_id, dataset_id, model_summary,
                        )
                        if data_sample:
                            parts.append(data_sample)
                finally:
                    shutil.rmtree(temp_dir, ignore_errors=True)
        except Exception as exc:
            logger.warning('Failed to build change request context: %s', exc)

        return '\n'.join(parts)

    # -- visual analysis -----------------------------------------------------

    def run_visual_analysis(
        self,
        session_key: str,
        image_ref: str,
        attachments: List[Dict[str, Any]],
    ) -> str:
        """Analyze a Power BI visual screenshot for quality improvements."""
        service = get_company_assistant_service()
        notes = []
        if image_ref:
            notes.append(f'Image reference: {image_ref}')
        for item in attachments:
            notes.append(
                f"Attachment: {item.get('name', 'image')} ({item.get('contentUrl', 'no-url')})"
            )

        run = service.submit_request(
            project_id=settings.teams_bridge_default_project_id,
            mode='analyze',
            request_text=(
                '[Visual analyst]\n'
                'Analyze this Power BI visual. Focus on readability, message clarity, '
                'color balance, visual hierarchy, and actionable improvements.\n'
                + '\n'.join(notes)
            ),
            require_approval=settings.teams_bridge_default_require_approval,
            target_environment=settings.teams_bridge_default_target_environment,
            conversation_scope=session_key,
        )
        clarification = _artifact_payload(run, 'clarification_request')
        if clarification.get('question'):
            self._sessions.update(session_key, last_artifacts={'run_id': run.run_id})
            return f"Before I continue, I need one clarification:\n{clarification['question']}"
        self._sessions.update(session_key, last_artifacts={'run_id': run.run_id})
        return formatters.format_run_result(run)

    def run_pbviz_agent(
        self,
        session_key: str,
        request_text: str,
        conversation_manager: Any,
    ) -> str:
        """Run PBVIZ specialist analysis through the orchestrator pipeline."""
        service = get_company_assistant_service()
        run = service.submit_request(
            project_id=settings.teams_bridge_default_project_id,
            mode='analyze',
            request_text=f'[PBVIZ agent]\n{request_text}',
            require_approval=settings.teams_bridge_default_require_approval,
            target_environment=settings.teams_bridge_default_target_environment,
            conversation_scope=session_key,
        )
        clarification = _artifact_payload(run, 'clarification_request')
        if clarification.get('question'):
            self._sessions.update(session_key, last_artifacts={'run_id': run.run_id})
            return f"Before I continue, I need one clarification:\n{clarification['question']}"
        self._sessions.update(session_key, last_artifacts={'run_id': run.run_id})
        context = extract_run_context(run)

        if self._chat_agent:
            history = conversation_manager.get_history(session_key)
            result = self._chat_agent.synthesize_analysis(request_text, context, history)
            conversation_manager.save_turn(session_key, request_text, result)
            return result
        return formatters.format_run_result(run)

    def run_mcp_pbip_editor_agent(
        self,
        session_key: str,
        instruction: str,
        *,
        project_id: str = '',
        conversation_manager: Any,
    ) -> str:
        """Run Microsoft MCP PBIP editor agent against a managed project."""
        resolved_project_id = (project_id or settings.teams_bridge_default_project_id or '').strip()
        if not resolved_project_id:
            return 'No project ID is configured for MCP editing. Set TEAMS_BRIDGE_DEFAULT_PROJECT_ID first.'

        project_service = get_managed_project_service()
        try:
            result = self._run_async(
                project_service.modify_project_with_mcp(
                    project_id=resolved_project_id,
                    instruction=instruction,
                    max_steps=8,
                )
            )
        except Exception as exc:
            return f'MCP PBIP editor agent failed: {exc}'

        summary = str(result.get('summary') or 'PBIP model update completed.')
        commit = str(result.get('commit') or '').strip()
        risks = result.get('remaining_risks') or []
        tool_trace = result.get('tool_trace') or []
        self._sessions.update(
            session_key,
            last_artifacts={
                'project_id': resolved_project_id,
                'mcp_commit': commit,
                'mcp_tool_calls': len(tool_trace),
            },
        )
        conversation_manager.save_action_summary(
            session_key,
            'run_mcp_pbip_editor_agent',
            f'Project {resolved_project_id} updated via MCP ({len(tool_trace)} tool calls)',
        )

        lines = [
            '**Microsoft MCP PBIP Editor Agent** completed.',
            f'- Project: `{resolved_project_id}`',
            f'- Summary: {summary}',
            f'- Tool calls: {len(tool_trace)}',
        ]
        if commit:
            lines.append(f'- Commit: `{commit}`')
        if risks:
            lines.append(f'- Remaining risks: {", ".join(str(item) for item in risks[:3])}')
        return '\n'.join(lines)

    def run_database_agent(
        self,
        session_key: str,
        request_text: str,
        conversation_manager: Any,
    ) -> str:
        """Run database specialist request through orchestrator context."""
        service = get_company_assistant_service()
        run = service.submit_request(
            project_id=settings.teams_bridge_default_project_id,
            mode='analyze',
            request_text=f'[Database agent]\n{request_text}',
            require_approval=settings.teams_bridge_default_require_approval,
            target_environment=settings.teams_bridge_default_target_environment,
            conversation_scope=session_key,
        )
        clarification = _artifact_payload(run, 'clarification_request')
        if clarification.get('question'):
            self._sessions.update(session_key, last_artifacts={'run_id': run.run_id})
            return f"Before I continue, I need one clarification:\n{clarification['question']}"
        self._sessions.update(session_key, last_artifacts={'run_id': run.run_id})
        context = extract_run_context(run)
        conversation_manager.save_action_summary(
            session_key,
            'run_database_agent',
            f'Database guidance generated for request: {request_text[:70]}',
        )

        if self._chat_agent:
            history = conversation_manager.get_history(session_key)
            result = self._chat_agent.synthesize_analysis(request_text, context, history)
            conversation_manager.save_turn(session_key, request_text, result)
            return result
        return formatters.format_run_result(run)

    # -- run management ------------------------------------------------------

    def get_run_status(self, run_id: str) -> str:
        """Get the status of a specific background task by run ID."""
        service = get_company_assistant_service()
        run = service.get_run(run_id)
        if run is None:
            return 'Could not find that task. Send `what is happening` to see current activity.'
        return formatters.format_run_status(run)

    def approve_run(self, text: str) -> str:
        """Approve a pending task that requires human approval."""
        parts = text.split(maxsplit=2)
        if len(parts) < 2:
            return 'Usage: `approve <run_id> [reason]`'
        run_id = parts[1]
        reason = parts[2] if len(parts) > 2 else 'Approved from Teams chat.'

        service = get_company_assistant_service()
        run = service.approve_run(run_id, approved_by='teams-user', reason=reason)
        if run is None:
            return 'Could not find that task. Send `what is happening` to see current activity.'
        return f'Approved! The task is now **{run.status}**.'

    def execute_run(self, text: str) -> str:
        """Execute a task that has been approved but not yet run."""
        parts = text.split(maxsplit=1)
        if len(parts) < 2:
            return 'Usage: `execute <run_id>`'
        run_id = parts[1].strip()

        service = get_company_assistant_service()
        run = service.execute_run(run_id)
        if run is None:
            return 'Could not find that task. Send `what is happening` to see current activity.'
        if run.requires_approval:
            return 'This task still needs approval before it can run.'
        return f'Done! **{run.status}**\n\n{run.summary}'

    # -- staging table -------------------------------------------------------

    def create_table_from_last(self, session_key: str) -> str:
        """Generate a SQL CREATE TABLE statement from the last uploaded file."""
        last = (self._sessions.get(session_key) or {}).get('last_artifacts', {})
        sql = str(last.get('staging_table_sql') or '').strip()
        schema = str(last.get('schema_summary') or '').strip()
        if not sql:
            return (
                'No staged datasource schema available.\n'
                'Upload an Excel/CSV file first, and I will infer columns '
                'and generate a CREATE TABLE statement.'
            )
        return (
            'Here is the suggested staging table SQL:\n\n'
            f'```sql\n{sql}\n```\n\n'
            f'Schema summary: {schema}\n'
            'If you want, I can generate star-schema relationship '
            'recommendations for the semantic model.'
        )

    # -- Design guidelines RAG ------------------------------------------------

    def get_design_guidelines(
        self,
        session_key: str,
        query: str = '',
    ) -> str:
        """Retrieve company design guidelines via the RAG agent."""
        from src.company_assistant.agents import DashboardGuidelinesRAGAgent

        agent = DashboardGuidelinesRAGAgent()
        result = agent.query(query_text=query or 'dashboard visual design best practices')
        matches = result.get('matches', [])

        if not matches:
            note = result.get('note', 'No guidelines found.')
            return f'**Design Guidelines**\n{note}'

        parts = ['**Company Design Guidelines:**\n']
        for m in matches:
            source = os.path.basename(m.get('source', ''))
            excerpt = m.get('excerpt', '')
            parts.append(f'**From {source}:**')
            parts.append(excerpt)
            parts.append('')

        return '\n'.join(parts)

    # -- Visual editing -------------------------------------------------------

    def remove_visual_from_report(
        self,
        session_key: str,
        visual_type: str = '',
        page_name: str = '',
        report_name: str = '',
    ) -> str:
        """Remove a visual from a report (local or Fabric)."""
        from src.report_editor.service import ReportEditorService

        local_root = self._resolve_local_project('')
        if local_root:
            editor = ReportEditorService()
            try:
                result = editor.remove_visual(
                    project_root=str(local_root),
                    visual_type=visual_type,
                    page_name=page_name,
                )
            except (ValueError, FileNotFoundError) as exc:
                return self._friendly_error('remove a visual', exc)
            return f'**Visual removed!**\n{result.get("summary", "Done.")}'

        return self._remove_visual_via_fabric(
            session_key, visual_type=visual_type,
            page_name=page_name, report_name=report_name,
        )

    def _remove_visual_via_fabric(
        self,
        session_key: str,
        visual_type: str = '',
        page_name: str = '',
        report_name: str = '',
    ) -> str:
        """Pull report from Fabric, remove a visual, push back."""
        import base64
        from src.report_editor.service import ReportEditorService

        if not self._graph:
            return 'No Fabric connection available.'

        session = self._sessions.get(session_key) or {}
        last = session.get('last_artifacts', {}) if isinstance(session.get('last_artifacts'), dict) else {}
        workspace_id = last.get('fabric_workspace_id') or settings.fabric_default_workspace_id or ''
        report_id = last.get('fabric_report_id', '')
        resolved_name = last.get('fabric_report_name', '') or report_name

        if report_name and workspace_id and not report_id:
            report_id, resolved_name, _ = self._find_fabric_report(
                workspace_id, report_name, session_key,
            )

        if not workspace_id or not report_id:
            return 'No report found. First list your workspace or edit a report.'

        report_parts, r_err = self._graph.pull_fabric_item_definition(
            workspace_id, report_id, item_type='reports',
        )
        if r_err:
            return self._friendly_error('pull the report', Exception(r_err))

        self._save_rollback_snapshot(
            session_key, workspace_id, report_id, resolved_name, report_parts,
        )

        safe_name = resolved_name or 'report'
        temp_dir = Path(tempfile.mkdtemp(prefix='fabric-remove-'))
        try:
            project_dir = temp_dir / safe_name
            project_dir.mkdir()
            report_dir = project_dir / f'{safe_name}.Report'
            for part in report_parts:
                part_path = report_dir / part.get('path', '')
                part_path.parent.mkdir(parents=True, exist_ok=True)
                payload = part.get('payload', '')
                if part.get('payloadType') == 'InlineBase64':
                    part_path.write_bytes(base64.b64decode(payload))
                else:
                    part_path.write_text(payload, encoding='utf-8')

            self._ensure_report_pages(report_dir)

            editor = ReportEditorService()
            try:
                result = editor.remove_visual(
                    project_root=str(project_dir),
                    visual_type=visual_type,
                    page_name=page_name,
                )
            except (ValueError, FileNotFoundError) as exc:
                return self._friendly_error('remove a visual', exc)

            self._sync_pages_to_report_json(report_dir)
            updated_parts = self._collect_fabric_parts(report_dir)
            push_err = self._graph.push_fabric_item_definition(
                workspace_id, report_id, 'reports', updated_parts,
            )
            if push_err:
                return f'Visual removed locally but push failed: {push_err}'

            summary = result.get('summary', 'Visual removed.')
            return f'**Visual removed!**\n{summary}\n\nChanges pushed to **{resolved_name}**.'
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def add_visual_to_report(
        self,
        session_key: str,
        visual_type: str,
        fields: Dict[str, str],
        page_name: str = '',
        table_name: str = '',
        project_id: str = '',
        report_name: str = '',
        instruction: str = '',
    ) -> str:
        """Add a new visual to a report page.

        Supports two modes:
        1. Local managed project (if project_id resolves to a registered project)
        2. Fabric cloud report (pulls definition, edits locally, pushes back)
        """
        from src.report_editor.service import ReportEditorService

        # Try to find a local project first
        local_root = self._resolve_local_project(project_id)

        if not local_root:
            # No local project — try Fabric cloud flow
            return self._add_visual_via_fabric(
                session_key, visual_type, fields,
                page_name=page_name, table_name=table_name,
                report_name=report_name, instruction=instruction,
            )

        # Local project flow (existing behavior)
        guidelines_advice = self._get_guidelines_advice(visual_type)
        brand_style = self._get_brand_design_style()

        editor = ReportEditorService()
        try:
            result = editor.create_visual(
                project_root=str(local_root),
                visual_type=visual_type,
                fields=fields or {},
                page_name=page_name,
                table_name=table_name,
                style=brand_style or None,
            )
        except (ValueError, FileNotFoundError) as exc:
            return self._friendly_error('create the visual', exc)

        self._sessions.update(session_key, last_artifacts={
            'last_visual_type': result.get('visual_type', ''),
            'last_visual_page': result.get('page_name', ''),
        })
        return self._format_visual_result(result, guidelines_advice)

    def _add_visual_via_fabric(
        self,
        session_key: str,
        visual_type: str,
        fields: Dict[str, str],
        page_name: str = '',
        table_name: str = '',
        report_name: str = '',
        instruction: str = '',
    ) -> str:
        """Pull report from Fabric, edit locally, push back."""
        from src.report_editor.service import ReportEditorService

        if not self._graph:
            return 'No Fabric connection available.'

        # Get Fabric report info from session
        session = self._sessions.get(session_key) or {}
        last = session.get('last_artifacts', {}) if isinstance(session.get('last_artifacts'), dict) else {}
        workspace_id = last.get('fabric_workspace_id') or settings.fabric_default_workspace_id or ''
        report_id = last.get('fabric_report_id', '')
        resolved_report_name = last.get('fabric_report_name', '') or last.get('report_name', '')
        dataset_id = last.get('fabric_dataset_id', '')

        # If user named a report and we don't have it in session (or it doesn't
        # match), auto-discover from the workspace.
        if report_name and workspace_id and (
            not report_id
            or (resolved_report_name and report_name.lower() not in resolved_report_name.lower()
                and resolved_report_name.lower() not in report_name.lower())
        ):
            report_id, resolved_report_name, dataset_id = self._find_fabric_report(
                workspace_id, report_name, session_key,
            )

        # Auto-discover workspace if we have a report name but no workspace
        if report_name and not workspace_id:
            workspace_id, report_id, resolved_report_name, dataset_id = (
                self._auto_discover_report(report_name, session_key)
            )

        if not workspace_id or not report_id:
            return (
                'No report found to edit. First run "list my workspace" so I can '
                'find your reports, then ask me to edit one.'
            )

        # Check cache for a recent pull of this report
        cached = self._get_cached_report(workspace_id, report_id)
        if cached:
            logger.info('Using cached report definition for %s', resolved_report_name)
            temp_dir = cached['temp_dir']
            project_dir = cached['project_dir']
            report_dir = cached['report_dir']
            report_parts = cached['parts']
            model_parts = cached.get('model_parts') or []
            use_cache = True
        else:
            use_cache = False

            # Send progress if messenger available
            if self._messenger:
                self._messenger.send_text(
                    session_key,
                    f'\u2699\ufe0f Pulling report **{resolved_report_name}** from Fabric...',
                )

            # Step 1: Pull report definition from Fabric
            report_parts, r_err = self._graph.pull_fabric_item_definition(
                workspace_id, report_id, item_type='reports',
            )
            if r_err:
                return self._friendly_error('pull the report from Fabric', Exception(r_err))

            # Step 2: Pull semantic model definition
            model_parts, m_err = self._graph.pull_fabric_item_definition(
                workspace_id, dataset_id, item_type='semanticModels', fmt='TMDL',
            )
            if m_err:
                logger.warning('Could not pull semantic model: %s', m_err)
                model_parts = []

            # Step 3: Write to temp directory as PBIP structure
            import base64
            safe_name = resolved_report_name or 'report'
            temp_dir = Path(tempfile.mkdtemp(prefix='fabric-edit-'))
            project_dir = temp_dir / safe_name
            project_dir.mkdir()

            # Write report files
            report_dir = project_dir / f'{safe_name}.Report'
            for part in report_parts:
                part_path = report_dir / part.get('path', '')
                part_path.parent.mkdir(parents=True, exist_ok=True)
                payload = part.get('payload', '')
                if part.get('payloadType') == 'InlineBase64':
                    part_path.write_bytes(base64.b64decode(payload))
                else:
                    part_path.write_text(payload, encoding='utf-8')

            # Ensure report has pages structure for create_visual
            self._ensure_report_pages(report_dir)

            # Write semantic model files
            if model_parts:
                model_dir = project_dir / f'{safe_name}.SemanticModel'
                for part in model_parts:
                    part_path = model_dir / part.get('path', '')
                    part_path.parent.mkdir(parents=True, exist_ok=True)
                    payload = part.get('payload', '')
                    if part.get('payloadType') == 'InlineBase64':
                        part_path.write_bytes(base64.b64decode(payload))
                    else:
                        part_path.write_text(payload, encoding='utf-8')

            # Cache the pulled definition for consecutive edits
            self._put_cached_report(
                workspace_id, report_id, temp_dir, project_dir,
                report_dir, report_parts, model_parts,
            )

        # Save a rollback snapshot before making changes
        self._save_rollback_snapshot(
            session_key, workspace_id, report_id,
            resolved_report_name, report_parts,
        )

        # Step 4: Smart field resolution — ask LLM to pick table/fields/title
        # Pass workspace/dataset IDs so DAX sampling can enrich the prompt
        resolved_fields, resolved_table, resolved_title = self._resolve_visual_fields(
            visual_type, fields, table_name, project_dir,
            workspace_id=workspace_id, dataset_id=dataset_id,
            instruction=instruction,
        )

        if self._messenger:
            self._messenger.send_text(
                session_key,
                f'\u270f\ufe0f Adding {visual_type} to the report...',
            )

        # Step 5: Edit the report locally with brand styling
        guidelines_advice = self._get_guidelines_advice(visual_type)
        brand_style = self._get_brand_design_style()

        # Write report-level theme.json for global brand consistency
        if brand_style:
            ReportEditorService.write_report_theme(report_dir, brand_style)

        editor = ReportEditorService()
        try:
            result = editor.create_visual(
                project_root=str(project_dir),
                visual_type=visual_type,
                fields=resolved_fields,
                page_name=page_name,
                table_name=resolved_table,
                style=brand_style or None,
                title=resolved_title,
            )
        except (ValueError, FileNotFoundError) as exc:
            # LLM may have picked invalid fields — retry with auto-detected ones
            logger.warning('LLM fields failed (%s), retrying with auto-detect', exc)
            model_summary = self._summarise_tmdl(project_dir)
            fallback_fields, fallback_table, fallback_title = self._auto_detect_fields(
                visual_type, {}, '', model_summary, project_dir,
            )
            if fallback_fields and (fallback_fields != resolved_fields or fallback_table != resolved_table):
                try:
                    result = editor.create_visual(
                        project_root=str(project_dir),
                        visual_type=visual_type,
                        fields=fallback_fields,
                        page_name=page_name,
                        table_name=fallback_table,
                        style=brand_style or None,
                        title=fallback_title,
                    )
                except (ValueError, FileNotFoundError) as exc2:
                    if self._skill_library:
                        self._skill_library.capture_from_outcome(
                            visual_type=visual_type, fields=fallback_fields,
                            table_name=fallback_table, title=fallback_title,
                            success=False, error_message=str(exc2),
                        )
                    return self._friendly_error('create the visual', exc2)
            else:
                if self._skill_library:
                    self._skill_library.capture_from_outcome(
                        visual_type=visual_type, fields=resolved_fields,
                        table_name=resolved_table, title=resolved_title,
                        success=False, error_message=str(exc),
                    )
                return self._friendly_error('create the visual', exc)

        # Step 6: Merge pages back into report.json sections (PBIP → PBIR)
        self._sync_pages_to_report_json(report_dir)

        if self._messenger:
            self._messenger.send_text(
                session_key,
                '\u2601\ufe0f Pushing changes back to Fabric...',
            )

        # Step 7: Read back the modified report files and push to Fabric
        updated_parts = self._collect_fabric_parts(report_dir)
        push_err = self._graph.push_fabric_item_definition(
            workspace_id, report_id, 'reports', updated_parts,
        )
        if push_err:
            return f'Visual created locally but failed to push to Fabric: {push_err}'

        # Invalidate cache after successful push (report state changed on server)
        self._invalidate_report_cache(workspace_id, report_id)

        self._sessions.update(session_key, last_artifacts={
            'fabric_workspace_id': workspace_id,
            'fabric_report_id': report_id,
            'fabric_report_name': resolved_report_name,
            'report_name': resolved_report_name,
            'fabric_dataset_id': dataset_id,
            'last_visual_type': result.get('visual_type', ''),
            'last_visual_page': result.get('page_name', ''),
        })

        # Step 8: Quality control — verify the visual was pushed correctly
        qc_report = self._quality_control_visual(
            workspace_id, report_id, result, session_key,
        )

        # Step 9: Learn from outcome
        qc_passed = not qc_report or '\u2705' in qc_report
        if self._skill_library:
            self._skill_library.capture_from_outcome(
                visual_type=visual_type, fields=resolved_fields,
                table_name=resolved_table, title=resolved_title,
                success=True, qc_passed=qc_passed,
                error_message=qc_report if not qc_passed else '',
            )

        response = self._format_visual_result(result, guidelines_advice)
        response += f'\n\nChanges pushed to Fabric workspace. Report **{resolved_report_name}** updated.'
        if qc_report:
            response += f'\n\n{qc_report}'
        return response

    def _list_fabric_reports_fallback(self, workspace_id: str) -> List[Dict[str, str]]:
        """List reports via Fabric Items API as fallback when PBI API fails."""
        import requests as _requests
        token = self._graph._get_token('https://api.fabric.microsoft.com/.default')
        if not token:
            return []
        try:
            resp = _requests.get(
                f'https://api.fabric.microsoft.com/v1/workspaces/{workspace_id}/items',
                headers={'Authorization': f'Bearer {token}'},
                params={'type': 'Report'},
                timeout=20,
            )
            if resp.status_code != 200:
                logger.warning('Fabric Items API returned %d', resp.status_code)
                return []
            items = (resp.json() or {}).get('value', [])
            return [
                {'id': item.get('id', ''), 'name': item.get('displayName', ''), 'datasetId': ''}
                for item in items if isinstance(item, dict)
            ]
        except Exception as exc:
            logger.warning('Fabric Items API failed: %s', exc)
            return []

    def _find_fabric_report(
        self, workspace_id: str, report_name: str, session_key: str,
    ) -> tuple:
        """Look up a Fabric report by name and return (report_id, name, dataset_id).

        Lists reports in the workspace and fuzzy-matches by name. Updates the
        session with the resolved report info so subsequent calls skip the lookup.
        Falls back to the Fabric Items API if the Power BI API is unavailable.
        """
        reports, pbi_err = self._graph.list_powerbi_reports(workspace_id)
        if not reports:
            # Fallback: use Fabric Items API (different auth scope)
            reports = self._list_fabric_reports_fallback(workspace_id)
            if not reports:
                logger.warning('Could not list reports: PBI=%s, Fabric fallback empty', pbi_err)
            return '', '', ''

        # Exact match first, then substring
        target = report_name.lower().strip()
        match = None
        for r in reports:
            if (r.get('name') or '').lower() == target:
                match = r
                break
        if not match:
            for r in reports:
                rname = (r.get('name') or '').lower()
                if target in rname or rname in target:
                    match = r
                    break
        if not match:
            # Fall back to first report
            match = reports[0]

        rid = match.get('id', '')
        rname = match.get('name', '')
        did = match.get('datasetId', '')

        # Persist to session
        self._sessions.update(session_key, last_artifacts={
            'fabric_workspace_id': workspace_id,
            'fabric_report_id': rid,
            'fabric_report_name': rname,
            'report_name': rname,
            'fabric_dataset_id': did,
        })
        return rid, rname, did

    def _auto_discover_report(
        self, report_name: str, session_key: str,
    ) -> tuple:
        """Search all accessible workspaces for a report matching *report_name*.

        Returns ``(workspace_id, report_id, report_name, dataset_id)`` or
        empty strings if nothing is found.
        """
        try:
            workspaces, _ = self._graph.list_fabric_workspaces()
        except Exception as exc:
            logger.warning('Auto-discover workspaces failed: %s', exc)
            return '', '', '', ''

        target = report_name.lower().strip()
        for ws in (workspaces or []):
            ws_id = ws.get('id', '')
            try:
                reports, _ = self._graph.list_powerbi_reports(ws_id)
            except Exception:
                continue
            for r in (reports or []):
                rname = (r.get('name') or '').lower()
                if target in rname or rname in target:
                    rid = r.get('id', '')
                    rname_orig = r.get('name', '')
                    did = r.get('datasetId', '')
                    logger.info(
                        'Auto-discovered report "%s" in workspace %s',
                        rname_orig, ws_id or 'My Workspace',
                    )
                    self._sessions.update(session_key, last_artifacts={
                        'fabric_workspace_id': ws_id,
                        'fabric_report_id': rid,
                        'fabric_report_name': rname_orig,
                        'report_name': rname_orig,
                        'fabric_dataset_id': did,
                    })
                    return ws_id, rid, rname_orig, did

        return '', '', '', ''

    def _sample_dataset_values(
        self,
        workspace_id: str,
        dataset_id: str,
        model_summary: str,
    ) -> str:
        """Run DAX queries to sample distinct values from dataset tables.

        Parses the TMDL model summary to identify tables and columns, then
        executes ``EVALUATE TOPN(5, DISTINCT(...))`` for text columns and
        ``EVALUATE {MIN/MAX/DISTINCTCOUNT}`` for numeric columns.

        Returns a compact text block that can be appended to the LLM prompt
        so the model can make informed field choices based on actual data.
        Returns empty string if DAX sampling is disabled or fails.
        """
        if not self._graph or not workspace_id or not dataset_id:
            return ''
        if not settings.fabric_dax_sampling_enabled:
            return ''

        import json as _json

        lines: List[str] = ['\n--- Sample Data Values ---']
        current_table = ''
        columns: List[tuple] = []  # (col_name, dtype)

        # Parse model_summary to get table/column structure
        for line in model_summary.splitlines():
            line = line.strip()
            if line.startswith('Table: '):
                # Flush previous table
                if current_table and columns:
                    self._sample_table_columns(
                        workspace_id, dataset_id,
                        current_table, columns, lines,
                    )
                current_table = line[7:].strip()
                columns = []
            elif line.startswith('- ') and current_table:
                col_spec = line[2:].strip()
                # Parse "ColumnName (dataType)" or "MeasureName [measure]"
                if '[measure]' in col_spec:
                    continue  # Skip measures for sampling
                # Extract name and type
                if '(' in col_spec and col_spec.endswith(')'):
                    name = col_spec[:col_spec.rfind('(')].strip()
                    dtype = col_spec[col_spec.rfind('(') + 1:-1].strip().lower()
                else:
                    name = col_spec
                    dtype = 'string'
                columns.append((name, dtype))

        # Flush last table
        if current_table and columns:
            self._sample_table_columns(
                workspace_id, dataset_id,
                current_table, columns, lines,
            )

        if len(lines) <= 1:
            return ''
        return '\n'.join(lines)

    def _sample_table_columns(
        self,
        workspace_id: str,
        dataset_id: str,
        table_name: str,
        columns: List[tuple],
        lines: List[str],
    ) -> None:
        """Sample a few columns from a single table via DAX."""
        import json as _json

        lines.append(f'\nTable: {table_name}')

        # Sample up to 6 columns to keep latency reasonable
        for col_name, dtype in columns[:6]:
            # Clean column name for DAX (handle spaces/special chars)
            safe_col = col_name.strip("'\"")
            dax_col = f"'{table_name}'[{safe_col}]"

            try:
                if dtype in ('int64', 'double', 'decimal', 'currency'):
                    # Numeric: get min, max, distinct count
                    dax = (
                        f'EVALUATE ROW('
                        f'"min", MIN({dax_col}), '
                        f'"max", MAX({dax_col}), '
                        f'"distinct", DISTINCTCOUNT({dax_col}))'
                    )
                    rows, err = self._graph.execute_dax_query(
                        workspace_id, dataset_id, dax, timeout=10,
                    )
                    if not err and rows:
                        row = rows[0]
                        mn = row.get('[min]', '?')
                        mx = row.get('[max]', '?')
                        dc = row.get('[distinct]', '?')
                        lines.append(f'  {safe_col}: range [{mn} – {mx}], {dc} distinct values')
                    else:
                        lines.append(f'  {safe_col}: (numeric, could not sample)')
                else:
                    # Text/date: get top 5 distinct values
                    dax = (
                        f'EVALUATE TOPN(5, DISTINCT(SELECTCOLUMNS('
                        f"'{table_name}', \"val\", {dax_col})))"
                    )
                    rows, err = self._graph.execute_dax_query(
                        workspace_id, dataset_id, dax, timeout=10,
                    )
                    if not err and rows:
                        vals = [str(r.get('[val]', '')) for r in rows[:5]]
                        preview = ', '.join(f'"{v}"' for v in vals)
                        lines.append(f'  {safe_col}: sample values → {preview}')
                    else:
                        lines.append(f'  {safe_col}: (text, could not sample)')
            except Exception:
                lines.append(f'  {safe_col}: (sample failed)')

    def _resolve_visual_fields(
        self,
        visual_type: str,
        user_fields: Dict[str, str],
        table_name: str,
        project_dir: Path,
        workspace_id: str = '',
        dataset_id: str = '',
        instruction: str = '',
    ) -> tuple:
        """Use the LLM + semantic model to intelligently pick table, fields, and title.

        If the user already provided explicit fields and table, still calls
        the LLM for a title suggestion.  Otherwise, reads the TMDL files and
        asks the LLM to select the best table, field mappings, and a concise
        title for the requested visual type.

        When ``FABRIC_DAX_SAMPLING_ENABLED=True`` and workspace/dataset IDs
        are available, also queries the live dataset for sample values so the
        LLM can make data-informed decisions.

        Returns (fields_dict, table_name, title).
        """
        import json as _json

        # Scan the TMDL files to build a model summary
        model_summary = self._summarise_tmdl(project_dir)

        if user_fields and table_name and not model_summary:
            return user_fields, table_name, ''

        # Optional: sample live data values via DAX
        data_sample = self._sample_dataset_values(
            workspace_id, dataset_id, model_summary,
        ) if model_summary else ''

        prompt = (
            'You are a Power BI data-modelling expert. '
            'Given the semantic model below and the user\'s request, pick:\n'
            '1. The best TABLE to use (from the model)\n'
            '2. The FIELDS to bind to each visual role\n'
            '3. A short, descriptive TITLE for the visual (e.g. '
            '"Revenue by Region", "Top 10 Doctors by Experience")\n\n'
            'Rules:\n'
            '- For pie/donut charts: pick a text column for "category" and a '
            'numeric column for "y" (or count).\n'
            '- For bar/column charts: "category" (text) and "y" (numeric).\n'
            '- For line charts: "category" (date or text) and "y" (numeric).\n'
            '- For cards/KPIs: "y" (numeric).\n'
            '- For tables: pick several interesting columns.\n'
            '- Prefer user-facing columns (names, descriptions) over IDs.\n'
            '- If the user mentions a topic (e.g. "doctors"), pick the '
            'matching table (e.g. DimDoctor).\n'
            '- Prefer columns with LOW cardinality for categories (fewer '
            'distinct values = better pie/bar grouping).\n'
            '- Avoid columns with very HIGH cardinality (like IDs) for '
            'category axes.\n'
            '- Title should be concise (3-7 words), describe what the visual shows.\n'
            '- If existing visuals are listed below, check the user\'s '
            'instruction carefully: if they say "same data", "same fields", '
            '"matching", or similar, REUSE the same table and columns from the '
            'referenced existing visual. Otherwise, pick DIFFERENT '
            'columns/measures to avoid duplicating what is already shown.\n\n'
            'Respond ONLY with a JSON object:\n'
            '{"table": "TableName", "fields": {"role": "ColumnName", ...}, '
            '"title": "Short Descriptive Title"}\n'
        )

        # Summarise existing visuals on the page so the LLM can reference them
        existing_summary = self._summarise_existing_visuals(project_dir)

        user_msg = ''
        if instruction:
            user_msg += f'User instruction: {instruction}\n\n'
        user_msg += (
            f'Visual type: {visual_type}\n'
            f'User-specified table: {table_name or "(none)"}\n'
            f'User-specified fields: {_json.dumps(user_fields) if user_fields else "(none)"}\n\n'
            f'Semantic model:\n{model_summary}'
        )
        if existing_summary:
            user_msg += f'\n\nExisting visuals on the report:\n{existing_summary}'
        if data_sample:
            user_msg += f'\n{data_sample}'

        # Inject relevant learned skills
        if self._skill_library:
            skill_context = f'{visual_type} {table_name} {" ".join((user_fields or {}).values())}'
            relevant_skills = self._skill_library.query(skill_context, max_skills=3)
            skills_text = self._skill_library.format_for_prompt(relevant_skills)
            if skills_text:
                user_msg += f'\n\n{skills_text}'

        raw = self._llm_call(prompt, user_msg)
        try:
            # Extract JSON from response (may have markdown fences)
            raw = raw.strip()
            if raw.startswith('```'):
                raw = raw.split('\n', 1)[-1].rsplit('```', 1)[0].strip()
            parsed = _json.loads(raw)
            if not isinstance(parsed, dict):
                raise TypeError(f'Expected dict from LLM, got {type(parsed).__name__}')
            resolved_table = parsed.get('table', '') or table_name
            resolved_fields = parsed.get('fields', {}) or user_fields or {}
            resolved_title = parsed.get('title', '') or ''
            logger.info(
                'LLM field resolution: table=%s fields=%s title=%s',
                resolved_table, resolved_fields, resolved_title,
            )
            return resolved_fields, resolved_table, resolved_title
        except (_json.JSONDecodeError, KeyError, TypeError):
            logger.warning('LLM field resolution failed, falling back to auto-detect')

        # Auto-detect fields from the TMDL model when LLM is unavailable
        return self._auto_detect_fields(
            visual_type, user_fields, table_name, model_summary, project_dir,
        )

    def _auto_detect_fields(
        self,
        visual_type: str,
        user_fields: Dict[str, str],
        table_name: str,
        model_summary: str,
        project_dir: Path,
    ) -> tuple:
        """Auto-detect fields from the TMDL model when LLM is unavailable.

        First tries to reuse fields from existing visuals (for "same data"
        requests).  Falls back to picking columns from the TMDL model summary.
        Only uses actual COLUMNS (not measures) for field bindings.
        """
        import re as _re

        if user_fields and table_name:
            return user_fields, table_name, ''

        # Try to reuse fields from existing visuals on the page.
        # Parse lines like: pieChart (Category=Region, Y=Revenue)
        existing = self._summarise_existing_visuals(project_dir)
        if existing:
            for line in existing.split('\n'):
                # Extract role=Column pairs from parenthesised section
                paren = _re.search(r'\(([^)]+)\)', line)
                if not paren:
                    continue
                reused: Dict[str, str] = {}
                for pair in paren.group(1).split(','):
                    pair = pair.strip()
                    if '=' in pair:
                        role, col = pair.split('=', 1)
                        reused[role.strip().lower()] = col.strip()
                if reused:
                    # Determine the table from the queryRef (Table.Column)
                    reused_table = table_name
                    for pair in paren.group(1).split(','):
                        if '.' in pair:
                            candidate = pair.split('=')[-1].strip().rsplit('.', 1)
                            if len(candidate) == 2:
                                reused_table = candidate[0]
                                break
                    # Normalise roles to 'category' and 'y'
                    fields: Dict[str, str] = {}
                    for role, col in reused.items():
                        if role in ('category', 'x', 'axis'):
                            fields['category'] = col
                        elif role in ('y', 'values', 'value', 'size'):
                            fields['y'] = col
                        else:
                            fields[role] = col
                    if fields:
                        title = f'{visual_type.title()} - Same Data'
                        logger.info(
                            'Reusing fields from existing visual: table=%s fields=%s',
                            reused_table, fields,
                        )
                        return fields, reused_table or table_name, title

        # Parse model_summary to find tables and COLUMNS ONLY (skip measures)
        tables: Dict[str, Dict[str, list]] = {}
        current_table = ''
        for line in model_summary.splitlines():
            line = line.strip()
            if line.startswith('Table: '):
                current_table = line[7:].strip()
                tables[current_table] = {'text': [], 'numeric': []}
            elif current_table and line.startswith('- '):
                col_info = line[2:].strip()
                col_name = col_info.split(' (')[0].strip() if ' (' in col_info else col_info
                lower = col_info.lower()
                # Skip measures — they can't be used as column bindings
                if 'measure' in lower:
                    continue
                if any(t in lower for t in ('int', 'decimal', 'double', 'currency', 'numeric')):
                    tables[current_table]['numeric'].append(col_name)
                else:
                    tables[current_table]['text'].append(col_name)

        if not tables:
            return user_fields or {}, table_name, ''

        # Pick the best table: prefer user-specified, else one with most columns
        chosen_table = table_name
        if not chosen_table or chosen_table not in tables:
            chosen_table = max(tables, key=lambda t: len(tables[t]['text']) + len(tables[t]['numeric']))

        cols = tables[chosen_table]
        fields = {}
        vt = visual_type.lower()

        # Filter out ID columns for category
        text_cols = [c for c in cols['text'] if not c.lower().endswith('id') and not c.lower().endswith('key')]
        if not text_cols:
            text_cols = cols['text']

        if any(t in vt for t in ('pie', 'donut', 'bar', 'column', 'line')):
            if text_cols:
                fields['category'] = text_cols[0]
            if cols['numeric']:
                fields['y'] = cols['numeric'][0]
        elif any(t in vt for t in ('card', 'kpi')):
            if cols['numeric']:
                fields['y'] = cols['numeric'][0]
        else:
            all_cols = text_cols + cols['numeric']
            for i, c in enumerate(all_cols[:4]):
                fields[f'col{i+1}'] = c

        title = f'{visual_type.title()} - {chosen_table}'
        logger.info(
            'Auto-detected fields: table=%s fields=%s title=%s',
            chosen_table, fields, title,
        )
        return fields or user_fields or {}, chosen_table, title

    @staticmethod
    def _summarise_tmdl(project_dir: Path) -> str:
        """Build a compact text summary of the TMDL semantic model."""
        lines: List[str] = []
        for sm_dir in project_dir.glob('*.SemanticModel'):
            tables_dir = sm_dir / 'definition' / 'tables'
            if not tables_dir.exists():
                continue
            for tmdl_file in sorted(tables_dir.glob('*.tmdl')):
                table_name = tmdl_file.stem
                # Skip internal PBI tables
                if table_name.startswith('DateTableTemplate_') or table_name.startswith('LocalDateTable_'):
                    continue
                columns: List[str] = []
                try:
                    content = tmdl_file.read_text(encoding='utf-8')
                    for line in content.splitlines():
                        stripped = line.strip()
                        if stripped.startswith('column '):
                            col_name = stripped.split(' ', 1)[1].strip()
                            columns.append(col_name)
                        elif stripped.startswith('dataType:'):
                            dtype = stripped.split(':', 1)[1].strip()
                            if columns:
                                columns[-1] += f' ({dtype})'
                        elif stripped.startswith('measure '):
                            mname = stripped.split(' ', 1)[1].strip()
                            columns.append(f'{mname} [measure]')
                except OSError:
                    continue
                lines.append(f'Table: {table_name}')
                for c in columns:
                    lines.append(f'  - {c}')
        return '\n'.join(lines)

    @staticmethod
    def _summarise_existing_visuals(project_dir: Path) -> str:
        """Read existing visuals from the PBIP structure and summarise them.

        Returns a compact text like:
          - Page "Overview": pieChart (Category=Region, Y=Revenue), card (Y=TotalSales)
        so the LLM can avoid picking the same fields for new visuals.
        """
        import json as _json

        lines: List[str] = []
        for report_dir in project_dir.glob('*.Report'):
            pages_dir = report_dir / 'definition' / 'pages'
            pages_meta = pages_dir / 'pages.json'
            if not pages_meta.exists():
                continue
            try:
                page_order = _json.loads(
                    pages_meta.read_text(encoding='utf-8'),
                ).get('pageOrder', [])
            except (OSError, _json.JSONDecodeError):
                continue

            for page_id in page_order:
                page_json = pages_dir / page_id / 'page.json'
                if not page_json.exists():
                    continue
                try:
                    page_data = _json.loads(page_json.read_text(encoding='utf-8'))
                except (OSError, _json.JSONDecodeError):
                    continue
                page_name = page_data.get('displayName', page_id)

                visuals_info: List[str] = []
                visuals_dir = pages_dir / page_id / 'visuals'
                if not visuals_dir.exists():
                    continue
                for vj in sorted(visuals_dir.glob('*/visual.json')):
                    try:
                        vdata = _json.loads(vj.read_text(encoding='utf-8'))
                    except (OSError, _json.JSONDecodeError):
                        continue
                    vis = vdata.get('visual', {})
                    vtype = vis.get('visualType', '?')
                    # Modern PBIR stores projections under
                    # visual.query.queryState. Legacy PBIP occasionally has
                    # them at vis.projections. Accept either.
                    query_state = (vis.get('query') or {}).get('queryState') or {}
                    projs = query_state or vis.get('projections') or {}
                    field_parts = []
                    import re as _re_local
                    for role, role_data in projs.items():
                        bindings = role_data
                        if isinstance(role_data, dict):
                            bindings = role_data.get('projections') or []
                        if not isinstance(bindings, list):
                            continue
                        for b in bindings:
                            if not isinstance(b, dict):
                                continue
                            qr = b.get('queryRef', '') or ''
                            # Strip aggregation wrappers (Sum(T.C) → T.C)
                            # so downstream regex parsers that assume flat
                            # Table.Column format keep working.
                            agg_match = _re_local.match(r'^\w+\((.+)\)$', qr)
                            if agg_match:
                                qr = agg_match.group(1)
                            if qr:
                                field_parts.append(f'{role}={qr}')
                    fields_str = ', '.join(field_parts) if field_parts else ''
                    desc = f'{vtype}' + (f' ({fields_str})' if fields_str else '')
                    # Also extract title if present
                    title_text = ''
                    objs = vdata.get('objects', {})
                    title_obj = objs.get('title', {})
                    if isinstance(title_obj, dict):
                        text_entries = title_obj.get('text', [])
                        if isinstance(text_entries, list) and text_entries:
                            val = text_entries[0].get('value', '')
                            if isinstance(val, str) and val.startswith("'"):
                                title_text = val.strip("'")
                    if title_text:
                        desc += f' "{title_text}"'
                    visuals_info.append(desc)

                if visuals_info:
                    lines.append(f'- Page "{page_name}": {", ".join(visuals_info)}')

        return '\n'.join(lines)

    def _quality_control_visual(
        self,
        workspace_id: str,
        report_id: str,
        create_result: Dict[str, Any],
        session_key: str,
    ) -> str:
        """Pull the report back from Fabric and verify the visual was created.

        Returns a QC status string (empty if all good, warning if issues found).
        """
        import json as _json
        import base64
        import time as _time

        if not self._graph:
            return ''

        # Brief grace period after the push: gives Fabric's backend a moment
        # to fully commit the write before we read it back, and prevents the
        # immediate post-write read from hitting a stale keep-alive socket.
        _time.sleep(2)

        try:
            parts, err = self._graph.pull_fabric_item_definition(
                workspace_id, report_id, item_type='reports',
            )
            if err:
                return f'\u26a0\ufe0f QC Warning: Could not verify — {err}'

            expected_type = create_result.get('visual_type', '')
            visual_found = False
            visual_has_config = False
            total_visuals = 0

            # Scan for modern PBIR visual files first: every file matching
            # ``definition/pages/{pid}/visuals/{vid}/visual.json`` is a visual.
            modern_visuals_seen = False
            for p in parts:
                path = p.get('path', '')
                if not path.endswith('/visual.json'):
                    continue
                if '/visuals/' not in path or 'definition/pages/' not in path:
                    continue
                modern_visuals_seen = True
                total_visuals += 1
                try:
                    vj = _json.loads(base64.b64decode(p['payload']).decode('utf-8'))
                except Exception:
                    continue
                visual_block = vj.get('visual') or {}
                vtype = visual_block.get('visualType', '')
                if vtype == expected_type:
                    visual_found = True
                    qstate = (visual_block.get('query') or {}).get('queryState') or {}
                    if qstate:
                        visual_has_config = True

            # Legacy PBIR fallback: if no modern visuals were found, inspect
            # ``report.json.sections[].visualContainers``.
            if not modern_visuals_seen:
                for p in parts:
                    path = p.get('path', '')
                    if path != 'report.json' and path != 'definition/report.json':
                        continue
                    rj = _json.loads(base64.b64decode(p['payload']).decode('utf-8'))
                    for section in rj.get('sections', []):
                        for vc in section.get('visualContainers', []):
                            total_visuals += 1
                            cfg_str = vc.get('config', '')
                            if not cfg_str:
                                continue
                            try:
                                cfg = _json.loads(cfg_str)
                            except _json.JSONDecodeError:
                                continue
                            sv = cfg.get('singleVisual', {})
                            vtype = sv.get('visualType', '')
                            projections = sv.get('projections', {})
                            if vtype == expected_type:
                                visual_found = True
                                if projections:
                                    visual_has_config = True

            if not visual_found:
                return (
                    f'\u26a0\ufe0f **QC Warning:** The {expected_type} was pushed but '
                    f'Fabric may not have saved it correctly. Try refreshing the '
                    f'report in Power BI. ({total_visuals} total visuals found.)'
                )
            if visual_found and not visual_has_config:
                return (
                    f'\u26a0\ufe0f **QC Note:** The {expected_type} was created but '
                    f'field projections may need manual adjustment in Power BI. '
                    f'Open the report and check the field bindings.'
                )
            if visual_found and visual_has_config:
                if self._messenger:
                    self._messenger.send_text(
                        session_key,
                        f'\u2705 Quality check passed — {expected_type} with fields verified in Fabric.',
                    )
                return ''  # All good
        except Exception as exc:
            logger.warning('QC check failed: %s', exc)

        return ''

    def _resolve_local_project(self, project_id: str) -> Optional[Path]:
        """Try to resolve a local managed project root. Returns None if not found."""
        resolved = (project_id or '').strip()
        if not resolved:
            return None

        project_service = get_managed_project_service()
        try:
            return project_service.project_root(resolved)
        except Exception:
            return None

    def _ensure_report_pages(self, report_dir: Path):
        """Convert PBIR report.json sections into PBIP pages structure.

        Fabric returns reports in PBIR format (report.json with a ``sections``
        array).  ``ReportEditorService.create_visual()`` expects the PBIP
        layout: ``definition/pages/pages.json`` plus per-page directories.

        This method bridges the gap by reading the sections and creating the
        corresponding pages structure, including any visuals already present.
        """
        import json
        import secrets as _secrets

        pages_dir = report_dir / 'definition' / 'pages'
        pages_json = pages_dir / 'pages.json'

        if pages_json.exists():
            return  # Already in PBIP format

        # Locate report.json (Fabric puts it at root level)
        report_json_path = report_dir / 'report.json'
        if not report_json_path.exists():
            report_json_path = report_dir / 'definition' / 'report.json'

        sections = []
        if report_json_path.exists():
            try:
                rj = json.loads(report_json_path.read_text(encoding='utf-8'))
                sections = rj.get('sections') or []
            except (json.JSONDecodeError, OSError):
                pass

        pages_dir.mkdir(parents=True, exist_ok=True)

        if sections:
            # Convert each PBIR section into a PBIP page directory
            page_order = []
            for section in sections:
                page_id = section.get('name') or _secrets.token_hex(8)
                page_order.append(page_id)
                page_dir = pages_dir / page_id
                page_dir.mkdir(parents=True, exist_ok=True)

                # Write page.json with section metadata
                page_meta: Dict[str, Any] = {
                    'displayName': section.get('displayName') or section.get('name') or 'Page',
                }
                if section.get('displayOption') is not None:
                    page_meta['displayOption'] = section['displayOption']
                if section.get('height') is not None:
                    page_meta['height'] = section['height']
                if section.get('width') is not None:
                    page_meta['width'] = section['width']
                # Sensible defaults when Fabric doesn't supply dimensions
                page_meta.setdefault('height', 720.00)
                page_meta.setdefault('width', 1280.00)

                (page_dir / 'page.json').write_text(
                    json.dumps(page_meta, indent=2), encoding='utf-8',
                )

                # Extract existing visuals from section
                visuals_dir = page_dir / 'visuals'
                visuals_dir.mkdir(exist_ok=True)
                for vc in section.get('visualContainers') or []:
                    vid = vc.get('name') or _secrets.token_hex(10)
                    vdir = visuals_dir / vid
                    vdir.mkdir(parents=True, exist_ok=True)
                    (vdir / 'visual.json').write_text(
                        json.dumps(vc, indent=2), encoding='utf-8',
                    )

            pages_json.write_text(json.dumps({
                'pageOrder': page_order,
            }), encoding='utf-8')
        else:
            # No sections at all — create a blank default page
            page_id = _secrets.token_hex(8)
            page_dir = pages_dir / page_id
            page_dir.mkdir(parents=True, exist_ok=True)
            (page_dir / 'visuals').mkdir(exist_ok=True)

            pages_json.write_text(json.dumps({
                'pageOrder': [page_id],
            }), encoding='utf-8')
            (page_dir / 'page.json').write_text(json.dumps({
                'displayName': 'Page 1',
                'displayOption': 1,
                'height': 720.00,
                'width': 1280.00,
            }), encoding='utf-8')

    @staticmethod
    def _pbip_visual_to_pbir_container(visual_data: Dict[str, Any]) -> Dict[str, Any]:
        """Convert a PBIP visual.json object to a PBIR visualContainer.

        PBIP stores visuals as structured JSON objects with ``position``,
        ``visual.query.queryState``, etc.  PBIR (Fabric ``report.json``)
        expects flat position fields and **stringified** ``config``, ``query``,
        and ``filters`` values.

        If the visual already looks like PBIR format (has ``config`` as a
        string), it is returned as-is.
        """
        import json as _json

        # Already in PBIR format (original visual from Fabric, not modified)
        if isinstance(visual_data.get('config'), str):
            return visual_data

        position = visual_data.get('position') or {}
        visual_block = visual_data.get('visual') or {}
        visual_name = visual_data.get('name') or ''

        # --- config (stringified) ---
        config_obj: Dict[str, Any] = {
            'name': visual_name,
            'layouts': [{'id': 0, 'position': {
                'x': float(position.get('x', 0)),
                'y': float(position.get('y', 0)),
                'z': float(position.get('z', 0)),
                'width': float(position.get('width', 300)),
                'height': float(position.get('height', 200)),
                'tabOrder': float(position.get('tabOrder', 0)),
            }}],
            'singleVisual': {
                'visualType': visual_block.get('visualType', 'columnChart'),
            },
        }
        if visual_block.get('drillFilterOtherVisuals') is not None:
            config_obj['singleVisual']['drillFilterOtherVisuals'] = visual_block['drillFilterOtherVisuals']

        query_state = (visual_block.get('query') or {}).get('queryState') or {}
        if query_state:
            # Build projections mapping: role → [queryRef, ...] for the config
            projections_map: Dict[str, List[Dict[str, str]]] = {}
            proj_index = 0
            binding_projections: List[int] = []
            for role, role_data in query_state.items():
                role_refs = []
                for proj in role_data.get('projections') or []:
                    qr = proj.get('queryRef', '')
                    role_refs.append({'queryRef': qr})
                    binding_projections.append(proj_index)
                    proj_index += 1
                projections_map[role] = role_refs

            config_obj['singleVisual']['projections'] = projections_map
            # prototypeQuery must be at the config root (sibling of singleVisual),
            # not nested inside singleVisual — Fabric uses it to resolve data bindings
            config_obj['prototypeQuery'] = (
                ServiceRunner._build_pbir_query(visual_block, query_state)
            )

        # Carry over visual formatting objects (colors, title, legend, etc.)
        if visual_block.get('objects'):
            config_obj['singleVisual']['objects'] = visual_block['objects']

        # --- query (stringified) ---
        query_str = ''
        if query_state:
            query_obj = ServiceRunner._build_pbir_query(visual_block, query_state)
            semantic_cmd = {
                'SemanticQueryDataShapeCommand': {
                    'Query': query_obj,
                    'Binding': {
                        'Primary': {'Groupings': [{'Projections': binding_projections}]},
                        'DataReduction': {'DataVolume': 4, 'Primary': {'Top': {'Count': 1000}}},
                        'Version': 1,
                    },
                },
            }
            query_str = _json.dumps({'Commands': [semantic_cmd]})

        # --- Build the PBIR container ---
        container: Dict[str, Any] = {
            'x': float(position.get('x', 0)),
            'y': float(position.get('y', 0)),
            'z': float(position.get('z', 0)),
            'width': float(position.get('width', 300)),
            'height': float(position.get('height', 200)),
            'config': _json.dumps(config_obj),
            'filters': '[]',
            'query': query_str,
        }
        if position.get('tabOrder') is not None:
            container['tabOrder'] = float(position['tabOrder'])

        return container

    @staticmethod
    def _build_pbir_query(
        visual_block: Dict[str, Any], query_state: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Build a PBIR-format semantic query from PBIP queryState.

        PBIP projections use ``queryRef`` like ``DimDoctor.DoctorName`` or
        ``Sum(DimDoctor.ExperienceYears)``.  This translates them into
        PBIR ``From``/``Select`` structures with short source aliases.
        """
        import re as _re

        from_entities: List[Dict[str, Any]] = []
        select_items: List[Dict[str, Any]] = []
        seen_entities: Dict[str, str] = {}  # entity → alias

        for _role, role_data in query_state.items():
            for proj in role_data.get('projections') or []:
                q_ref = proj.get('queryRef', '')

                # Detect aggregation: "Sum(Table.Column)" pattern
                agg_match = _re.match(r'(\w+)\((.+)\)$', q_ref)
                if agg_match:
                    agg_name = agg_match.group(1)
                    inner = agg_match.group(2)
                    if '.' in inner:
                        entity, col = inner.split('.', 1)
                    else:
                        entity, col = '', inner
                    is_agg = True
                else:
                    # Plain "Table.Column"
                    if '.' in q_ref:
                        entity, col = q_ref.split('.', 1)
                    else:
                        entity, col = '', q_ref
                    agg_name = ''
                    is_agg = False

                # Ensure entity is in From clause
                if entity and entity not in seen_entities:
                    alias = chr(ord('a') + len(seen_entities))
                    seen_entities[entity] = alias
                    from_entities.append({
                        'Name': alias,
                        'Entity': entity,
                        'Type': 0,
                    })

                alias = seen_entities.get(entity, 'a')

                if is_agg:
                    select_items.append({
                        'Aggregation': {
                            'Expression': {
                                'Column': {
                                    'Expression': {'SourceRef': {'Source': alias}},
                                    'Property': col,
                                },
                            },
                            'Function': ServiceRunner._agg_function_id(agg_name),
                        },
                        'Name': q_ref,
                    })
                else:
                    select_items.append({
                        'Column': {
                            'Expression': {'SourceRef': {'Source': alias}},
                            'Property': col,
                        },
                        'Name': q_ref,
                    })

        return {
            'From': from_entities,
            'Select': select_items,
            'Where': [],
        }

    @staticmethod
    def _agg_function_id(agg_name: str) -> int:
        """Map Power BI aggregation name to PBIR function ID."""
        mapping = {
            'sum': 0, 'avg': 1, 'average': 1, 'count': 2,
            'min': 3, 'max': 4, 'countnonnull': 5,
            'median': 6, 'standarddeviation': 7, 'variance': 8,
        }
        return mapping.get((agg_name or '').lower(), 0)

    @staticmethod
    def _sync_pages_to_report_json(report_dir: Path):
        """Merge PBIP pages structure back into PBIR report.json sections.

        Fabric stores reports in one of two formats:

        1. **Legacy PBIR** — ``report.json`` at the report root with a
           ``sections`` array holding stringified visual containers.  There is
           no ``definition/pages/`` tree.  We convert this to a PBIP-style
           pages directory via ``_ensure_report_pages`` so ``create_visual``
           can write into it, then this method converts the pages back into
           the ``sections`` array and deletes the temporary pages directory.

        2. **Modern PBIR** — ``definition/report.json`` (no ``sections`` key)
           with a full ``definition/pages/{pageId}/visuals/{visualId}/visual.json``
           tree.  This is exactly the format our ``create_visual`` emits, so
           there is nothing to sync — we MUST preserve the pages directory
           untouched so the newly created visual.json is pushed back to
           Fabric.  Running the legacy conversion here destroys both the
           existing visuals (removed from disk) and the new one.
        """
        import json

        # Prefer the modern location first, fall back to legacy.
        modern_report_json = report_dir / 'definition' / 'report.json'
        legacy_report_json = report_dir / 'report.json'
        if modern_report_json.exists():
            report_json_path = modern_report_json
        elif legacy_report_json.exists():
            report_json_path = legacy_report_json
        else:
            return

        try:
            rj = json.loads(report_json_path.read_text(encoding='utf-8'))
        except (json.JSONDecodeError, OSError):
            return

        # Detect modern PBIR: the authoritative visual store is the
        # definition/pages/ tree, not a ``sections`` array.  ``create_visual``
        # already wrote the new visual.json into the correct place, so we must
        # NOT touch either report.json or the pages directory here.
        is_modern_pbir = (
            'sections' not in rj
            or report_json_path == modern_report_json
        )
        if is_modern_pbir:
            logger.info(
                'Modern PBIR detected at %s — skipping legacy sections sync',
                report_json_path,
            )
            return

        pages_dir = report_dir / 'definition' / 'pages'
        pages_json = pages_dir / 'pages.json'
        if not pages_json.exists():
            return

        pages_payload = json.loads(pages_json.read_text(encoding='utf-8'))
        page_order = pages_payload.get('pageOrder') or []

        # Build a lookup of existing sections by name
        old_sections = {s.get('name'): s for s in rj.get('sections') or []}

        new_sections = []
        for pid in page_order:
            page_dir = pages_dir / pid
            page_json_path = page_dir / 'page.json'
            page_meta = {}
            if page_json_path.exists():
                page_meta = json.loads(page_json_path.read_text(encoding='utf-8'))

            # Start from the original section data (preserves config, filters, etc.)
            section = dict(old_sections.get(pid, {}))
            section['name'] = pid
            section['displayName'] = page_meta.get('displayName') or section.get('displayName') or pid
            if page_meta.get('height') is not None:
                section['height'] = page_meta['height']
            if page_meta.get('width') is not None:
                section['width'] = page_meta['width']

            # Rebuild visualContainers — convert PBIP visuals to PBIR format
            visuals_dir = page_dir / 'visuals'
            containers = []
            if visuals_dir.exists():
                for vdir in sorted(visuals_dir.iterdir()):
                    vj = vdir / 'visual.json'
                    if vj.exists():
                        pbip_data = json.loads(vj.read_text(encoding='utf-8'))
                        pbir_container = ServiceRunner._pbip_visual_to_pbir_container(pbip_data)
                        containers.append(pbir_container)
            section['visualContainers'] = containers
            new_sections.append(section)

        rj['sections'] = new_sections
        report_json_path.write_text(json.dumps(rj, indent=2), encoding='utf-8')

        # Remove the temporary pages directory so _collect_fabric_parts
        # only sends the original PBIR file structure
        shutil.rmtree(pages_dir, ignore_errors=True)
        # Also clean up the definition dir if it's now empty
        defn_dir = report_dir / 'definition'
        if defn_dir.exists() and not any(defn_dir.iterdir()):
            defn_dir.rmdir()

    @staticmethod
    def _collect_fabric_parts(item_dir: Path) -> List[Dict[str, str]]:
        """Collect all files in an item directory as Fabric definition parts."""
        import base64
        parts: List[Dict[str, str]] = []
        for file_path in sorted(item_dir.rglob('*')):
            if file_path.is_dir():
                continue
            rel = file_path.relative_to(item_dir).as_posix()
            content = file_path.read_bytes()
            parts.append({
                'path': rel,
                'payload': base64.b64encode(content).decode('ascii'),
                'payloadType': 'InlineBase64',
            })
        return parts

    def _save_rollback_snapshot(
        self,
        session_key: str,
        workspace_id: str,
        report_id: str,
        report_name: str,
        report_parts: List[Dict[str, str]],
    ) -> None:
        """Save a copy of the report definition before modifications.

        The snapshot is stored in the data directory under
        ``fabric-snapshots/<report_id>/``.  Only the most recent snapshot
        per report is kept.  Call ``rollback_last_change()`` to restore it.
        """
        import json as _json

        snapshot_dir = Path(settings.app_data_path) / 'fabric-snapshots' / report_id
        snapshot_dir.mkdir(parents=True, exist_ok=True)

        # Write parts as JSON
        snapshot_path = snapshot_dir / 'snapshot.json'
        snapshot_path.write_text(_json.dumps({
            'workspace_id': workspace_id,
            'report_id': report_id,
            'report_name': report_name,
            'session_key': session_key,
            'parts': report_parts,
        }, indent=2), encoding='utf-8')

        # Save the reference in session for easy access
        self._sessions.update(session_key, last_artifacts={
            'rollback_snapshot_path': str(snapshot_path),
            'rollback_report_id': report_id,
            'rollback_workspace_id': workspace_id,
            'rollback_report_name': report_name,
        })
        logger.info('Saved rollback snapshot for report %s at %s', report_name, snapshot_path)

    def rollback_last_change(self, session_key: str) -> str:
        """Restore the last Fabric report to its pre-edit state.

        Reads the saved snapshot and pushes it back to Fabric, effectively
        undoing the last visual creation or report modification.
        """
        import json as _json

        if not self._graph:
            return 'No Fabric connection available.'

        session = self._sessions.get(session_key) or {}
        last = session.get('last_artifacts', {}) if isinstance(session.get('last_artifacts'), dict) else {}
        snapshot_path = last.get('rollback_snapshot_path', '')

        if not snapshot_path or not Path(snapshot_path).exists():
            return 'No rollback snapshot available. Cannot undo.'

        try:
            snapshot = _json.loads(Path(snapshot_path).read_text(encoding='utf-8'))
            workspace_id = snapshot['workspace_id']
            report_id = snapshot['report_id']
            report_name = snapshot.get('report_name', 'report')
            parts = snapshot['parts']

            if self._messenger:
                self._messenger.send_text(
                    session_key,
                    f'\u23ea Rolling back **{report_name}** to previous state...',
                )

            push_err = self._graph.push_fabric_item_definition(
                workspace_id, report_id, 'reports', parts,
            )
            if push_err:
                return f'Rollback failed: {push_err}'

            # Remove the snapshot after successful rollback
            Path(snapshot_path).unlink(missing_ok=True)

            # Invalidate cached report definition
            self._invalidate_report_cache(workspace_id, report_id)

            # Learn from the rollback — record what went wrong
            if self._skill_library:
                self._skill_library.capture_from_rollback(
                    report_name=report_name,
                    visual_type=last.get('last_visual_type', ''),
                    last_action=f'visual edit on {report_name}',
                )

            return (
                f'Report **{report_name}** has been rolled back to its '
                f'previous state. The last changes have been undone.'
            )
        except Exception as exc:
            logger.error('Rollback failed: %s', exc)
            return f'Rollback failed: {exc}'

    @staticmethod
    def _get_guidelines_advice(visual_type: str) -> str:
        """Query the RAG agent for design guidelines."""
        try:
            from src.company_assistant.agents import DashboardGuidelinesRAGAgent
            rag = DashboardGuidelinesRAGAgent()
            rag_result = rag.query(query_text=f'{visual_type} visual design layout styling')
            rag_matches = rag_result.get('matches', [])
            if rag_matches:
                return '\n'.join(m.get('excerpt', '') for m in rag_matches[:2])
        except Exception:
            pass
        return ''

    @staticmethod
    def _get_brand_design_style() -> Dict[str, Any]:
        """Query the RAG agent for the brand design system and parse into a style dict.

        Reads the brand_design_system guideline document and extracts
        structured color palette, font, and formatting rules that can be
        passed to ``ReportEditorService.create_visual(style=...)``.
        """
        import re as _re

        style: Dict[str, Any] = {}
        try:
            from src.company_assistant.agents import DashboardGuidelinesRAGAgent
            rag = DashboardGuidelinesRAGAgent()
            # Fetch brand design chunks with a targeted query
            rag_result = rag.query(
                query_text='color palette title legend font axis data labels brand',
                max_chunks=6,
            )
            rag_matches = rag_result.get('matches', [])
            if not rag_matches:
                return style

            text = '\n'.join(m.get('excerpt', '') for m in rag_matches)

            # --- Parse chart series colors ---
            hex_pattern = _re.compile(r'#[0-9A-Fa-f]{6}')
            # Look for the "Chart Series Colors" section
            series_block = ''
            for line in text.split('\n'):
                low = line.lower()
                if 'series' in low or 'first series' in low or 'second series' in low:
                    series_block += line + '\n'
                # Also capture numbered list items with hex colors
                if _re.match(r'^\d+\.', line.strip()) and hex_pattern.search(line):
                    series_block += line + '\n'
            series_colors = hex_pattern.findall(series_block)
            if series_colors:
                style['colors'] = series_colors
            elif not series_colors:
                # Fallback: grab all hex colors mentioned after "Chart Series"
                all_colors = hex_pattern.findall(text)
                if len(all_colors) >= 3:
                    # Skip the first few (likely primary/header colors) and take the series
                    style['colors'] = all_colors[:6]

            # --- Parse title formatting ---
            for line in text.split('\n'):
                low = line.lower().strip('- *')
                if 'font family' in low and 'title' not in low:
                    continue  # skip non-title font lines here
                if 'title' in low or 'visual titles' in low:
                    fonts = _re.findall(r'Segoe UI\s*\w*|Arial\s*\w*|Calibri\s*\w*', line, _re.IGNORECASE)
                    if fonts:
                        style.setdefault('title_font', fonts[0].strip())
                    sizes = _re.findall(r'(\d+)pt', line)
                    if sizes and 'title' in low and 'page' not in low:
                        style.setdefault('title_size', int(sizes[0]))
                    color_match = hex_pattern.search(line)
                    if color_match and 'color' in low:
                        style.setdefault('title_color', color_match.group())

            # --- Parse legend formatting ---
            for line in text.split('\n'):
                low = line.lower().strip('- *')
                if 'legend' not in low:
                    continue
                if 'position' in low:
                    for pos in ('Bottom', 'Top', 'Left', 'Right', 'TopLeft', 'TopRight'):
                        if pos.lower() in low:
                            style.setdefault('legend_position', pos)
                            break
                fonts = _re.findall(r'Segoe UI\s*\w*|Arial\s*\w*|Calibri\s*\w*', line, _re.IGNORECASE)
                if fonts and 'font' in low:
                    style.setdefault('legend_font', fonts[0].strip())
                sizes = _re.findall(r'(\d+)pt', line)
                if sizes and 'size' in low:
                    style.setdefault('legend_size', int(sizes[0]))
                color_match = hex_pattern.search(line)
                if color_match and 'color' in low:
                    style.setdefault('legend_color', color_match.group())

            # --- Parse axis formatting ---
            for line in text.split('\n'):
                low = line.lower().strip('- *')
                if 'axis' not in low:
                    continue
                fonts = _re.findall(r'Segoe UI\s*\w*|Arial\s*\w*|Calibri\s*\w*', line, _re.IGNORECASE)
                if fonts and ('label' in low or 'font' in low):
                    style.setdefault('axis_label_font', fonts[0].strip())
                sizes = _re.findall(r'(\d+)pt', line)
                if sizes:
                    style.setdefault('axis_label_size', int(sizes[0]))
                color_match = hex_pattern.search(line)
                if color_match and 'color' in low and 'grid' not in low:
                    style.setdefault('axis_label_color', color_match.group())

            # --- Parse data label rules ---
            for line in text.split('\n'):
                low = line.lower().strip('- *')
                if 'data label' not in low:
                    continue
                if 'show' in low and ('pie' in low or 'donut' in low or 'only' in low):
                    style['data_label_show'] = False  # off by default; create_visual enables per-type
                color_match = hex_pattern.search(line)
                if color_match and 'color' in low:
                    style.setdefault('data_label_color', color_match.group())
                sizes = _re.findall(r'(\d+)pt', line)
                if sizes:
                    style.setdefault('data_label_size', int(sizes[0]))

            # --- Parse KPI / card formatting ---
            for line in text.split('\n'):
                low = line.lower().strip('- *')
                if 'kpi' not in low and 'card' not in low:
                    continue
                color_match = hex_pattern.search(line)
                sizes = _re.findall(r'(\d+)pt', line)
                if 'value' in low:
                    if color_match:
                        style.setdefault('kpi_value_color', color_match.group())
                    if sizes:
                        style.setdefault('kpi_value_size', int(sizes[0]))
                elif 'label' in low:
                    if color_match:
                        style.setdefault('kpi_label_color', color_match.group())
                    if sizes:
                        style.setdefault('kpi_label_size', int(sizes[0]))

        except Exception as exc:
            logger.warning('Failed to parse brand design style: %s', exc)

        return style

    @staticmethod
    def _format_visual_result(result: Dict[str, Any], guidelines_advice: str) -> str:
        """Format the visual creation result for the user."""
        summary = result.get('summary', 'Visual created.')
        bound = result.get('bound_fields', [])
        parts = [f'**Visual created!**\n{summary}']
        if bound:
            parts.append(f'Fields: {", ".join(bound)}')
        styled = result.get('style_applied', False)
        if styled:
            parts.append('Brand styling: colors, title, and legend formatting applied from design guidelines.')
        if guidelines_advice:
            parts.append(f'\n**Design guidelines applied:**\n{guidelines_advice}')
        parts.append(
            '\nYou can add more visuals, change the layout, '
            'or say "change report" to modify existing visuals.'
        )
        return '\n'.join(parts)

    def create_custom_visual(
        self,
        session_key: str,
        visual_name: str,
        description: str,
        data_roles: Optional[List[Dict[str, str]]] = None,
    ) -> str:
        """Create a custom .pbiviz visual package."""
        from src.company_assistant.agents import CustomVisualAgent

        project_id = (settings.teams_bridge_default_project_id or '').strip()
        agent = CustomVisualAgent()
        try:
            result = agent.create_and_attach(
                project_id=project_id,
                request_text=description,
                visual_name=visual_name,
                description=description,
                data_roles=data_roles,
            )
        except Exception as exc:
            return f'Custom visual creation failed: {exc}'

        name = result.get('visual_name', visual_name)
        roles = result.get('data_roles', [])
        parts = [
            f'**Custom visual "{name}" created!**',
            f'Data roles: {", ".join(roles)}',
            result.get('result', ''),
            '\nThe visual source code has been generated with D3-based rendering.',
            'To use it in Power BI Desktop, compile with: `npm install && pbiviz package`',
        ]
        return '\n'.join(parts)

    # -- SharePoint agent ----------------------------------------------------

    def sharepoint_browse_files(
        self,
        session_key: str,
        folder_path: str = '',
        search_query: str = '',
    ) -> str:
        """Browse files on the configured SharePoint site."""
        if not self._graph:
            return 'SharePoint integration is not configured. Contact your admin.'

        site_id = settings.sharepoint_site_id or ''
        drive_id = settings.sharepoint_drive_id or ''
        if not site_id or not drive_id:
            return (
                'SharePoint site is not configured. '
                'Set SHAREPOINT_SITE_ID and SHAREPOINT_DRIVE_ID in the environment.'
            )

        if search_query:
            items, err = self._graph.search_drive_items(
                drive_id, search_query, limit=20,
            )
            if err:
                return f'Search failed: {err}'
            if not items:
                return f'No files found matching "{search_query}".'
        else:
            items, err = self._graph.list_drive_children(
                site_id, drive_id, folder_path=folder_path, limit=30,
            )
            if err:
                return f'Could not list files: {err}'
            if not items:
                label = f'folder "{folder_path}"' if folder_path else 'root folder'
                return f'No files found in {label}.'

        parts: List[str] = []
        if search_query:
            parts.append(f'**Search results for "{search_query}":**\n')
        elif folder_path:
            parts.append(f'**Files in /{folder_path}:**\n')
        else:
            parts.append('**Files on SharePoint:**\n')

        for item in items:
            name = item.get('name', '?')
            kind = item.get('kind', 'file')
            size = item.get('size', 0)
            icon = '\U0001F4C1' if kind == 'folder' else '\U0001F4C4'
            size_str = self._format_size(size) if kind == 'file' else ''
            line = f'- {icon} **{name}**'
            if size_str:
                line += f' ({size_str})'
            parts.append(line)

        parts.append(
            '\nTo use a file, say something like: '
            '"download Sales.xlsx from SharePoint and create a report from it"'
        )
        return '\n'.join(parts)

    def sharepoint_download_and_process(
        self,
        session_key: str,
        file_path: str,
        project_name: str = '',
    ) -> str:
        """Download a file from SharePoint and create a managed project from it."""
        if not self._graph:
            return 'SharePoint integration is not configured.'

        site_id = settings.sharepoint_site_id or ''
        drive_id = settings.sharepoint_drive_id or ''
        if not site_id or not drive_id:
            return 'SharePoint site is not configured.'

        # Download the file
        content = self._graph.download_file_from_sharepoint(site_id, drive_id, file_path)
        if not content:
            return f'Could not download "{file_path}" from SharePoint. Check the file path and try again.'

        # Save to temp file
        file_name = os.path.basename(file_path)
        display_name = project_name or os.path.splitext(file_name)[0]
        temp_dir = Path(tempfile.mkdtemp(prefix='sp-download-'))
        temp_file = temp_dir / file_name

        try:
            temp_file.write_bytes(content)

            # Infer schema
            schema_summary, staging_sql = infer_schema_and_staging_sql(temp_file)

            # Try to register as a managed project
            try:
                project_service = get_managed_project_service()
                project_record = project_service.register_project(
                    display_name=display_name,
                    source_file=temp_file,
                    source_type='sharepoint',
                )
                project_id = project_record.get('project_id', '')
            except Exception as exc:
                logger.warning('Project registration failed: %s', exc)
                project_id = ''

            # Save to session
            self._sessions.update(session_key, last_artifacts={
                'project_name': display_name,
                'project_id': project_id,
                'staging_table_sql': staging_sql,
                'schema_summary': schema_summary,
                'sharepoint_source': file_path,
            })

            parts = [
                f'Downloaded **{file_name}** from SharePoint.',
                f'Schema: {schema_summary}' if schema_summary else '',
            ]
            if project_id:
                parts.append(f'Registered as managed project: **{display_name}**')
                parts.append(
                    '\nYou can now say "create a dashboard from this" or '
                    '"analyze the data" to work with it.'
                )
            else:
                parts.append(
                    f'File ready for processing ({len(content):,} bytes).'
                )
                parts.append(
                    '\nSay "create power bi" to start building a report, '
                    'or ask me questions about the data.'
                )
            return '\n'.join(p for p in parts if p)

        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    # -- Fabric agent --------------------------------------------------------

    def fabric_list_workspace(self, session_key: str) -> str:
        """List reports and datasets in the configured Fabric workspace."""
        if not self._graph:
            return 'Fabric integration is not configured.'

        workspace_id = settings.fabric_default_workspace_id or ''
        if not workspace_id:
            return (
                'No Fabric workspace is configured. '
                'Set FABRIC_DEFAULT_WORKSPACE_ID in the environment.'
            )

        reports, r_err = self._graph.list_powerbi_reports(workspace_id)
        datasets, d_err = self._graph.list_powerbi_datasets(workspace_id)

        # Save Fabric report/dataset info to session for later use
        fabric_artifacts: Dict[str, Any] = {
            'fabric_workspace_id': workspace_id,
        }
        if reports:
            first = reports[0]
            fabric_artifacts['fabric_report_id'] = first.get('id', '')
            fabric_artifacts['fabric_report_name'] = first.get('name', '')
            fabric_artifacts['report_name'] = first.get('name', '')
            fabric_artifacts['fabric_dataset_id'] = first.get('datasetId', '')
        if datasets:
            first_ds = datasets[0]
            fabric_artifacts.setdefault('fabric_dataset_id', first_ds.get('id', ''))
            fabric_artifacts['fabric_dataset_name'] = first_ds.get('name', '')
        self._sessions.update(session_key, last_artifacts=fabric_artifacts)

        parts: List[str] = [f'**Fabric Workspace** (ID: ...{workspace_id[-8:]})\n']

        if reports:
            parts.append(f'**Reports ({len(reports)}):**')
            for r in reports[:15]:
                name = r.get('name', 'Report')
                url = r.get('webUrl', '')
                line = f'- {name}'
                if url:
                    line = f'- [{name}]({url})'
                parts.append(line)
        elif r_err:
            parts.append(f'Reports: {r_err}')
        else:
            parts.append('No reports found in this workspace.')

        if datasets:
            parts.append(f'\n**Datasets ({len(datasets)}):**')
            for ds in datasets[:15]:
                name = ds.get('name', 'Dataset')
                refreshable = 'refreshable' if ds.get('isRefreshable') else 'static'
                parts.append(f'- {name} ({refreshable})')
        elif d_err:
            parts.append(f'Datasets: {d_err}')
        else:
            parts.append('\nNo datasets found in this workspace.')

        parts.append(
            '\nSay "create a dashboard" to build a new report, or '
            '"change report" to modify an existing one.'
        )
        return '\n'.join(parts)

    @staticmethod
    def _format_size(size_bytes: int) -> str:
        if size_bytes < 1024:
            return f'{size_bytes} B'
        if size_bytes < 1024 * 1024:
            return f'{size_bytes / 1024:.1f} KB'
        return f'{size_bytes / (1024 * 1024):.1f} MB'

    # -- progress reporting --------------------------------------------------

    def describe_progress(self, session_key: str) -> str:
        """Describe the current progress of active tasks and flows.

        Reports either the current guided-flow step or the status of
        the most recent background task.
        """
        session = self._sessions.get(session_key) or {}
        flow = str(session.get('flow') or '')
        step = str(session.get('step') or '')
        last = (
            session.get('last_artifacts', {})
            if isinstance(session.get('last_artifacts'), dict)
            else {}
        )

        # Report guided-flow progress
        if flow == 'create_power_bi':
            step_map = {
                'choose_data_source': 'Choosing data source',
                'upload_excel': 'Waiting for data file upload',
                'cloud_ingestion': 'Planning cloud storage and staging',
                'report_name': 'Capturing report metadata',
                'publish_target_type': 'Choosing publish target',
                'select_fabric_workspace': 'Selecting Fabric workspace',
                'select_sharepoint_site': 'Selecting SharePoint site',
                'select_sharepoint_library': 'Selecting document library',
            }
            active = step_map.get(step, 'Preparing workflow')
            return (
                '**Background progress:**\n'
                f'- Active step: {active}\n'
                '- Pipeline: datasource → staging table → semantic model '
                '→ visuals → publish\n\n'
                'Answer the latest prompt in chat to continue.'
            )

        # Report last background task
        run_id = str(last.get('run_id') or '').strip()
        if run_id:
            run = get_company_assistant_service().get_run(run_id)
            status_label = run.status if run else 'unknown'
            summary = (
                run.summary if run and run.summary else 'Processing your request...'
            )
            parts = [f'**Current task status:** {status_label}\n', summary]
            ref_lines = build_reference_links(last)
            if ref_lines:
                parts.append('\n**References:**')
                parts.extend(ref_lines)
            return '\n'.join(parts)

        return (
            'No active background job right now.\n'
            'Upload a datasource or send `create power bi` to start one.'
        )

    # -- Checklist-driven task execution ----------------------------------------

    def plan_and_execute_report_task(
        self,
        session_key: str,
        request_text: str,
        conversation_manager: Any,
    ) -> str:
        """Break a complex report request into steps, show checklist, execute with updates."""
        from src.teams.checklist import ChecklistExecutor, plan_steps_with_llm

        if not self._messenger:
            # Fallback: run as a single change_report call
            return self.run_change_request(session_key, request_text, conversation_manager)

        # Build data context from session
        session = self._sessions.get(session_key) or {}
        last = session.get('last_artifacts', {}) if isinstance(session.get('last_artifacts'), dict) else {}
        data_context = ''
        cols = last.get('dataset_columns')
        if cols:
            data_context = f'Available columns: {", ".join(cols[:20])}'
        project_name = last.get('project_name', '')
        if project_name:
            data_context += f'\nProject: {project_name}'

        # Use LLM to plan steps
        steps = plan_steps_with_llm(
            request_text=request_text,
            data_context=data_context,
            llm_call_fn=self._llm_call,
        )

        # Send initial checklist to user
        self._messenger.send_checklist(
            session_key,
            title=f'Plan for: {request_text[:80]}',
            steps=steps,
        )

        # Build the step executor that maps action names to service methods
        def execute_step(sk: str, action: str, args: Dict[str, Any]) -> str:
            return self._dispatch_checklist_step(sk, action, args, conversation_manager)

        # Run in background
        executor = ChecklistExecutor(
            session_key=session_key,
            steps=steps,
            messenger=self._messenger,
            step_executor=execute_step,
            on_complete=lambda sk, steps: self._on_checklist_complete(sk, steps),
            skill_library=self._skill_library,
        )
        executor.run_in_background()

        # Return immediate acknowledgment
        step_names = '\n'.join(f'{i+1}. {s["name"]}' for i, s in enumerate(steps))
        return (
            f"I've created a plan with {len(steps)} steps and I'm working on it now. "
            f"I'll keep you updated as each step completes.\n\n"
            f"**Plan:**\n{step_names}"
        )

    def _dispatch_checklist_step(
        self,
        session_key: str,
        action: str,
        args: Dict[str, Any],
        conversation_manager: Any,
    ) -> str:
        """Execute a single checklist step by dispatching to the right service method."""
        if action == 'query_data_source':
            return self.query_data_source(
                session_key,
                question=args.get('question', ''),
                project_id=args.get('project_id', ''),
            )
        if action == 'get_design_guidelines':
            return self.get_design_guidelines(
                session_key, query=args.get('query', ''),
            )
        if action == 'add_visual_to_report':
            return self.add_visual_to_report(
                session_key,
                visual_type=args.get('visual_type', ''),
                fields=args.get('fields', {}),
                page_name=args.get('page_name', ''),
                table_name=args.get('table_name', ''),
                project_id=args.get('project_id', ''),
            )
        if action == 'create_custom_visual':
            return self.create_custom_visual(
                session_key,
                visual_name=args.get('visual_name', ''),
                description=args.get('description', ''),
                data_roles=args.get('data_roles'),
            )
        if action == 'run_mcp_pbip_editor_agent':
            return self.run_mcp_pbip_editor_agent(
                session_key,
                instruction=args.get('instruction', ''),
                project_id=args.get('project_id', ''),
                conversation_manager=conversation_manager,
            )
        if action == 'change_report':
            return self.run_change_request(
                session_key,
                request_text=args.get('request', ''),
                conversation_manager=conversation_manager,
            )
        if action == 'sharepoint_download_and_process':
            return self.sharepoint_download_and_process(
                session_key,
                file_path=args.get('file_path', ''),
                project_name=args.get('project_name', ''),
            )
        if action == 'capture_screenshot':
            return self.capture_report_screenshot(session_key)
        return f'Unknown step action: {action}'

    def _on_checklist_complete(
        self, session_key: str, steps: List[Dict[str, str]],
    ):
        """Called when all checklist steps finish. Sends screenshot + confirmation."""
        if not self._messenger:
            return

        # Try to capture a screenshot
        screenshot_url = self._try_capture_screenshot_url(session_key)

        # Build summary
        done_count = sum(1 for s in steps if s.get('status') == 'done')
        summary = f'{done_count}/{len(steps)} steps completed successfully.'

        self._messenger.send_confirmation_card(
            session_key,
            title='Report changes completed',
            summary=summary,
            image_url=screenshot_url,
        )

    def _try_capture_screenshot_url(self, session_key: str) -> str:
        """Attempt to capture a report screenshot and return its URL."""
        from src.teams.proactive import store_preview_image

        session = self._sessions.get(session_key) or {}
        last = session.get('last_artifacts', {}) if isinstance(session.get('last_artifacts'), dict) else {}

        workspace_id = settings.fabric_default_workspace_id or ''
        # Try to find the report in the Fabric workspace
        if not self._graph or not workspace_id:
            return ''

        reports, _ = self._graph.list_powerbi_reports(workspace_id)
        report_name = last.get('report_name', '')
        report_id = ''
        for r in reports:
            if report_name and r.get('name', '').lower() == report_name.lower():
                report_id = r.get('id', '')
                break
        if not report_id and reports:
            report_id = reports[0].get('id', '')

        if not report_id:
            return ''

        image_bytes = self._graph.export_report_page(workspace_id, report_id)
        if not image_bytes:
            return ''

        key = store_preview_image(image_bytes)
        # Build URL using the container app's public hostname
        host = os.getenv('WEBSITE_HOSTNAME', '')
        if not host:
            host = os.getenv('CONTAINER_APP_HOSTNAME', '')
        if not host:
            return ''
        scheme = 'https' if not host.startswith('localhost') else 'http'
        return f'{scheme}://{host}/api/report-previews/{key}'

    def _llm_call(self, system_prompt: str, user_content: str) -> str:
        """Make a simple LLM call for planning (no tool calls)."""
        if not self._chat_agent:
            return '[]'

        oai = getattr(self._chat_agent, '_oai_client', None)
        model = getattr(self._chat_agent, '_oai_model', '')

        if oai:
            try:
                completion = oai.chat.completions.create(
                    model=model,
                    messages=[
                        {'role': 'system', 'content': system_prompt},
                        {'role': 'user', 'content': user_content},
                    ],
                    temperature=0.3,
                    max_tokens=1500,
                )
                return completion.choices[0].message.content or '[]'
            except Exception as exc:
                logger.error('LLM planning call failed: %s', exc)
                return '[]'

        # Foundry fallback
        try:
            from agent_framework import Message
            client = getattr(self._chat_agent, '_client', None)
            if client:
                response = self._run_async(
                    client.get_response(
                        messages=[
                            Message(role='system', text=system_prompt),
                            Message(role='user', text=user_content),
                        ],
                        stream=False,
                        options={'temperature': 0.3, 'max_tokens': 1500},
                    )
                )
                return response.text or '[]'
        except Exception as exc:
            logger.error('LLM planning call (Foundry) failed: %s', exc)
        return '[]'

    # -- Data query agent -------------------------------------------------------

    def query_data_source(
        self,
        session_key: str,
        question: str = '',
        project_id: str = '',
    ) -> str:
        """Read and analyze data from the project's source file.

        Returns column info, sample rows, and basic statistics so the
        LLM can understand the data before building visuals.
        """
        import pandas as pd

        resolved_project_id = (project_id or settings.teams_bridge_default_project_id or '').strip()
        if not resolved_project_id:
            return 'No project is configured. Upload data or set a default project first.'

        project_service = get_managed_project_service()
        try:
            project_root = project_service.project_root(resolved_project_id)
        except Exception:
            return f'Project "{resolved_project_id}" not found.'

        # Find the source data file in the project
        data_file = self._find_data_file(project_root)
        if not data_file:
            return 'No data file found in the project. Upload an Excel or CSV file first.'

        try:
            ext = data_file.suffix.lower()
            if ext in ('.xlsx', '.xls'):
                sheets = pd.read_excel(data_file, sheet_name=None, nrows=50)
                parts: List[str] = [f'**Data from {data_file.name}:**\n']
                for sheet_name, df in sheets.items():
                    parts.append(f'**Sheet: {sheet_name}** ({len(df)} rows shown, {len(df.columns)} columns)')
                    parts.append(f'Columns: {", ".join(df.columns.tolist())}')

                    # Data types
                    type_info = []
                    for col in df.columns:
                        dtype = str(df[col].dtype)
                        nunique = df[col].nunique()
                        type_info.append(f'  - {col}: {dtype} ({nunique} unique values)')
                    parts.append('Column details:')
                    parts.extend(type_info[:20])

                    # Sample rows
                    parts.append(f'\nSample rows (first 5):')
                    parts.append(df.head(5).to_markdown(index=False))
                    parts.append('')

                    # Numeric summary
                    numeric_cols = df.select_dtypes(include='number').columns.tolist()
                    if numeric_cols:
                        parts.append('Numeric summary:')
                        for col in numeric_cols[:10]:
                            parts.append(
                                f'  - {col}: min={df[col].min()}, max={df[col].max()}, '
                                f'mean={df[col].mean():.2f}'
                            )
                    parts.append('')
                return '\n'.join(parts)

            elif ext == '.csv':
                df = pd.read_csv(data_file, nrows=50)
                parts = [f'**Data from {data_file.name}** ({len(df.columns)} columns):\n']
                parts.append(f'Columns: {", ".join(df.columns.tolist())}')
                parts.append(f'\nSample rows (first 5):')
                parts.append(df.head(5).to_markdown(index=False))

                numeric_cols = df.select_dtypes(include='number').columns.tolist()
                if numeric_cols:
                    parts.append('\nNumeric summary:')
                    for col in numeric_cols[:10]:
                        parts.append(
                            f'  - {col}: min={df[col].min()}, max={df[col].max()}, '
                            f'mean={df[col].mean():.2f}'
                        )
                return '\n'.join(parts)

            return f'Unsupported file type: {ext}'

        except Exception as exc:
            logger.error('Data query failed: %s', exc)
            return f'Could not read data file: {exc}'

    @staticmethod
    def _find_data_file(project_root: Path) -> Optional[Path]:
        """Find the source data file in a managed project directory."""
        for pattern in ('*.xlsx', '*.xls', '*.csv'):
            files = list(project_root.rglob(pattern))
            if files:
                return files[0]
        # Check common subdirectories
        for subdir in ('data', 'source', 'input'):
            data_dir = project_root / subdir
            if data_dir.exists():
                for pattern in ('*.xlsx', '*.xls', '*.csv'):
                    files = list(data_dir.glob(pattern))
                    if files:
                        return files[0]
        return None

    # -- Report screenshot capture ----------------------------------------------

    def capture_report_screenshot(
        self,
        session_key: str,
        project_id: str = '',
        page_name: str = '',
    ) -> str:
        """Capture a screenshot of the report and send it to the user.

        Uses the Power BI REST API to export the report page as PNG,
        then sends it via proactive messaging.
        """
        from src.teams.proactive import store_preview_image

        workspace_id = settings.fabric_default_workspace_id or ''
        if not self._graph or not workspace_id:
            return 'Report screenshot requires a Fabric workspace connection.'

        # Find the report
        session = self._sessions.get(session_key) or {}
        last = session.get('last_artifacts', {}) if isinstance(session.get('last_artifacts'), dict) else {}
        report_name = last.get('report_name', '')

        reports, err = self._graph.list_powerbi_reports(workspace_id)
        if err:
            return f'Could not list reports: {err}'

        report_id = ''
        for r in reports:
            if report_name and r.get('name', '').lower() == report_name.lower():
                report_id = r.get('id', '')
                break
        if not report_id and reports:
            report_id = reports[0].get('id', '')

        if not report_id:
            return 'No report found in the workspace to capture.'

        # Export as PNG
        image_bytes = self._graph.export_report_page(
            workspace_id, report_id, page_name=page_name,
        )
        if not image_bytes:
            return (
                'Could not export the report as an image. '
                'The report may not be published yet or the export API is unavailable.'
            )

        # Store and build URL
        key = store_preview_image(image_bytes)
        host = os.getenv('WEBSITE_HOSTNAME', '') or os.getenv('CONTAINER_APP_HOSTNAME', '')
        if not host:
            return 'Report exported but could not determine the public URL to serve the image.'

        scheme = 'https' if not host.startswith('localhost') else 'http'
        image_url = f'{scheme}://{host}/api/report-previews/{key}'

        # Send via proactive message if messenger available
        if self._messenger:
            self._messenger.send_confirmation_card(
                session_key,
                title='Report Preview',
                summary=f'Here is a preview of the report. Would you like to make any changes?',
                image_url=image_url,
            )
            return 'Report screenshot sent! Check the preview above.'

        return f'Report preview available at: {image_url}'

    @staticmethod
    def _run_async(awaitable: Any) -> Any:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(awaitable)

        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(lambda: asyncio.run(awaitable))
            return future.result()
