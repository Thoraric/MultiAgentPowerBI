'''
The brain. Contains CompanyAssistantService which runs the three-phase workflow:

Phase 1 (parallel) — context-gathering agents run concurrently: DatabaseContextAgent, 
DatasetSampleAgent, DashboardGuidelinesRAGAgent, PBVIZAgent, MicrosoftListsAgent, 
SharePointFilesAgent. Six specialists, one ThreadPoolExecutor, max 6 workers.

Phase 2 (parallel) — analysis agents: DatabaseAgent, AnalystAgent.
Proposal — ReportAssistantAgent.propose() synthesizes a plan.

Governance — GovernanceAgent.evaluate() decides risk level: low → auto-execute; 
medium/high → block for human approval.

Execution — once approved, ExecutionAgent + MicrosoftMCPPBIPEditorAgent + 
CustomVisualAgent actually apply the changes.

The whole thing flows through a RunRecord that gets persisted to disk after every state change so a 
crash mid-flow can resume.

'''


from __future__ import annotations
import json
import hashlib
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any
from uuid import uuid4

from config.azure_config import azure_config
from config.settings import settings
from src.company_assistant.agents import (
    AnalystAgent,
    CustomVisualAgent,
    DatabaseAgent,
    DashboardGuidelinesRAGAgent,
    DatasetSampleAgent,
    DatabaseContextAgent,
    ExecutionAgent,
    GovernanceAgent,
    MicrosoftListsAgent,
    MicrosoftMCPPBIPEditorAgent,
    PBVIZAgent,
    PlannerAgent,
    ReportAssistantAgent,
    SharePointFilesAgent,
)
from src.company_assistant.learning import OrchestratorLearningStore
from src.company_assistant.models import DataUploadRecord, RunRecord
from src.company_assistant.state_store import get_assistant_state_store
from src.teams.graph_client import MicrosoftGraphClient

logger = logging.getLogger(__name__)


class CompanyAssistantService:
    def __init__(self) -> None:
        self._store = get_assistant_state_store()
        self._graph_client: MicrosoftGraphClient | None = None
        if settings.teams_app_client_id and settings.teams_app_client_secret and settings.teams_app_tenant_id:
            self._graph_client = MicrosoftGraphClient(
                client_id=settings.teams_app_client_id,
                client_secret=settings.teams_app_client_secret,
                tenant_id=settings.teams_app_tenant_id,
            )
        self._planner = PlannerAgent()
        self._db_context = DatabaseContextAgent()
        self._database_agent = DatabaseAgent()
        self._microsoft_lists_agent = MicrosoftListsAgent(graph_client=self._graph_client)
        self._sharepoint_files_agent = SharePointFilesAgent(graph_client=self._graph_client)
        self._analyst_agent = AnalystAgent()
        self._pbviz_agent = PBVIZAgent()
        self._mcp_pbip_editor_agent = MicrosoftMCPPBIPEditorAgent()
        self._report_assistant = ReportAssistantAgent()
        self._governance = GovernanceAgent()
        self._execution = ExecutionAgent()
        self._dataset_sample_agent = DatasetSampleAgent()
        self._custom_visual_agent = CustomVisualAgent()
        self._guidelines_rag_agent = DashboardGuidelinesRAGAgent()
        self._learning = OrchestratorLearningStore()
        try:
            from src.company_assistant.skill_library import SkillLibrary
            self._skill_library = SkillLibrary()
        except Exception:
            self._skill_library = None
        self._foundry: Any = None
        if azure_config.is_foundry_configured:
            try:
                from src.azure_ai.foundry.foundry_client import FoundryClient
                self._foundry = FoundryClient()
            except Exception as exc:
                logger.warning('Foundry planner runtime disabled: %s', exc)
                self._foundry = None

    def submit_request(
        self,
        *,
        project_id: str,
        mode: str,
        request_text: str,
        require_approval: bool,
        target_environment: str,
        conversation_scope: str | None = None,
    ) -> RunRecord:
        request_id = f'req_{uuid4().hex[:12]}'
        run_id = f'run_{uuid4().hex[:12]}'

        learned_lessons = self._learning.load_recent_lessons(project_id)
        # Enrich with relevant skills from the skill library
        if self._skill_library:
            relevant_skills = self._skill_library.query(request_text, max_skills=4)
            for skill in relevant_skills:
                lesson = f'[skill:{skill.get("category", "")}] {skill.get("action", "")}'
                if lesson not in learned_lessons:
                    learned_lessons.append(lesson)
        planning = self._plan_request_with_fallback(
            project_id=project_id,
            mode=mode,
            request_text=request_text,
            require_approval=require_approval,
            learned_lessons=learned_lessons,
            conversation_scope=conversation_scope,
        )
        needs_clarification = bool(planning.get('needs_clarification', False))
        clarification_question = str(planning.get('clarification_question') or '').strip()
        specialist_requests = {} if needs_clarification else planning.get('specialist_requests', {})

        phase_one_tasks: dict[str, Any] = {
            'context_snapshot': lambda: self._db_context.enrich(project_id),
        }
        if specialist_requests.get('dataset_sample'):
            phase_one_tasks['dataset_sample'] = lambda: self._dataset_sample_agent.fetch_sample(project_id)
        if specialist_requests.get('guidelines_rag'):
            phase_one_tasks['dashboard_guidelines_rag'] = lambda: self._guidelines_rag_agent.query(request_text)
        if specialist_requests.get('pbviz_agent'):
            phase_one_tasks['pbviz_agent'] = lambda: self._pbviz_agent.analyze(project_id, request_text)
        if specialist_requests.get('mcp_pbip_editor_agent'):
            phase_one_tasks['mcp_pbip_editor_agent'] = lambda: self._mcp_pbip_editor_agent.plan_edit(project_id, request_text)
        if specialist_requests.get('microsoft_lists_agent'):
            phase_one_tasks['microsoft_lists_agent'] = lambda: self._microsoft_lists_agent.inspect_access(request_text)
        if specialist_requests.get('sharepoint_files_agent'):
            phase_one_tasks['sharepoint_files_agent'] = lambda: self._sharepoint_files_agent.inspect_access(request_text)

        phase_one_results = self._run_parallel_tasks(phase_one_tasks)
        context_payload = phase_one_results.get('context_snapshot') or {}
        dataset_sample_payload = phase_one_results.get('dataset_sample')
        guidelines_payload = phase_one_results.get('dashboard_guidelines_rag')
        pbviz_payload = phase_one_results.get('pbviz_agent')
        mcp_pbip_editor_payload = phase_one_results.get('mcp_pbip_editor_agent')
        microsoft_lists_payload = phase_one_results.get('microsoft_lists_agent')
        sharepoint_files_payload = phase_one_results.get('sharepoint_files_agent')

        phase_two_tasks: dict[str, Any] = {}
        if specialist_requests.get('database_agent'):
            phase_two_tasks['database_agent'] = lambda: self._database_agent.assess_request(
                project_id,
                request_text,
                dataset_sample_payload=dataset_sample_payload,
            )
        if specialist_requests.get('analyst_agent'):
            phase_two_tasks['analyst_agent'] = lambda: self._analyst_agent.analyze(
                project_id,
                request_text,
                dataset_sample_payload=dataset_sample_payload,
                context_payload=context_payload,
                guideline_payload=guidelines_payload,
                microsoft_lists_payload=microsoft_lists_payload,
                sharepoint_files_payload=sharepoint_files_payload,
            )

        phase_two_results = self._run_parallel_tasks(phase_two_tasks)
        database_payload = phase_two_results.get('database_agent')
        analyst_payload = phase_two_results.get('analyst_agent')

        parallel_execution_payload = {
            'phase_one_agents': sorted(name for name in phase_one_tasks if name != 'context_snapshot'),
            'phase_two_agents': sorted(phase_two_tasks.keys()),
            'execution_mode': 'thread_pool_parallel',
        }

        proposal = self._report_assistant.propose(
            request_text,
            context_payload,
            dataset_sample_payload=dataset_sample_payload,
            guideline_payload=guidelines_payload,
        )
        governance = self._governance.evaluate(planning['risk_level'], mode, require_approval)

        status_value = planning['status']
        if governance['needs_approval']:
            status_value = 'blocked_for_approval'

        artifacts = [
            {'type': 'conversation_scope', 'payload': {'scope': conversation_scope} if conversation_scope else None},
            {'type': 'learned_skill_context', 'payload': {'lessons': learned_lessons}},
            {'type': 'planner_decision', 'payload': planning},
            {
                'type': 'clarification_request',
                'payload': {'question': clarification_question} if needs_clarification and clarification_question else None,
            },
            {'type': 'agent_sequence', 'payload': {'agents': planning.get('agent_sequence', [])}},
            {'type': 'context_snapshot', 'payload': context_payload},
            {'type': 'dataset_sample', 'payload': dataset_sample_payload},
            {'type': 'database_agent', 'payload': database_payload},
            {'type': 'microsoft_lists_agent', 'payload': microsoft_lists_payload},
            {'type': 'sharepoint_files_agent', 'payload': sharepoint_files_payload},
            {'type': 'analyst_agent', 'payload': analyst_payload},
            {'type': 'pbviz_agent', 'payload': pbviz_payload},
            {'type': 'mcp_pbip_editor_agent', 'payload': mcp_pbip_editor_payload},
            {'type': 'dashboard_guidelines_rag', 'payload': guidelines_payload},
            {'type': 'parallel_execution', 'payload': parallel_execution_payload},
            {'type': 'proposal', 'payload': proposal},
            {'type': 'governance', 'payload': governance},
        ]
        artifacts = [artifact for artifact in artifacts if artifact['payload'] is not None]

        run = RunRecord(
            run_id=run_id,
            request_id=request_id,
            project_id=project_id,
            mode=mode,
            request_text=request_text,
            target_environment=target_environment,
            status=status_value,
            risk_level=planning['risk_level'],
            requires_approval=governance['needs_approval'],
            selected_workflow=planning['selected_workflow'],
            summary=clarification_question if needs_clarification and clarification_question else request_text,
            artifacts=artifacts,
        )

        self._store.save_run(run)
        learning_result = self._learning.save_run_learning(
            project_id=project_id,
            run_id=run_id,
            mode=mode,
            summary='Request intake completed. Planner and specialist pre-execution outputs captured.',
            artifacts=artifacts,
        )
        run.artifacts.append(
            {
                'type': 'learning_saved',
                'payload': {
                    'file_path': learning_result.file_path,
                    'lessons_count': learning_result.lessons_count,
                },
            }
        )
        self._store.save_run(run)
        return run

    def _plan_request_with_fallback(
        self,
        *,
        project_id: str,
        mode: str,
        request_text: str,
        require_approval: bool,
        learned_lessons: list[str],
        conversation_scope: str | None = None,
    ) -> dict:
        fallback_plan = self._planner.plan(
            mode,
            request_text,
            require_approval,
            learned_lessons=learned_lessons,
        )
        if self._foundry is None:
            return fallback_plan

        instructions = (
            'You are the orchestrator planner for a Power BI multi-agent system. '
            'Return JSON only with keys: selected_workflow, risk_level, status, summary, '
            'needs_clarification, clarification_question, agent_sequence, specialist_requests. '
            'risk_level must be one of low|medium|high. '
            'status must be accepted or blocked_for_approval. '
            'agent_sequence must always include orchestrator_agent and chat_agent. '
            'When user intent is ambiguous, set needs_clarification=true and provide clarification_question. '
            'specialist_requests must include booleans for dataset_sample, database_agent, '
            'microsoft_lists_agent, sharepoint_files_agent, analyst_agent, pbviz_agent, '
            'mcp_pbip_editor_agent, custom_visual, guidelines_rag.'
        )
        prompt = json.dumps(
            {
                'project_id': project_id,
                'mode': mode,
                'request_text': request_text,
                'require_approval': require_approval,
                'learned_lessons': learned_lessons[:8],
                'fallback_plan': fallback_plan,
                'response_contract': {
                    'needs_clarification': 'boolean',
                    'clarification_question': 'string (required when needs_clarification=true)',
                },
            },
            indent=2,
        )

        try:
            payload = self._foundry.run_json_task(
                instructions=instructions,
                prompt=prompt,
                project_id=project_id,
                applied_lessons=learned_lessons,
                session_scope=conversation_scope,
            )
            return self._normalize_foundry_plan(payload, fallback_plan, mode, require_approval)
        except Exception as exc:
            logger.warning('Foundry planner request failed. Using fallback planner. Error: %s', exc)
            return fallback_plan

    def _normalize_foundry_plan(
        self,
        payload: dict,
        fallback_plan: dict,
        mode: str,
        require_approval: bool,
    ) -> dict:
        status = str(payload.get('status') or fallback_plan.get('status') or 'accepted').strip().lower()
        if require_approval and mode == 'execute':
            status = 'blocked_for_approval'
        if status not in {'accepted', 'blocked_for_approval'}:
            status = str(fallback_plan.get('status') or 'accepted')

        risk_level = str(payload.get('risk_level') or fallback_plan.get('risk_level') or 'low').strip().lower()
        if risk_level not in {'low', 'medium', 'high'}:
            risk_level = str(fallback_plan.get('risk_level') or 'low')

        selected_workflow = str(
            payload.get('selected_workflow') or fallback_plan.get('selected_workflow') or 'analyze_request_workflow'
        ).strip()
        summary = str(payload.get('summary') or fallback_plan.get('summary') or '').strip()
        needs_clarification = bool(
            payload.get('needs_clarification', fallback_plan.get('needs_clarification', False))
        )
        clarification_question = str(
            payload.get('clarification_question')
            or fallback_plan.get('clarification_question')
            or ''
        ).strip()

        fallback_specialist = fallback_plan.get('specialist_requests') or {}
        specialist_payload = payload.get('specialist_requests') or {}
        specialist_requests = {
            'dataset_sample': bool(specialist_payload.get('dataset_sample', fallback_specialist.get('dataset_sample', True))),
            'database_agent': bool(specialist_payload.get('database_agent', fallback_specialist.get('database_agent', True))),
            'microsoft_lists_agent': bool(
                specialist_payload.get(
                    'microsoft_lists_agent',
                    fallback_specialist.get('microsoft_lists_agent', mode == 'analyze'),
                )
            ),
            'sharepoint_files_agent': bool(
                specialist_payload.get(
                    'sharepoint_files_agent',
                    fallback_specialist.get('sharepoint_files_agent', mode == 'analyze'),
                )
            ),
            'analyst_agent': bool(specialist_payload.get('analyst_agent', fallback_specialist.get('analyst_agent', mode == 'analyze'))),
            'pbviz_agent': bool(specialist_payload.get('pbviz_agent', fallback_specialist.get('pbviz_agent', False))),
            'mcp_pbip_editor_agent': bool(
                specialist_payload.get(
                    'mcp_pbip_editor_agent',
                    fallback_specialist.get('mcp_pbip_editor_agent', False),
                )
            ),
            'custom_visual': bool(specialist_payload.get('custom_visual', fallback_specialist.get('custom_visual', False))),
            'guidelines_rag': bool(specialist_payload.get('guidelines_rag', fallback_specialist.get('guidelines_rag', True))),
        }

        sequence_payload = payload.get('agent_sequence')
        if isinstance(sequence_payload, list):
            agent_sequence = [str(item).strip() for item in sequence_payload if str(item).strip()]
        else:
            agent_sequence = list(fallback_plan.get('agent_sequence') or [])

        required_agents = ['orchestrator_agent', 'database_agent', 'chat_agent']
        for agent_name in required_agents:
            if agent_name not in agent_sequence:
                agent_sequence.append(agent_name)
        if specialist_requests['microsoft_lists_agent'] and 'microsoft_lists_agent' not in agent_sequence:
            agent_sequence.append('microsoft_lists_agent')
        if specialist_requests['sharepoint_files_agent'] and 'sharepoint_files_agent' not in agent_sequence:
            agent_sequence.append('sharepoint_files_agent')
        if specialist_requests['analyst_agent'] and 'analyst_agent' not in agent_sequence:
            agent_sequence.append('analyst_agent')
        if specialist_requests['pbviz_agent'] and 'pbviz_agent' not in agent_sequence:
            agent_sequence.append('pbviz_agent')
        if specialist_requests['mcp_pbip_editor_agent'] and 'microsoft_mcp_agent_pbip_editor_agent' not in agent_sequence:
            agent_sequence.append('microsoft_mcp_agent_pbip_editor_agent')

        return {
            'selected_workflow': selected_workflow,
            'risk_level': risk_level,
            'status': status,
            'summary': summary or str(fallback_plan.get('summary') or ''),
            'needs_clarification': needs_clarification,
            'clarification_question': clarification_question,
            'lessons_used': fallback_plan.get('lessons_used') or [],
            'agent_sequence': agent_sequence,
            'specialist_requests': specialist_requests,
            'planner_source': 'foundry',
            'foundry_session': payload.get('foundry_session'),
        }

    def get_run(self, run_id: str) -> RunRecord | None:
        return self._store.get_run(run_id)

    def approve_run(self, run_id: str, approved_by: str, reason: str | None) -> RunRecord | None:
        run = self._store.get_run(run_id)
        if run is None:
            return None

        run.approved_by = approved_by
        run.approval_reason = reason
        run.requires_approval = False
        run.status = 'approved'
        run.artifacts.append(
            {
                'type': 'approval',
                'payload': {
                    'approved_by': approved_by,
                    'reason': reason,
                },
            }
        )
        self._store.save_run(run)
        return run

    def _run_parallel_tasks(self, tasks: dict[str, Any]) -> dict[str, Any]:
        if not tasks:
            return {}

        if len(tasks) == 1:
            name, task = next(iter(tasks.items()))
            try:
                return {name: task()}
            except Exception as exc:
                logger.warning('Specialist task %s failed: %s', name, exc)
                return {}

        results: dict[str, Any] = {}
        max_workers = min(6, len(tasks))
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_map = {
                executor.submit(task): task_name
                for task_name, task in tasks.items()
            }
            for future in as_completed(future_map):
                task_name = future_map[future]
                try:
                    results[task_name] = future.result()
                except Exception as exc:
                    logger.warning('Specialist task %s failed: %s', task_name, exc)
        return results

    def execute_run(self, run_id: str) -> RunRecord | None:
        run = self._store.get_run(run_id)
        if run is None:
            return None

        if run.requires_approval:
            return run

        execution_result = self._execution.execute(run.project_id, run.request_text)
        planner_payload = next(
            (artifact.get('payload') for artifact in run.artifacts if artifact.get('type') == 'planner_decision'),
            {},
        ) or {}
        specialist_requests = planner_payload.get('specialist_requests', {})
        custom_visual_result = None
        mcp_execution_result = None
        database_execution_result = None
        if specialist_requests.get('custom_visual'):
            custom_visual_result = self._custom_visual_agent.create_and_attach(run.project_id, run.request_text)
        if specialist_requests.get('mcp_pbip_editor_agent'):
            mcp_execution_result = self._mcp_pbip_editor_agent.execute_edit(run.project_id, run.request_text)
        if specialist_requests.get('database_agent'):
            database_execution_result = self._database_agent.execute_request(run.project_id, run.request_text)

        run.status = 'completed'
        run.summary = 'Execution agent completed the current workflow stage.'
        run.artifacts.append({'type': 'execution_result', 'payload': execution_result})
        if custom_visual_result is not None:
            run.artifacts.append({'type': 'custom_visual_result', 'payload': custom_visual_result})
        if mcp_execution_result is not None:
            run.artifacts.append({'type': 'mcp_pbip_editor_execution', 'payload': mcp_execution_result})
        if database_execution_result is not None:
            run.artifacts.append({'type': 'database_agent_execution', 'payload': database_execution_result})
        learning_result = self._learning.save_run_learning(
            project_id=run.project_id,
            run_id=run.run_id,
            mode=run.mode,
            summary=run.summary,
            artifacts=run.artifacts,
        )
        run.artifacts.append(
            {
                'type': 'learning_saved',
                'payload': {
                    'file_path': learning_result.file_path,
                    'lessons_count': learning_result.lessons_count,
                },
            }
        )
        self._store.save_run(run)
        return run

    def list_project_skills(self, project_id: str) -> dict[str, list[str]]:
        return {
            'skill_files': self._learning.list_skill_files(project_id),
            'recent_lessons': self._learning.load_recent_lessons(project_id),
        }

    def query_guidelines(self, query_text: str, corpus_path: str | None = None) -> dict:
        return self._guidelines_rag_agent.query(query_text, corpus_path=corpus_path)

    def queue_data_upload(
        self,
        *,
        project_id: str,
        source_file_name: str,
        replace_strategy: str,
        dataset_key: str,
        file_path: Path,
    ) -> DataUploadRecord:
        upload_id = f'upl_{uuid4().hex[:12]}'
        ingestion_batch_id = f'ing_{uuid4().hex[:12]}'

        source_hash = _sha256_file(file_path)

        record = DataUploadRecord(
            upload_id=upload_id,
            ingestion_batch_id=ingestion_batch_id,
            project_id=project_id,
            source_file_name=source_file_name,
            source_file_hash=source_hash,
            replace_strategy=replace_strategy,
            dataset_key=dataset_key,
        )
        self._store.save_upload(record)
        return record


_service_instance: CompanyAssistantService | None = None


def get_company_assistant_service() -> CompanyAssistantService:
    global _service_instance
    if _service_instance is None:
        _service_instance = CompanyAssistantService()
    return _service_instance


def _sha256_file(file_path: Path) -> str:
    hasher = hashlib.sha256()
    with file_path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            hasher.update(chunk)
    return hasher.hexdigest()
