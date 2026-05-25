"""Central message router for Teams conversations.

This is the entry point for all incoming Teams messages. It:
1. Checks for direct commands (help, show/hide ids, approve, etc.)
2. Handles file attachments (Excel/CSV uploads, screenshots)
3. Delegates to the guided flow engine if a multi-step flow is active
4. Routes through the LLM chat agent for natural language understanding
5. Falls back to keyword matching when Azure OpenAI is unavailable

Heavy logic is delegated to focused modules:
- ``conversation.py`` — history persistence and user preferences
- ``data_sources.py`` — data source scanning and project lookup
- ``services.py`` — backend service calls (analyst, change, progress)
- ``flow_engine.py`` — multi-step guided workflow state machine
- ``chat_agent.py`` — LLM integration with function-calling
"""

import logging
import re
from typing import Any, Dict, List, Optional

from config.settings import settings
from src.teams import formatters
from src.teams.conversation import ConversationManager
from src.teams.data_sources import DataSourceManager
from src.teams.data_utils import extract_attachments
from src.teams.flow_engine import FlowEngine
from src.teams.graph_client import MicrosoftGraphClient
from src.teams.services import ServiceRunner
from src.teams.session_store import SessionStore, UserPreferenceStore

logger = logging.getLogger(__name__)

# File extension sets for attachment classification
EXCEL_EXTENSIONS = {'.xlsx', '.xls', '.csv'}
IMAGE_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp'}

# ---------------------------------------------------------------------------
# Fallback keyword sets — used only when Azure OpenAI is not configured.
# ---------------------------------------------------------------------------
_SMALL_TALK = frozenset({
    'hi', 'hello', 'hey', 'good morning', 'good afternoon', 'good evening',
    'thanks', 'thank you',
})
_CREATE_POWER_BI = frozenset({
    'create power bi', 'new power bi', 'build power bi', 'start power bi',
})
_PROGRESS_QUERIES = frozenset({
    'what is happening', 'progress', 'loading', 'what is the status',
})
_POWERBI_KEYWORDS = frozenset({
    'power bi', 'powerbi', 'pbip', 'report', 'dashboard', 'dataset',
    'data model', 'semantic model', 'visual', 'measure', 'dax', 'excel',
    'ingest', 'ingestion', 'table', 'column', 'kpi', 'trend', 'filter',
    'slicer', 'fabric', 'datasource', 'data source', 'sources',
})
_CHANGE_PHRASES = frozenset({
    'change report', 'update report', 'modify report', 'change the report',
    'adjust dashboard', 'change visual', 'update semantic model',
})


def _create_chat_agent() -> Optional[Any]:
    """Create a ChatAgent if any configured MAF backend is available.

    Returns None when the LLM is unavailable, causing the router to
    fall back to keyword-based intent matching.
    """
    from src.teams.chat_agent import ChatAgent
    try:
        agent = ChatAgent(
            endpoint=settings.azure_openai_endpoint or "",
            api_key=settings.azure_openai_key or "",
            deployment=settings.azure_openai_deployment or "",
            foundry_project_endpoint=settings.azure_ai_project_endpoint or "",
            foundry_model=settings.azure_ai_model_deployment or "",
            backend_preference=settings.teams_chat_backend,
        )
        logger.info("LLM chat agent enabled via backend=%s", getattr(agent, "backend", "unknown"))
        return agent
    except Exception as exc:
        logger.info("LLM chat agent disabled: %s", exc)
        return None


class MessageRouter:
    """Central dispatcher for all Teams messages.

    Orchestrates between direct commands, guided flows, and LLM-powered
    routing.  Delegates heavy logic to focused helper classes.
    """

    # Tool calls that return information for the LLM to process further,
    # rather than being final responses to the user.  When the LLM calls
    # one of these, we feed the result back so it can make a follow-up
    # action call (e.g. get_design_guidelines → add_visual_to_report).
    _INFORMATIONAL_ACTIONS = frozenset({
        'get_design_guidelines',
        'show_data_sources',
        'get_project_details',
        'query_data_source',
        'fabric_list_workspace',
    })

    def __init__(
        self,
        sessions: SessionStore,
        preferences: UserPreferenceStore,
        graph: MicrosoftGraphClient,
        messenger: Optional[Any] = None,
    ):
        self.sessions = sessions
        self.graph = graph

        # Sub-components for focused responsibilities
        self.flow = FlowEngine(sessions, graph)
        self.chat_agent = _create_chat_agent()
        self.conversation = ConversationManager(sessions, preferences)
        self.data_sources = DataSourceManager(sessions, graph)
        self.services = ServiceRunner(
            sessions, self.chat_agent, graph, messenger=messenger,
        )

    # -- main entry point ----------------------------------------------------

    def process(
        self,
        text: str,
        session_key: str,
        user_id: str = '',
        attachments: Optional[List[Dict[str, Any]]] = None,
    ) -> str:
        """Process a Teams message and return the response text.

        This is the single entry point for all incoming messages.
        Processing order:
        1. Empty text with attachments → handle attachments
        2. Flow recovery for stateless replica hops
        3. Direct commands (help, menu, approve, etc.)
        4. File attachments (Excel, images)
        5. Active guided flow (multi-step wizard)
        6. LLM-powered routing and response generation
        """
        attachments = attachments or []

        # Empty message — check for attachments or show help
        if not text:
            if attachments:
                return self._handle_attachments_only(session_key, user_id, attachments)
            return formatters.help_text()

        # Strip HTML tags (Teams Bot Framework may include <at> mentions)
        clean_text = re.sub(r'<[^>]+>', '', text).strip()
        if clean_text != text:
            logger.info('Stripped HTML from message: %r -> %r', text[:100], clean_text[:100])
            text = clean_text
        lowered = text.lower().strip()
        show_ids = self.conversation.get_show_ids(session_key, user_id)

        # Flow recovery: if session was lost (container restart), try
        # to resume from a bare numeric or URL response
        if self.flow.should_recover(session_key, text, lowered):
            recovery = self.flow.recover_flow(session_key, text, lowered, show_ids)
            if recovery:
                return recovery

        # -- Direct commands (no LLM needed) ---------------------------------
        if lowered in {'help', '/help'}:
            return formatters.help_text()
        if lowered in {'prompts', '/prompts', 'menu', 'start'}:
            return formatters.prompt_menu()
        if lowered in {'show ids', 'show id', 'show technical ids'}:
            self.conversation.set_show_ids(session_key, user_id, True)
            return 'Technical IDs will now be shown in responses.'
        if lowered in {'hide ids', 'hide id', 'hide technical ids'}:
            self.conversation.set_show_ids(session_key, user_id, False)
            return 'Technical IDs are now hidden.'
        if lowered.startswith('approve '):
            return self.services.approve_run(text)
        if lowered.startswith('execute '):
            return self.services.execute_run(text)
        if lowered.startswith('status '):
            return self.services.get_run_status(text.split(maxsplit=1)[1].strip())

        # -- Attachments (handle before LLM) ---------------------------------
        if attachments:
            excel = extract_attachments(attachments, EXCEL_EXTENSIONS)
            if excel:
                return self.flow.start_proactive_attachment(session_key, excel[0])
            images = extract_attachments(attachments, IMAGE_EXTENSIONS)
            if images:
                return self.services.run_visual_analysis(session_key, '', images)

        # -- Active guided flow (takes priority over LLM) --------------------
        flow_msg = self.flow.handle_step(
            session_key, text, lowered, attachments, show_ids=show_ids,
        )
        if flow_msg is not None:
            return flow_msg

        # -- Direct intent detection (bypasses LLM for high-confidence cases) --
        direct = self._try_direct_visual_action(session_key, text, lowered)
        if direct is not None:
            self.conversation.save_turn(session_key, text, direct)
            return direct

        # -- LLM-powered routing ---------------------------------------------
        return self._chat_respond(session_key, text)

    # -- Direct add-visual detection ----------------------------------------

    # Chart types we can detect without an LLM
    _CHART_TYPE_RE = re.compile(
        r'(pie\s*chart|bar\s*chart|column\s*chart|line\s*chart|area\s*chart|'
        r'donut\s*chart|scatter\s*chart|waterfall\s*chart|funnel\s*chart|'
        r'ribbon\s*chart|treemap|gauge|kpi\b|card\b|table\b|matrix|slicer|'
        r'clustered\s*bar|stacked\s*bar|clustered\s*column|stacked\s*column|'
        r'barchart|piechart|linechart|donut)',
        re.IGNORECASE,
    )

    # Phrases that signal "add a new visual"
    _ADD_INTENT_RE = re.compile(
        r'(add\s+a|add\s+an|i\s+want\s+a|i\s+need\s+a|put\s+a|'
        r'create\s+a|insert\s+a|place\s+a|next\s+to|beside|alongside|'
        r'another\s+|new\s+)',
        re.IGNORECASE,
    )

    # Phrases to extract a report name: "edit <name> report" / "the <name> report" / "report <name>"
    _REPORT_NAME_RE = re.compile(
        r'(?:edit|update|modify|the|report)\s+(?:the\s+)?["\']?(\w[\w\s]{0,30}?)["\']?'
        r'\s*(?:report|dashboard)?',
        re.IGNORECASE,
    )

    def _try_direct_visual_action(
        self, session_key: str, text: str, lowered: str,
    ) -> Optional[str]:
        """Detect clear add-visual requests and execute them directly.

        Bypasses the LLM entirely for messages like:
        - "add a bar chart to the xyz report"
        - "edit xyz, I want a pie chart next to the bar chart"
        - "put a KPI card on the sales report"

        Returns the result string, or None to fall through to LLM routing.
        """
        logger.info('Direct intent check on: %r', lowered[:120])
        add_match = self._ADD_INTENT_RE.search(lowered)
        if not add_match:
            logger.info('No add-intent match found')
            return None

        # Find the chart type AFTER the add-intent phrase, so we pick the
        # chart the user wants to ADD, not one they're describing as existing
        # (e.g. "it has a pie chart and I want a barchart" → barchart)
        after_intent = lowered[add_match.start():]
        chart_match = self._CHART_TYPE_RE.search(after_intent)
        if not chart_match:
            logger.info('Add-intent matched but no chart type found after: %r', after_intent[:80])
            return None

        visual_type = chart_match.group(0).strip()

        # Try to extract report name from the message
        report_name = ''
        # Look for "edit <name>" or "the <name> report"
        name_match = re.search(
            r'(?:edit|update|modify)\s+(?:the\s+)?["\']?(\w[\w\s]{0,30}?)["\']?'
            r'(?:\s+report|\s*,|\s+it)',
            lowered,
        )
        if name_match:
            candidate = name_match.group(1).strip()
            # Filter out generic words that aren't report names
            if candidate not in {'the', 'a', 'an', 'my', 'this', 'that', 'our'}:
                report_name = candidate

        # Also check session for last-used report
        if not report_name:
            session = self.sessions.get(session_key) or {}
            last = session.get('last_artifacts') or {}
            report_name = last.get('fabric_report_name', '') or last.get('report_name', '')

        logger.info(
            'Direct visual intent detected: type=%s report=%s instruction=%s',
            visual_type, report_name, text[:80],
        )

        self.conversation.save_action_summary(
            session_key, 'add_visual_to_report',
            f"Added {visual_type} to report",
        )
        return self.services.add_visual_to_report(
            session_key,
            visual_type=visual_type,
            fields={},
            report_name=report_name,
            instruction=text,
        )

    # -- LLM orchestration ---------------------------------------------------

    def _chat_respond(self, session_key: str, text: str) -> str:
        """Route through the LLM chat agent, fall back to keywords if unavailable."""
        if self.chat_agent is None:
            result = self._fallback_respond(session_key, text)
            self.conversation.save_turn(session_key, text, result)
            return result

        # Build context for the LLM
        history = self.conversation.get_history(session_key)
        session = self.sessions.get(session_key) or {}
        last = session.get('last_artifacts') or {}
        context = {
            'last_report': last.get('report_name'),
            'last_run_id': last.get('run_id'),
            'active_flow': session.get('step'),
            'last_project': last.get('project_name'),
            'last_dataset_columns': last.get('dataset_columns'),
            'action_summaries': self.conversation.get_action_summaries(session_key),
        }

        # Get LLM response (may include a tool call).
        # If the LLM calls an informational-only tool (e.g. get_design_guidelines,
        # show_data_sources, query_data_source), feed the result back and let it
        # make a follow-up action call.  Max 2 rounds to avoid infinite loops.
        max_rounds = 3
        for _round in range(max_rounds):
            response = self.chat_agent.respond(text, history, context)

            if not response.has_action:
                # Guard against hallucinated "I've done it" responses for
                # edit requests where the LLM didn't actually call a tool.
                lowered = text.lower()
                if any(kw in lowered for kw in ('edit', 'add', 'change', 'want a', 'put a', 'chart', 'visual')):
                    direct = self._try_direct_visual_action(session_key, text, lowered)
                    if direct is not None:
                        result = direct
                        break
                result = response.text
                break

            result = self._execute_action(
                session_key, response.action, response.action_args, text,
            )

            # Actions that produce data for the LLM to act on (not final answers)
            if response.action in self._INFORMATIONAL_ACTIONS and _round < max_rounds - 1:
                # Append the tool result to history so the LLM can use it
                history = list(history) + [
                    {'role': 'assistant', 'content': f'[Called {response.action}]'},
                    {'role': 'user', 'content': f'Tool result:\n{result[:1500]}\n\nNow proceed with the original request: {text}'},
                ]
                continue

            break

        # Persist the turn for future context
        self.conversation.save_turn(session_key, text, result)
        return result

    def _execute_action(
        self, session_key: str, action: str, args: Dict[str, Any], original_text: str,
    ) -> str:
        """Dispatch an LLM tool call to the appropriate handler.

        Each tool name maps to a method on one of the sub-components.
        Action summaries are saved for long-term context.
        """
        if action == 'start_create_power_bi':
            data_source = args.get('data_source')
            self.conversation.save_action_summary(
                session_key, 'create_power_bi',
                f"Started Power BI creation wizard{' for ' + data_source if data_source else ''}",
            )
            return self.flow.start_create_power_bi(session_key, data_source=data_source)

        if action == 'run_analysis':
            question = args.get('question', original_text)
            return self.services.run_analyst(session_key, question, self.conversation)

        if action == 'change_report':
            request = args.get('request', original_text)
            self.conversation.save_action_summary(
                session_key, 'change_report', f"Change request: {request[:80]}",
            )
            return self.services.run_change_request(session_key, request, self.conversation)

        if action == 'rollback_last_change':
            self.conversation.save_action_summary(
                session_key, 'rollback_last_change', 'Rollback last report change',
            )
            return self.services.rollback_last_change(session_key)

        if action == 'run_pbviz_agent':
            request = args.get('request', original_text)
            self.conversation.save_action_summary(
                session_key, 'run_pbviz_agent', f"PBVIZ request: {request[:80]}",
            )
            return self.services.run_pbviz_agent(session_key, request, self.conversation)

        if action == 'run_mcp_pbip_editor_agent':
            instruction = args.get('instruction', original_text)
            project_id = args.get('project_id', '')
            self.conversation.save_action_summary(
                session_key, 'run_mcp_pbip_editor_agent', f"MCP edit: {instruction[:80]}",
            )
            return self.services.run_mcp_pbip_editor_agent(
                session_key,
                instruction,
                project_id=project_id,
                conversation_manager=self.conversation,
            )

        if action == 'run_database_agent':
            request = args.get('request', original_text)
            self.conversation.save_action_summary(
                session_key, 'run_database_agent', f"Database request: {request[:80]}",
            )
            return self.services.run_database_agent(session_key, request, self.conversation)

        if action == 'check_progress':
            self.conversation.save_action_summary(
                session_key, 'check_progress', "User checked task progress",
            )
            return self.services.describe_progress(session_key)

        if action == 'show_data_sources':
            self.conversation.save_action_summary(
                session_key, 'show_data_sources', "Listed available data sources",
            )
            return self.data_sources.scan()

        if action == 'get_project_details':
            project_name = args.get('project_name', '')
            self.conversation.save_action_summary(
                session_key, 'get_project_details', f"Looked up project: {project_name}",
            )
            return self.data_sources.get_project_details(session_key, project_name)

        if action == 'create_dashboard_from_project':
            project_name = args.get('project_name', '')
            report_name = args.get('report_name', '')
            self.conversation.save_action_summary(
                session_key, 'create_dashboard_from_project',
                f"Creating dashboard from project: {project_name}",
            )
            return self.data_sources.create_dashboard(session_key, project_name, report_name)

        if action == 'add_visual_to_report':
            visual_type = args.get('visual_type', '')
            instruction = args.get('instruction', '') or original_text
            fields = args.get('fields', {})
            page_name = args.get('page_name', '')
            table_name = args.get('table_name', '')
            project_id = args.get('project_id', '')
            report_name = args.get('report_name', '')
            self.conversation.save_action_summary(
                session_key, 'add_visual_to_report',
                f"Added {visual_type} to report",
            )
            return self.services.add_visual_to_report(
                session_key, visual_type, fields,
                page_name=page_name, table_name=table_name,
                project_id=project_id, report_name=report_name,
                instruction=instruction,
            )

        if action == 'remove_visual_from_report':
            visual_type = args.get('visual_type', '')
            page_name = args.get('page_name', '')
            report_name = args.get('report_name', '')
            self.conversation.save_action_summary(
                session_key, 'remove_visual_from_report',
                f"Removed {visual_type} from report",
            )
            return self.services.remove_visual_from_report(
                session_key, visual_type=visual_type,
                page_name=page_name, report_name=report_name,
            )

        if action == 'create_custom_visual':
            visual_name = args.get('visual_name', '')
            description = args.get('description', '')
            data_roles = args.get('data_roles')
            self.conversation.save_action_summary(
                session_key, 'create_custom_visual',
                f"Created custom visual: {visual_name}",
            )
            return self.services.create_custom_visual(
                session_key, visual_name, description, data_roles,
            )

        if action == 'sharepoint_browse_files':
            folder_path = args.get('folder_path', '')
            search_query = args.get('search_query', '')
            self.conversation.save_action_summary(
                session_key, 'sharepoint_browse_files',
                f"Browsed SharePoint{': ' + search_query if search_query else ''}",
            )
            return self.services.sharepoint_browse_files(
                session_key, folder_path=folder_path, search_query=search_query,
            )

        if action == 'sharepoint_download_and_process':
            file_path = args.get('file_path', '')
            project_name = args.get('project_name', '')
            self.conversation.save_action_summary(
                session_key, 'sharepoint_download_and_process',
                f"Downloaded from SharePoint: {file_path}",
            )
            return self.services.sharepoint_download_and_process(
                session_key, file_path=file_path, project_name=project_name,
            )

        if action == 'fabric_list_workspace':
            self.conversation.save_action_summary(
                session_key, 'fabric_list_workspace',
                "Listed Fabric workspace contents",
            )
            return self.services.fabric_list_workspace(session_key)

        if action == 'get_design_guidelines':
            query = args.get('query', '')
            self.conversation.save_action_summary(
                session_key, 'get_design_guidelines',
                f"Retrieved design guidelines: {query[:60]}",
            )
            return self.services.get_design_guidelines(session_key, query=query)

        if action == 'plan_and_execute_report_task':
            request = args.get('request', original_text)
            self.conversation.save_action_summary(
                session_key, 'plan_and_execute_report_task',
                f"Planned report task: {request[:60]}",
            )
            return self.services.plan_and_execute_report_task(
                session_key, request, self.conversation,
            )

        if action == 'query_data_source':
            question = args.get('question', '')
            project_id = args.get('project_id', '')
            self.conversation.save_action_summary(
                session_key, 'query_data_source',
                f"Queried data: {question[:60]}",
            )
            return self.services.query_data_source(
                session_key, question=question, project_id=project_id,
            )

        if action == 'capture_report_screenshot':
            project_id = args.get('project_id', '')
            page_name = args.get('page_name', '')
            self.conversation.save_action_summary(
                session_key, 'capture_report_screenshot',
                'Captured report screenshot',
            )
            return self.services.capture_report_screenshot(
                session_key, project_id=project_id, page_name=page_name,
            )

        # Unknown action — show help
        return formatters.help_text()

    # -- keyword fallback ----------------------------------------------------

    def _fallback_respond(self, session_key: str, text: str) -> str:
        """Keyword-based fallback when Azure OpenAI is not configured.

        Matches user text against known keyword sets and routes to
        the appropriate handler.  This is a last resort — the LLM
        path should handle nearly all messages in production.
        """
        lowered = text.lower().strip()

        if lowered in _SMALL_TALK:
            return formatters.small_talk_response()
        if lowered in _CREATE_POWER_BI:
            return self.flow.start_create_power_bi(session_key)
        if lowered in _PROGRESS_QUERIES:
            return self.services.describe_progress(session_key)
        if lowered in {'create table', 'create database table', 'create table from datasource'}:
            return self.services.create_table_from_last(session_key)
        if self._is_data_source_question(lowered):
            return self.data_sources.scan()
        if self._looks_powerbi(lowered):
            if self._looks_change_request(lowered):
                return self.services.run_change_request(
                    session_key, text, self.conversation,
                )
            return self.services.run_analyst(session_key, text, self.conversation)
        return formatters.out_of_scope_response()

    # -- attachment handling -------------------------------------------------

    def _handle_attachments_only(
        self, session_key: str, user_id: str, attachments: List[Dict[str, Any]],
    ) -> str:
        """Handle a message with attachments but no text.

        Routes Excel/CSV files to the guided flow, and images to
        the visual analysis service.
        """
        session = self.sessions.get(session_key)

        # If in the upload step of a flow, route to the flow engine
        if session and session.get('step') == 'upload_excel':
            show_ids = self.conversation.get_show_ids(session_key, user_id)
            return (
                self.flow.handle_step(session_key, '', '', attachments, show_ids=show_ids)
                or formatters.help_text()
            )

        # Excel attachment → start guided flow
        excel = extract_attachments(attachments, EXCEL_EXTENSIONS)
        if excel:
            return self.flow.start_proactive_attachment(session_key, excel[0])

        # Image attachment → visual analysis
        images = extract_attachments(attachments, IMAGE_EXTENSIONS)
        if images:
            return self.services.run_visual_analysis(session_key, '', images)

        return (
            'Attachment received. Send `create power bi` to start guided setup, '
            'or `analyze visual` for screenshot review.'
        )

    # -- classification helpers (for keyword fallback) -----------------------

    @staticmethod
    def _is_data_source_question(lowered: str) -> bool:
        """Check if the message is asking about available data sources."""
        has_source = any(
            t in lowered for t in ('datasource', 'data source', 'sources', 'source')
        )
        has_query = any(
            t in lowered for t in ('access', 'available', 'have', 'list', 'can use')
        )
        return has_source and has_query

    @staticmethod
    def _looks_powerbi(lowered: str) -> bool:
        """Check if the message contains Power BI-related keywords."""
        return any(kw in lowered for kw in _POWERBI_KEYWORDS)

    @staticmethod
    def _looks_change_request(lowered: str) -> bool:
        """Check if the message is a report change/modification request."""
        return any(phrase in lowered for phrase in _CHANGE_PHRASES)
