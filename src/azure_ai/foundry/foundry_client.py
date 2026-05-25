import json
import re
import uuid
from typing import Any, Dict, List, Optional

from azure.ai.projects import AIProjectClient
from azure.identity import DefaultAzureCredential

from config.azure_config import azure_config
from config.settings import settings
from src.company_assistant.learning import OrchestratorLearningStore
from src.azure_ai.foundry.persistent_sessions import get_foundry_persistent_session_store
from src.pbip_editor.models.pbip_models import PBIPProject

try:
    from azure.ai.agents.models import FilePurpose, FileSearchTool
    FILE_PURPOSE_AGENTS = getattr(FilePurpose, 'AGENTS', 'agents')
except ImportError:  # pragma: no cover
    from azure.ai.projects.models import FileSearchTool  # type: ignore

    FILE_PURPOSE_AGENTS = 'agents'


class FoundryClient:
    '''Real Azure AI Foundry integration for project RAG and generation tasks.'''

    def __init__(self):
        if not azure_config.is_foundry_configured:
            raise ValueError(
                'Azure AI Foundry is not configured. Set AZURE_AI_PROJECT_ENDPOINT and '
                'AZURE_AI_MODEL_DEPLOYMENT.'
            )

        self.project_client = AIProjectClient(
            endpoint=azure_config.ai_project_endpoint,
            credential=DefaultAzureCredential(),
        )
        self.model_deployment = azure_config.ai_model_deployment
        self.learning_store = OrchestratorLearningStore()
        self.session_store = get_foundry_persistent_session_store()

    def index_context_file(self, project_id: str, file_path: str) -> Dict[str, str]:
        uploaded = self.project_client.agents.files.upload_and_poll(
            file_path=file_path,
            purpose=FILE_PURPOSE_AGENTS,
        )
        vector_store = self.project_client.agents.vector_stores.create_and_poll(
            name=f'{project_id}-context-{uuid.uuid4().hex[:8]}',
            file_ids=[uploaded.id],
        )
        return {
            'foundry_file_id': uploaded.id,
            'vector_store_id': vector_store.id,
        }

    def answer_project_question(
        self,
        project_summary: Dict[str, Any],
        question: str,
        vector_store_id: Optional[str] = None,
        project_id: Optional[str] = None,
        learned_lessons: Optional[List[str]] = None,
        session_scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        instructions = (
            'You are an Azure AI assistant helping with Power BI PBIP projects. '
            'Use the registered project summary and any retrieved context file to answer accurately. '
            'If no context file is attached, answer from the project summary only and say that clearly '
            'when the question depends on missing source context.'
        )
        prompt = (
            'Project summary:\n'
            f'{json.dumps(project_summary, indent=2)}\n\n'
            'User question:\n'
            f'{question}'
        )
        applied_lessons = self._resolve_learned_lessons(project_id, learned_lessons)
        prompt = self._append_skill_context(prompt, applied_lessons)
        result = self._run_agent_prompt(
            instructions,
            prompt,
            vector_store_id,
            project_id=project_id,
            session_scope=session_scope,
        )
        result['applied_lessons'] = applied_lessons
        result['applied_lessons_count'] = len(applied_lessons)
        return result

    def analyze_project_summary(
        self,
        project_summary: Dict[str, Any],
        focus: str,
        vector_store_id: Optional[str] = None,
        project_id: Optional[str] = None,
        learned_lessons: Optional[List[str]] = None,
        session_scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        instructions = (
            'Analyze the Power BI project and return JSON with keys '
            'overview, strengths, risks, recommended_next_steps.'
        )
        prompt = (
            f'Focus area: {focus}\n\n'
            f'Project summary:\n{json.dumps(project_summary, indent=2)}'
        )
        applied_lessons = self._resolve_learned_lessons(project_id, learned_lessons)
        prompt = self._append_skill_context(prompt, applied_lessons)
        payload = self.run_json_task(
            instructions,
            prompt,
            vector_store_id,
            applied_lessons=applied_lessons,
            project_id=project_id,
            session_scope=session_scope,
        )
        payload['citations'] = payload.get('citations', [])
        return payload

    def generate_measure(
        self,
        project_summary: Dict[str, Any],
        table_name: str,
        requirement: str,
        vector_store_id: Optional[str] = None,
        project_id: Optional[str] = None,
        learned_lessons: Optional[List[str]] = None,
        session_scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        instructions = (
            'Generate a DAX measure. Return JSON with keys table_name, measure_name, '
            'dax_expression, rationale. The dax_expression must be valid DAX and must not '
            'reference columns that are absent from the provided project or retrieved context.'
        )
        prompt = (
            f'Target table: {table_name}\n'
            f'Requirement: {requirement}\n\n'
            f'Project summary:\n{json.dumps(project_summary, indent=2)}'
        )
        applied_lessons = self._resolve_learned_lessons(project_id, learned_lessons)
        prompt = self._append_skill_context(prompt, applied_lessons)
        payload = self.run_json_task(
            instructions,
            prompt,
            vector_store_id,
            applied_lessons=applied_lessons,
            project_id=project_id,
            session_scope=session_scope,
        )
        payload['citations'] = payload.get('citations', [])
        return payload

    def evaluate_project_quality(
        self,
        project_summary: Dict[str, Any],
        vector_store_id: Optional[str] = None,
        project_id: Optional[str] = None,
        learned_lessons: Optional[List[str]] = None,
        session_scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        instructions = (
            'Evaluate the Power BI project. Return JSON with keys quality_score, '
            'dimensions, issues, recommendations.'
        )
        prompt = f'Project summary:\n{json.dumps(project_summary, indent=2)}'
        applied_lessons = self._resolve_learned_lessons(project_id, learned_lessons)
        prompt = self._append_skill_context(prompt, applied_lessons)
        payload = self.run_json_task(
            instructions,
            prompt,
            vector_store_id,
            applied_lessons=applied_lessons,
            project_id=project_id,
            session_scope=session_scope,
        )
        payload['citations'] = payload.get('citations', [])
        return payload

    def optimize_project(
        self,
        project_summary: Dict[str, Any],
        vector_store_id: Optional[str] = None,
        project_id: Optional[str] = None,
        learned_lessons: Optional[List[str]] = None,
        session_scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        instructions = (
            'Review the Power BI project and return JSON with keys '
            'optimization_suggestions, performance_risks, quick_wins.'
        )
        prompt = f'Project summary:\n{json.dumps(project_summary, indent=2)}'
        applied_lessons = self._resolve_learned_lessons(project_id, learned_lessons)
        prompt = self._append_skill_context(prompt, applied_lessons)
        payload = self.run_json_task(
            instructions,
            prompt,
            vector_store_id,
            applied_lessons=applied_lessons,
            project_id=project_id,
            session_scope=session_scope,
        )
        payload['citations'] = payload.get('citations', [])
        return payload

    def plan_powerbi_mcp_step(
        self,
        project_id: str,
        instruction: str,
        project_summary: Dict[str, Any],
        semantic_model_path: str,
        tools: List[Dict[str, Any]],
        prompts: List[Dict[str, Any]],
        connect_prompt: Optional[Dict[str, Any]],
        transcript: List[Dict[str, Any]],
        vector_store_id: Optional[str] = None,
        learned_lessons: Optional[List[str]] = None,
        session_scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        instructions = (
            'You are orchestrating a Microsoft Power BI Modeling MCP server. '
            'Return JSON only. Decide exactly one next step. '
            'Allowed statuses are call_tool, completed, and error. '
            'If you return call_tool, tool_name must exactly match one of the provided MCP tools and '
            'arguments must be a JSON object that fits that tool schema. '
            'If the target PBIP folder is not connected yet, use the MCP guidance to connect first. '
            'Make only the smallest changes needed to satisfy the user instruction. '
            'When the work is done, return completed with a short summary and any remaining_risks.'
        )
        prompt = json.dumps(
            {
                'project_id': project_id,
                'user_instruction': instruction,
                'semantic_model_path': semantic_model_path,
                'project_summary': self._compact_project_summary(project_summary),
                'available_tools': self._summarize_tools_for_planning(tools),
                'available_prompts': self._summarize_prompts_for_planning(prompts),
                'connect_prompt': self._summarize_connect_prompt(connect_prompt),
                'transcript': self._summarize_transcript(transcript),
                'response_schema': {
                    'status': 'call_tool | completed | error',
                    'reason': 'short explanation of why this next step is needed',
                    'tool_name': 'required when status=call_tool',
                    'arguments': 'required object when status=call_tool',
                    'summary': 'required when status=completed',
                    'remaining_risks': ['optional strings when status=completed'],
                    'message': 'required when status=error',
                },
            },
            indent=2,
        )
        applied_lessons = self._resolve_learned_lessons(project_id, learned_lessons)
        prompt = self._append_skill_context(prompt, applied_lessons)
        return self.run_json_task(
            instructions,
            prompt,
            vector_store_id,
            applied_lessons=applied_lessons,
            project_id=project_id,
            session_scope=session_scope,
        )

    def _append_skill_context(self, prompt: str, lessons: List[str]) -> str:
        if not lessons:
            return prompt

        lines = [
            prompt,
            '',
            'Learned project skills (reuse when relevant and do not override source-of-truth model/data context):',
        ]
        lines.extend(f'- {lesson}' for lesson in lessons)
        return '\n'.join(lines)

    def _resolve_learned_lessons(
        self,
        project_id: Optional[str],
        learned_lessons: Optional[List[str]],
    ) -> List[str]:
        if learned_lessons:
            return [lesson for lesson in learned_lessons if isinstance(lesson, str) and lesson.strip()]

        if not project_id:
            return []

        return self.learning_store.load_recent_lessons(project_id)

    def run_json_task(
        self,
        instructions: str,
        prompt: str,
        vector_store_id: Optional[str] = None,
        applied_lessons: Optional[List[str]] = None,
        project_id: Optional[str] = None,
        session_scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        result = self._run_agent_prompt(
            instructions,
            prompt,
            vector_store_id,
            project_id=project_id,
            session_scope=session_scope,
        )
        payload = self._parse_json_payload(result['answer'])
        payload['citations'] = result['citations']
        payload['applied_lessons'] = applied_lessons or []
        payload['applied_lessons_count'] = len(applied_lessons or [])
        if 'foundry_session' in result:
            payload['foundry_session'] = result['foundry_session']
        return payload

    def list_persistent_sessions(self) -> list[dict[str, Any]]:
        return self.session_store.list_sessions()

    def clear_persistent_session(
        self,
        project_id: str,
        delete_remote: bool = False,
        session_scope: Optional[str] = None,
        clear_all_scopes: bool = False,
    ) -> dict[str, Any]:
        if clear_all_scopes and not session_scope:
            cleared_sessions = self.session_store.clear_project_sessions(project_id)
            if delete_remote:
                for session in cleared_sessions:
                    self._delete_remote_session(session)
            return {
                'project_id': project_id,
                'session_scope': None,
                'cleared': bool(cleared_sessions),
                'cleared_count': len(cleared_sessions),
                'deleted_remote': delete_remote,
                'previous_sessions': cleared_sessions,
            }

        existing = self.session_store.get_session(project_id, session_scope=session_scope)
        cleared = self.session_store.clear_session(project_id, session_scope=session_scope)
        if delete_remote and existing:
            self._delete_remote_session(existing)
        return {
            'project_id': project_id,
            'session_scope': session_scope,
            'cleared': cleared is not None,
            'deleted_remote': delete_remote,
            'previous_session': cleared,
        }

    def analyze_pbip(self, project: PBIPProject) -> Dict[str, Any]:
        return self.analyze_project_summary(self._project_to_summary(project), focus='architecture')

    def evaluate_pbip_quality(self, project: PBIPProject) -> Dict[str, Any]:
        return self.evaluate_project_quality(self._project_to_summary(project))

    def optimize_pbip(self, project: PBIPProject) -> Dict[str, Any]:
        return self.optimize_project(self._project_to_summary(project))

    def safe_delete_context_resources(
        self,
        vector_store_id: Optional[str],
        foundry_file_id: Optional[str],
    ) -> None:
        for resource_type, resource_id in (
            ('vector_store', vector_store_id),
            ('file', foundry_file_id),
        ):
            if not resource_id:
                continue
            try:
                if resource_type == 'vector_store':
                    self.project_client.agents.vector_stores.delete(resource_id)
                else:
                    self.project_client.agents.files.delete(resource_id)
            except Exception:
                continue

    def _run_agent_prompt(
        self,
        instructions: str,
        prompt: str,
        vector_store_id: Optional[str] = None,
        project_id: Optional[str] = None,
        session_scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        use_persistent_session = bool(settings.foundry_persistent_sessions_enabled and project_id)
        agent = None
        thread = None
        agent_id: Optional[str] = None
        thread_id: Optional[str] = None
        session_info: Optional[dict[str, Any]] = None
        try:
            if use_persistent_session:
                instructions_hash = uuid.uuid5(uuid.NAMESPACE_OID, instructions).hex
                session = self.session_store.get_session(
                    project_id or '',
                    session_scope=session_scope,
                ) or {}
                thread_id = session.get('thread_id')
                agent_id = session.get('agent_id')
                session_vector_store_id = session.get('vector_store_id')
                session_instructions_hash = session.get('instructions_hash')

                needs_new_agent = (
                    not agent_id
                    or session_vector_store_id != vector_store_id
                    or session_instructions_hash != instructions_hash
                )

                if needs_new_agent:
                    safe_project_id = re.sub(r'[^a-zA-Z0-9_-]', '-', project_id or 'project')[:24]
                    agent_kwargs: Dict[str, Any] = {
                        'model': self.model_deployment,
                        'name': f'pbip-rag-{safe_project_id}-{uuid.uuid4().hex[:6]}',
                        'instructions': instructions,
                    }
                    if vector_store_id:
                        file_search = FileSearchTool(vector_store_ids=[vector_store_id])
                        agent_kwargs['tools'] = file_search.definitions
                        agent_kwargs['tool_resources'] = file_search.resources
                    agent = self.project_client.agents.create_agent(**agent_kwargs)
                    agent_id = agent.id

                if not thread_id:
                    thread = self.project_client.agents.threads.create()
                    thread_id = thread.id

                session_info = self.session_store.upsert_session(
                    project_id or '',
                    session_scope=session_scope,
                    agent_id=agent_id,
                    thread_id=thread_id,
                    vector_store_id=vector_store_id,
                    instructions_hash=instructions_hash,
                    persistent=True,
                )
            else:
                agent_kwargs = {
                    'model': self.model_deployment,
                    'name': f'pbip-rag-{uuid.uuid4().hex[:8]}',
                    'instructions': instructions,
                }
                if vector_store_id:
                    file_search = FileSearchTool(vector_store_ids=[vector_store_id])
                    agent_kwargs['tools'] = file_search.definitions
                    agent_kwargs['tool_resources'] = file_search.resources

                agent = self.project_client.agents.create_agent(**agent_kwargs)
                thread = self.project_client.agents.threads.create()
                agent_id = agent.id
                thread_id = thread.id

            self.project_client.agents.messages.create(
                thread_id=thread_id,
                role='user',
                content=prompt,
            )
            run = self.project_client.agents.runs.create_and_process(
                thread_id=thread_id,
                agent_id=agent_id,
            )
            run_status = self._normalize_run_status(getattr(run, 'status', ''))
            if run_status not in {'completed', 'succeeded'}:
                raise RuntimeError(f'Azure AI run did not complete successfully: {run_status or "unknown"}')

            if use_persistent_session and project_id:
                session_info = self.session_store.increment_run_count(
                    project_id,
                    session_scope=session_scope,
                )

            answer = ''
            citations: List[Dict[str, Any]] = []
            for message in self.project_client.agents.messages.list(thread_id=thread_id):
                role = self._normalize_run_status(getattr(message, 'role', ''))
                if role not in {'assistant', 'agent'}:
                    continue
                answer, citations = self._extract_message_content(message)
                if answer:
                    break

            if not answer:
                raise RuntimeError('Azure AI returned no assistant message.')
            result = {
                'answer': answer,
                'citations': citations,
            }
            if session_info is not None:
                result['foundry_session'] = {
                    'session_key': session_info.get('session_key') or self._compose_session_key(project_id, session_scope),
                    'project_id': session_info.get('project_id'),
                    'session_scope': session_info.get('session_scope'),
                    'agent_id': session_info.get('agent_id'),
                    'thread_id': session_info.get('thread_id'),
                    'run_count': session_info.get('run_count', 0),
                    'last_used_utc': session_info.get('last_used_utc'),
                    'persistent': True,
                }
            return result
        finally:
            if settings.ai_cleanup_temp_agents and not use_persistent_session:
                if thread is not None:
                    try:
                        self.project_client.agents.threads.delete(thread.id)
                    except Exception:
                        pass
                if agent is not None:
                    try:
                        self.project_client.agents.delete_agent(agent.id)
                    except Exception:
                        pass

    def _extract_message_content(self, message: Any):
        texts: List[str] = []
        citations: List[Dict[str, Any]] = []

        if hasattr(message, 'text_messages'):
            for text_message in getattr(message, 'text_messages', []):
                text_value = getattr(getattr(text_message, 'text', None), 'value', None)
                if text_value:
                    texts.append(text_value)
                citations.extend(self._extract_annotations(getattr(getattr(text_message, 'text', None), 'annotations', [])))
        elif hasattr(message, 'content'):
            for item in getattr(message, 'content', []):
                text_object = getattr(item, 'text', None)
                text_value = getattr(text_object, 'value', None)
                if text_value:
                    texts.append(text_value)
                citations.extend(self._extract_annotations(getattr(text_object, 'annotations', [])))

        return '\n'.join(texts).strip(), citations

    def _extract_annotations(self, annotations: Any) -> List[Dict[str, Any]]:
        extracted: List[Dict[str, Any]] = []
        for annotation in annotations or []:
            citation = {
                'text': getattr(annotation, 'text', None),
                'type': None,
                'file_id': None,
                'url': None,
            }
            file_citation = getattr(annotation, 'file_citation', None)
            url_citation = getattr(annotation, 'url_citation', None)
            if file_citation is not None:
                citation['type'] = 'file_citation'
                citation['file_id'] = getattr(file_citation, 'file_id', None)
            if url_citation is not None:
                citation['type'] = 'url_citation'
                citation['url'] = getattr(url_citation, 'url', None)
            extracted.append(citation)
        return extracted

    def _parse_json_payload(self, text: str) -> Dict[str, Any]:
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            match = re.search(r'```json\s*(.*?)```', text, flags=re.DOTALL)
            if match:
                return json.loads(match.group(1))
            raise ValueError('Azure AI returned a non-JSON response where JSON was expected.')

    def _normalize_run_status(self, status: Any) -> str:
        raw = str(status or '').strip().lower()
        if '.' in raw:
            raw = raw.rsplit('.', maxsplit=1)[-1]
        return raw

    def _delete_remote_session(self, session: dict[str, Any]) -> None:
        thread_id = session.get('thread_id')
        agent_id = session.get('agent_id')
        if thread_id:
            try:
                self.project_client.agents.threads.delete(thread_id)
            except Exception:
                pass
        if agent_id:
            try:
                self.project_client.agents.delete_agent(agent_id)
            except Exception:
                pass

    @staticmethod
    def _compose_session_key(project_id: Optional[str], session_scope: Optional[str]) -> str:
        normalized_project = str(project_id or '').strip() or 'project'
        normalized_scope = str(session_scope or '').strip()
        if not normalized_scope:
            return normalized_project
        return f'{normalized_project}::{normalized_scope}'

    def _project_to_summary(self, project: PBIPProject) -> Dict[str, Any]:
        return {
            'name': project.name,
            'tables': [
                {
                    'name': table.name,
                    'columns': table.columns,
                    'measures': [measure.name for measure in table.measures],
                }
                for table in project.tables
            ],
            'relationships': [
                {
                    'name': rel.name,
                    'from_table': rel.from_table,
                    'to_table': rel.to_table,
                }
                for rel in project.relationships
            ],
            'reports': [
                {
                    'name': report.name,
                    'pages': report.pages,
                }
                for report in project.reports
            ],
            'metadata': project.metadata,
        }

    def _compact_project_summary(self, project_summary: Dict[str, Any]) -> Dict[str, Any]:
        counts = (project_summary or {}).get('counts') or {}
        tables = []
        for table in (project_summary or {}).get('tables', [])[:25]:
            tables.append(
                {
                    'name': table.get('name'),
                    'columns': list((table.get('columns') or [])[:30]),
                    'measures': list((table.get('measures') or [])[:20]),
                }
            )

        relationships = []
        for relationship in (project_summary or {}).get('relationships', [])[:25]:
            relationships.append(
                {
                    'name': relationship.get('name'),
                    'from_table': relationship.get('from_table'),
                    'from_column': relationship.get('from_column'),
                    'to_table': relationship.get('to_table'),
                    'to_column': relationship.get('to_column'),
                }
            )

        reports = []
        for report in (project_summary or {}).get('reports', [])[:10]:
            reports.append(
                {
                    'name': report.get('name'),
                    'pages': list((report.get('pages') or [])[:10]),
                    'visual_types': list(((report.get('metadata') or {}).get('visual_types') or [])[:20]),
                }
            )

        return {
            'name': (project_summary or {}).get('name'),
            'path': (project_summary or {}).get('path'),
            'counts': counts,
            'tables': tables,
            'relationships': relationships,
            'reports': reports,
            'external_bindings': list(((project_summary or {}).get('external_bindings') or [])[:10]),
        }

    def _summarize_tools_for_planning(self, tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        summarized: List[Dict[str, Any]] = []
        for tool in tools[:50]:
            schema = tool.get('input_schema') or {}
            properties = schema.get('properties') if isinstance(schema, dict) else {}
            summarized.append(
                {
                    'name': tool.get('name'),
                    'description': self._trim_text(tool.get('description'), 300),
                    'argument_names': list(properties.keys())[:20] if isinstance(properties, dict) else [],
                    'required_arguments': list((schema.get('required') or [])[:20]) if isinstance(schema, dict) else [],
                }
            )
        return summarized

    def _summarize_prompts_for_planning(self, prompts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        summarized: List[Dict[str, Any]] = []
        for prompt in prompts[:25]:
            arguments = prompt.get('arguments') or []
            summarized.append(
                {
                    'name': prompt.get('name'),
                    'description': self._trim_text(prompt.get('description'), 300),
                    'arguments': [
                        {
                            'name': argument.get('name'),
                            'required': argument.get('required'),
                        }
                        for argument in arguments[:10]
                        if isinstance(argument, dict)
                    ],
                }
            )
        return summarized

    def _summarize_connect_prompt(self, connect_prompt: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not connect_prompt:
            return None

        messages = []
        for message in (connect_prompt.get('messages') or [])[:4]:
            if isinstance(message, dict):
                content = message.get('content')
            else:
                content = getattr(message, 'content', None)

            if isinstance(content, list):
                content_text = ' '.join(
                    str(item.get('text') or item)
                    for item in content[:6]
                    if item is not None
                )
            else:
                content_text = str(content or '')

            messages.append(self._trim_text(content_text, 800))

        return {
            'name': connect_prompt.get('name'),
            'description': self._trim_text(connect_prompt.get('description'), 300),
            'messages': messages,
        }

    def _summarize_transcript(self, transcript: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        summarized: List[Dict[str, Any]] = []
        for step in transcript[-6:]:
            result = step.get('result') or {}
            summarized.append(
                {
                    'tool_name': step.get('tool_name'),
                    'reason': self._trim_text(step.get('reason'), 300),
                    'arguments': step.get('arguments') or {},
                    'result': {
                        'is_error': result.get('is_error', False),
                        'content': [self._trim_text(item, 500) for item in (result.get('content') or [])[:3]],
                    },
                }
            )
        return summarized

    def _trim_text(self, value: Any, limit: int) -> str:
        text = '' if value is None else str(value).strip()
        if len(text) <= limit:
            return text
        return f'{text[: max(0, limit - 3)]}...'
