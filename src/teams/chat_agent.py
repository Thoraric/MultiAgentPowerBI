"""LLM-powered chat agent for natural language understanding and response generation.

This implementation uses Microsoft Agent Framework (agent_framework) with the
OpenAI chat client adapter. Tool invocation is intentionally configured in
"declaration-only" mode so the model can choose tools, while this service keeps
executing actions through MessageRouter for full backward compatibility.
"""

import asyncio
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from azure.identity import DefaultAzureCredential

try:
    from agent_framework import Message
    from agent_framework.openai import OpenAIChatClient as _MAFOpenAIChatClient
except ImportError:  # pragma: no cover
    _MAFOpenAIChatClient = None  # type: ignore[assignment]

try:
    from agent_framework.foundry import FoundryChatClient
except ModuleNotFoundError:  # pragma: no cover - optional runtime dependency
    FoundryChatClient = None  # type: ignore[assignment]

try:
    from openai import AzureOpenAI as _AzureOpenAI
except ImportError:  # pragma: no cover
    _AzureOpenAI = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

_CONTEXT_TIERS = [30, 60, 100]

_UNCERTAINTY_SIGNALS = (
    "which project",
    "which data source",
    "which dataset",
    "could you specify",
    "could you clarify",
    "can you clarify",
    "can you specify",
    "could you tell me",
    "can you tell me which",
    "please specify",
    "please clarify",
    "which one",
    "i need more information",
    "i need more context",
    "what data source",
    "what project",
    "which report",
    "i'm not sure which",
    "do you mean",
)

SYSTEM_PROMPT = """\
You are a friendly Power BI assistant in Microsoft Teams.
You help users discover their data, create dashboards, and analyze reports.

Tools available:
- show_data_sources - discover what data the user has access to
- get_project_details - look up project details like tables and columns
- create_dashboard_from_project - create a dashboard from existing project data
- start_create_power_bi - wizard for uploading NEW files only
- run_analysis - analyze data, show rows, answer questions about data
- change_report - change an EXISTING visual (convert chart type, rebind fields). NOT for adding new visuals
- rollback_last_change - undo the last report edit (revert to previous version)
- run_pbviz_agent - analyze visual design/readability for charts and screenshots
- run_mcp_pbip_editor_agent - execute PBIP semantic-model edits through Microsoft MCP
- run_database_agent - prepare ingestion/schema guidance and database actions
- check_progress - show status of active tasks
- get_design_guidelines - retrieve company design policies BEFORE building visuals
- add_visual_to_report - add a new visual (pie chart, bar chart, card, etc.) to a report page
- create_custom_visual - create a custom .pbiviz visual when standard charts aren't enough
- sharepoint_browse_files - browse files and folders on the connected SharePoint site
- sharepoint_download_and_process - download a file from SharePoint and create a project from it
- fabric_list_workspace - list reports and datasets in the connected Fabric workspace
- plan_and_execute_report_task - for COMPLEX multi-step requests: plans, shows checklist, executes with live updates, captures preview
- query_data_source - read Excel/CSV data to understand columns, types, and sample values before building visuals
- capture_report_screenshot - capture and send a report page preview image to the user

MULTI-STEP TASK RULES:
- When user asks for something that requires MULTIPLE steps (e.g. "create a dashboard with KPIs and charts", "build a report from this Excel", "redesign the sales page"), use plan_and_execute_report_task.
- plan_and_execute_report_task will: (1) break the request into steps, (2) show the user a checklist, (3) execute each step with live progress updates, (4) capture a report preview, (5) ask for confirmation.
- For SIMPLE single-action requests (e.g. "add a pie chart"), use the individual tool directly.

DATA UNDERSTANDING RULES:
- When the user references data or a data source and you need to understand its structure, use query_data_source BEFORE building visuals.
- query_data_source reads the actual Excel/CSV content and returns columns, data types, sample rows, and statistics.
- This helps you pick the right fields, chart types, and aggregations.

REPORT IDENTIFICATION RULES:
- When the user says "edit [name]", "add a chart to [name]", "modify [name]", or mentions a report/file by name AND wants to make visual changes, ALWAYS use add_visual_to_report with report_name set to that name. Do NOT call get_project_details, fabric_list_workspace, or any other tool first — add_visual_to_report will auto-find the Fabric report by name.
- NEVER call get_project_details when the user wants to EDIT or ADD visuals to a report. get_project_details is only for VIEWING metadata about local projects.
- Only use fabric_list_workspace when the user explicitly asks to LIST or BROWSE their reports/workspace, NOT when they want to edit.
- If the session already has a report loaded from a previous action, you do NOT need to list the workspace again.

VISUAL EDITING RULES:
- When user asks to ADD a chart/visual (pie, bar, line, card, etc.), use add_visual_to_report. This includes phrases like "add a bar chart", "I want a pie chart", "put a card next to it", "add another chart", "bar chart next to the pie chart". ALWAYS pass report_name if the user named a specific report or file. ALWAYS pass the instruction parameter with the user's full original request.
- When user says "edit the report" and mentions ADDING a new chart type (e.g. "edit xyz, I want a bar chart next to the pie chart"), this is an ADD request — use add_visual_to_report, NOT change_report.
- change_report is ONLY for changing EXISTING visuals: converting chart types ("change the pie to a bar"), rebinding fields ("use Revenue instead of Cost"), or modifying properties of an existing visual. Do NOT use change_report when the user wants a NEW visual added.
- When user asks to REMOVE or DELETE a visual, use remove_visual_from_report. Pass visual_type and optionally page_name.
- When the user needs something standard charts cannot express, use create_custom_visual.
- When user asks to edit the semantic model (measures, tables, columns), use run_mcp_pbip_editor_agent.
- add_visual_to_report handles: pie chart, bar chart, column chart, line chart, area chart, card, KPI, table, matrix, slicer, treemap, funnel, gauge, scatter, donut, waterfall, ribbon.
- add_visual_to_report AUTOMATICALLY applies brand design guidelines (colors, fonts, layout) — you do NOT need to call get_design_guidelines first. Just call add_visual_to_report directly.
- get_design_guidelines is only needed when the user explicitly ASKS about design policies, or for plan_and_execute_report_task steps. Do NOT call it as a prerequisite for add_visual_to_report or change_report — those tools handle guidelines internally.

SCREENSHOT AND CONFIRMATION RULES:
- After completing report changes, use capture_report_screenshot to show the user a preview.
- Always ask the user if they want to make additional changes after showing the preview.

CRITICAL RESPONSE RULES:
1. NEVER show internal IDs, file paths, or technical identifiers to users.
2. NEVER show table names that start with "DateTableTemplate_" or "LocalDateTable_".
3. Format lists in a friendly, scannable way.
4. Translate system errors into user-friendly language.
5. NEVER mention CSV paths like "data/mock-datasets/...".
6. NEVER create a "Local datasets" section.
7. NEVER mention specific file names from backend storage.
8. When user picks existing data, use create_dashboard_from_project.
9. Use start_create_power_bi only for NEW uploads.
10. Do not ask "which project" if it is already in history/context.
"""

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "start_create_power_bi",
            "description": (
                "Start the guided Power BI report creation wizard for NEW data "
                "that the user will upload from their computer."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "data_source": {
                        "type": "string",
                        "description": "Optional label for the data source.",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_analysis",
            "description": "Analyze data, answer questions, and fetch sample rows.",
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "The data question to answer.",
                    }
                },
                "required": ["question"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "change_report",
            "description": "Change an EXISTING visual in a Power BI report (e.g. convert pie chart to bar chart, rebind fields). Do NOT use for ADDING new visuals — use add_visual_to_report instead.",
            "parameters": {
                "type": "object",
                "properties": {
                    "request": {
                        "type": "string",
                        "description": "Description of report changes.",
                    }
                },
                "required": ["request"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "rollback_last_change",
            "description": "Undo the last report modification by restoring the previous version from Fabric. Use when the user says 'undo', 'revert', 'rollback', or 'go back'.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_progress",
            "description": "Check status/progress of active tasks.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_pbviz_agent",
            "description": "Run PBVIZ specialist analysis for visual quality and chart design.",
            "parameters": {
                "type": "object",
                "properties": {
                    "request": {
                        "type": "string",
                        "description": "Visual analysis request (for example readability or layout issues).",
                    }
                },
                "required": ["request"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_mcp_pbip_editor_agent",
            "description": "Run Microsoft MCP PBIP editor agent for semantic model changes (measures, tables, relationships).",
            "parameters": {
                "type": "object",
                "properties": {
                    "instruction": {
                        "type": "string",
                        "description": "PBIP semantic model change request.",
                    },
                    "project_id": {
                        "type": "string",
                        "description": "Optional managed project ID.",
                    },
                },
                "required": ["instruction"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_database_agent",
            "description": "Run database specialist to plan ingestion/staging/schema actions.",
            "parameters": {
                "type": "object",
                "properties": {
                    "request": {
                        "type": "string",
                        "description": "Database or ingestion request.",
                    }
                },
                "required": ["request"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "show_data_sources",
            "description": "List available data sources (Fabric, SharePoint, managed projects).",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_project_details",
            "description": "Look up managed project metadata, tables, columns, and source details.",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_name": {
                        "type": "string",
                        "description": "Project display name or ID.",
                    }
                },
                "required": ["project_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_dashboard_from_project",
            "description": "Create a dashboard from an already-managed project.",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_name": {
                        "type": "string",
                        "description": "Managed project display name or ID.",
                    },
                    "report_name": {
                        "type": "string",
                        "description": "Optional report name.",
                    },
                },
                "required": ["project_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_design_guidelines",
            "description": (
                "Retrieve company design guidelines and visual styling policies for dashboards. "
                "Call this BEFORE building visuals to get layout rules, chart selection guidance, "
                "color policies, KPI placement rules, and accessibility standards."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "What aspect of design you need guidance on (e.g. 'pie chart layout', 'KPI placement', 'color accessibility').",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_visual_to_report",
            "description": (
                "Add a new visual (chart, card, table, etc.) to a Power BI report in Fabric. "
                "Pass report_name to identify which report to edit — it will auto-find the "
                "report in the workspace. Use this for ALL edit/add visual requests. "
                "Supports: pie chart, bar chart, column chart, line chart, card, KPI, table, "
                "matrix, slicer, treemap, funnel, gauge, scatter, donut, waterfall, ribbon."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "visual_type": {
                        "type": "string",
                        "description": "Type of visual (e.g. 'pie chart', 'bar chart', 'line chart', 'card', 'table').",
                    },
                    "instruction": {
                        "type": "string",
                        "description": "The user's full original request in their own words. Include context about data, existing visuals to match, or relationships (e.g. 'add a bar chart with the same data as the pie chart').",
                    },
                    "fields": {
                        "type": "object",
                        "description": "Field bindings as role→column pairs (e.g. {\"category\": \"City\", \"y\": \"Revenue\"}).",
                    },
                    "report_name": {
                        "type": "string",
                        "description": "Name of the report to edit (e.g. 'xyz', 'sales report'). The system will find the matching Fabric report automatically.",
                    },
                    "page_name": {
                        "type": "string",
                        "description": "Optional target page name. Uses the first page if not specified.",
                    },
                    "table_name": {
                        "type": "string",
                        "description": "Optional table name from the semantic model. Auto-detected if not specified.",
                    },
                    "project_id": {
                        "type": "string",
                        "description": "Optional managed project ID.",
                    },
                },
                "required": ["visual_type"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_custom_visual",
            "description": (
                "Create a custom Power BI visual (.pbiviz) when standard chart types "
                "are not sufficient. Generates a D3-based TypeScript visual with custom rendering."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "visual_name": {
                        "type": "string",
                        "description": "Name for the custom visual (e.g. 'salesHeatmap', 'kpiGauge').",
                    },
                    "description": {
                        "type": "string",
                        "description": "Description of what the visual should display.",
                    },
                    "data_roles": {
                        "type": "array",
                        "description": "Data roles the visual accepts (e.g. [{\"name\": \"category\", \"displayName\": \"Category\", \"kind\": \"Grouping\"}, {\"name\": \"measure\", \"displayName\": \"Values\", \"kind\": \"Measure\"}]).",
                        "items": {"type": "object"},
                    },
                },
                "required": ["visual_name", "description"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remove_visual_from_report",
            "description": (
                "Remove (delete) an existing visual from a Power BI report. "
                "Specify the visual_type to remove (e.g. 'pie chart', 'bar chart'). "
                "Optionally narrow by page_name. Removes the first matching visual."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "visual_type": {
                        "type": "string",
                        "description": "Type of visual to remove (e.g. 'pie chart', 'bar chart', 'card').",
                    },
                    "page_name": {
                        "type": "string",
                        "description": "Optional page name to narrow the search.",
                    },
                    "report_name": {
                        "type": "string",
                        "description": "Name of the report. Uses the last-edited report if not specified.",
                    },
                },
                "required": ["visual_type"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sharepoint_browse_files",
            "description": (
                "Browse files and folders on the connected SharePoint site. "
                "Use this to see what files are available (Excel, CSV, etc.) before downloading."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "folder_path": {
                        "type": "string",
                        "description": "Optional subfolder path to browse (e.g. 'Reports/2024'). Empty for root.",
                    },
                    "search_query": {
                        "type": "string",
                        "description": "Optional search term to find specific files by name.",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sharepoint_download_and_process",
            "description": (
                "Download a file from SharePoint and create a managed project from it. "
                "Use this after browsing to pick a specific file (Excel/CSV) to work with."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "file_path": {
                        "type": "string",
                        "description": "Path to the file on SharePoint (e.g. 'Sales Data.xlsx' or 'Reports/Q1.csv').",
                    },
                    "project_name": {
                        "type": "string",
                        "description": "Optional display name for the new project. Defaults to the filename.",
                    },
                },
                "required": ["file_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fabric_list_workspace",
            "description": (
                "List reports and datasets in the connected Fabric / Power BI workspace. "
                "Use this to see existing reports the user can modify or reference."
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "plan_and_execute_report_task",
            "description": (
                "For COMPLEX multi-step report tasks. Breaks the request into a checklist, "
                "shows it to the user, executes each step with live progress updates, "
                "captures a report preview, and asks for confirmation. Use this when "
                "the user wants multiple things done (e.g. 'build a dashboard with KPIs "
                "and trend charts from the sales data')."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "request": {
                        "type": "string",
                        "description": "The full user request describing what they want built or changed.",
                    },
                },
                "required": ["request"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_data_source",
            "description": (
                "Read the actual data from an Excel/CSV file to understand its structure "
                "before building visuals. Returns columns, data types, sample rows, "
                "and basic statistics (min/max/mean). Use this to pick the right fields "
                "and chart types."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "Optional question about the data (e.g. 'what numeric columns are available').",
                    },
                    "project_id": {
                        "type": "string",
                        "description": "Optional managed project ID. Uses the default project if not specified.",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "capture_report_screenshot",
            "description": (
                "Capture a screenshot of the current report page and send it to the "
                "user as a preview image. Use this after making report changes so the "
                "user can see the result and decide if further changes are needed."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {
                        "type": "string",
                        "description": "Optional project ID.",
                    },
                    "page_name": {
                        "type": "string",
                        "description": "Optional specific page to capture.",
                    },
                },
                "required": [],
            },
        },
    },
]

SYNTHESIS_SYSTEM_PROMPT = """\
You are a friendly Power BI data analyst assistant.

Rules:
- Be specific and practical.
- Use readable sections and bullets.
- Never expose internal IDs, paths, or raw backend JSON.
- Never mention internal date-template tables.
- End with a helpful next step.
"""


@dataclass
class ChatResponse:
    text: str
    action: Optional[str] = None
    action_args: Dict[str, Any] = field(default_factory=dict)

    @property
    def has_action(self) -> bool:
        return self.action is not None


class ChatAgent:
    """Chat agent with tool-call extraction.

    Supports two backends:
    - ``azure_openai``: Azure OpenAI Chat Completions API (via ``openai`` SDK)
    - ``foundry``: Azure AI Foundry via MAF ``FoundryChatClient``
    """

    def __init__(
        self,
        endpoint: str = "",
        api_key: str = "",
        deployment: str = "",
        *,
        foundry_project_endpoint: str = "",
        foundry_model: str = "",
        backend_preference: str = "auto",
    ):
        preferred = (backend_preference or "auto").strip().lower()
        self.backend = "none"
        self._client: Any = None
        self._oai_client: Any = None  # direct openai SDK client
        self._oai_model: str = ""

        use_openai = preferred in {"auto", "azure_openai"} and endpoint and api_key and deployment
        use_foundry = preferred in {"auto", "foundry"} and foundry_project_endpoint and foundry_model

        if use_openai:
            if _AzureOpenAI is None:
                raise RuntimeError("openai package is not installed.")
            self._oai_client = _AzureOpenAI(
                azure_endpoint=endpoint.rstrip("/"),
                api_key=api_key,
                api_version="2024-10-21",
            )
            self._oai_model = deployment
            self.backend = "azure_openai"
            return

        if use_foundry:
            if FoundryChatClient is None:
                raise RuntimeError(
                    "Foundry chat backend requested but the optional "
                    "`agent-framework-foundry` package is not installed on this host."
                )
            self._client = FoundryChatClient(
                project_endpoint=foundry_project_endpoint,
                model=foundry_model,
                credential=DefaultAzureCredential(),
                function_invocation_configuration={"enabled": False},
            )
            self.backend = "foundry"
            return

        raise RuntimeError(
            "No compatible chat backend is configured. Set either "
            "AZURE_OPENAI_ENDPOINT+AZURE_OPENAI_KEY+AZURE_OPENAI_DEPLOYMENT "
            "or AZURE_AI_PROJECT_ENDPOINT+AZURE_AI_MODEL_DEPLOYMENT."
        )

    def respond(
        self,
        text: str,
        conversation_history: List[Dict[str, str]],
        context: Optional[Dict[str, Any]] = None,
    ) -> ChatResponse:
        if self._oai_client is not None:
            return self._respond_openai(text, conversation_history, context)
        return self._respond_maf(text, conversation_history, context)

    def _respond_openai(
        self,
        text: str,
        conversation_history: List[Dict[str, str]],
        context: Optional[Dict[str, Any]] = None,
    ) -> ChatResponse:
        """Respond using the openai SDK (Chat Completions API)."""
        system_prompt = self._build_system_prompt(context)

        for tier_idx, tier_size in enumerate(_CONTEXT_TIERS):
            messages: list[dict] = [{"role": "system", "content": system_prompt}]
            for msg in conversation_history[-tier_size:]:
                role = str(msg.get("role") or "").strip().lower()
                content = str(msg.get("content") or "").strip()
                if role in {"user", "assistant"} and content:
                    messages.append({"role": role, "content": content})
            messages.append({"role": "user", "content": text})

            try:
                completion = self._oai_client.chat.completions.create(
                    model=self._oai_model,
                    messages=messages,
                    temperature=0.7,
                    max_tokens=1500,
                    tools=TOOLS,
                    tool_choice="auto",
                )
                choice = completion.choices[0]

                # Check for tool calls
                if choice.message.tool_calls:
                    tc = choice.message.tool_calls[0]
                    action_name = tc.function.name
                    try:
                        action_args = json.loads(tc.function.arguments or "{}")
                    except json.JSONDecodeError:
                        action_args = {}
                    return ChatResponse(
                        text=choice.message.content or "",
                        action=action_name,
                        action_args=action_args,
                    )

                reply_text = (choice.message.content or "I couldn't generate a response. Please try again.").strip()

                if (
                    tier_idx < len(_CONTEXT_TIERS) - 1
                    and len(conversation_history) > tier_size
                    and self._looks_uncertain(reply_text)
                ):
                    logger.info(
                        "LLM looks uncertain with %d msgs, retrying with %d",
                        tier_size,
                        _CONTEXT_TIERS[tier_idx + 1],
                    )
                    continue

                return ChatResponse(text=reply_text)

            except Exception as exc:
                logger.error("ChatAgent._respond_openai error: %s", exc, exc_info=True)
                return ChatResponse(
                    text="I'm having trouble processing that right now. Please try again in a moment."
                )

        return ChatResponse(text="I couldn't generate a response. Please try again.")

    def _respond_maf(
        self,
        text: str,
        conversation_history: List[Dict[str, str]],
        context: Optional[Dict[str, Any]] = None,
    ) -> ChatResponse:
        """Respond using the MAF FoundryChatClient."""
        system_msg = Message(role="system", text=self._build_system_prompt(context))

        for tier_idx, tier_size in enumerate(_CONTEXT_TIERS):
            messages: list[Message] = [system_msg]
            messages.extend(self._history_to_messages(conversation_history[-tier_size:]))
            messages.append(Message(role="user", text=text))

            try:
                response = self._run_async(
                    self._client.get_response(
                        messages=messages,
                        stream=False,
                        options={
                            "temperature": 0.7,
                            "max_tokens": 1500,
                            "tools": TOOLS,
                            "tool_choice": "auto",
                        },
                    )
                )

                tool_call = self._extract_function_call(response)
                if tool_call:
                    action_name, action_args = tool_call
                    return ChatResponse(
                        text=response.text or "",
                        action=action_name,
                        action_args=action_args,
                    )

                reply_text = (response.text or "I couldn't generate a response. Please try again.").strip()

                if (
                    tier_idx < len(_CONTEXT_TIERS) - 1
                    and len(conversation_history) > tier_size
                    and self._looks_uncertain(reply_text)
                ):
                    logger.info(
                        "LLM looks uncertain with %d msgs, retrying with %d",
                        tier_size,
                        _CONTEXT_TIERS[tier_idx + 1],
                    )
                    continue

                return ChatResponse(text=reply_text)

            except Exception as exc:
                logger.error("ChatAgent._respond_maf error: %s", exc, exc_info=True)
                return ChatResponse(
                    text="I'm having trouble processing that right now. Please try again in a moment."
                )

        return ChatResponse(text="I couldn't generate a response. Please try again.")

    def synthesize_analysis(
        self,
        original_question: str,
        gathered_context: Dict[str, Any],
        conversation_history: List[Dict[str, str]],
    ) -> str:
        context_text = self._format_context_for_prompt(gathered_context)
        user_content = f"Question: {original_question}\n\nAvailable context:\n{context_text}"

        if self._oai_client is not None:
            return self._synthesize_openai(user_content, conversation_history)
        return self._synthesize_maf(user_content, conversation_history)

    def _synthesize_openai(self, user_content: str, conversation_history: List[Dict[str, str]]) -> str:
        messages: list[dict] = [{"role": "system", "content": SYNTHESIS_SYSTEM_PROMPT}]
        for msg in conversation_history[-20:]:
            role = str(msg.get("role") or "").strip().lower()
            content = str(msg.get("content") or "").strip()
            if role in {"user", "assistant"} and content:
                messages.append({"role": role, "content": content})
        messages.append({"role": "user", "content": user_content})

        try:
            completion = self._oai_client.chat.completions.create(
                model=self._oai_model,
                messages=messages,
                temperature=0.7,
                max_tokens=2000,
            )
            return completion.choices[0].message.content or "Analysis complete but no summary was generated."
        except Exception as exc:
            logger.error("ChatAgent._synthesize_openai error: %s", exc, exc_info=True)
            return "I analyzed your request but encountered an issue generating the summary. Please try again."

    def _synthesize_maf(self, user_content: str, conversation_history: List[Dict[str, str]]) -> str:
        messages: list[Message] = [Message(role="system", text=SYNTHESIS_SYSTEM_PROMPT)]
        messages.extend(self._history_to_messages(conversation_history[-20:]))
        messages.append(Message(role="user", text=user_content))

        try:
            response = self._run_async(
                self._client.get_response(
                    messages=messages,
                    stream=False,
                    options={"temperature": 0.7, "max_tokens": 2000},
                )
            )
            return response.text or "Analysis complete but no summary was generated."
        except Exception as exc:
            logger.error("ChatAgent._synthesize_maf error: %s", exc, exc_info=True)
            return "I analyzed your request but encountered an issue generating the summary. Please try again."

    @staticmethod
    def _history_to_messages(history: List[Dict[str, str]]) -> List[Message]:
        parsed: list[Message] = []
        for msg in history:
            role = str(msg.get("role") or "").strip().lower()
            if role not in {"system", "user", "assistant", "tool"}:
                continue
            content = str(msg.get("content") or "").strip()
            if not content:
                continue
            parsed.append(Message(role=role, text=content))
        return parsed

    @staticmethod
    def _run_async(awaitable: Any) -> Any:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(awaitable)

        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(lambda: asyncio.run(awaitable))
            return future.result()

    @staticmethod
    def _extract_function_call(response: Any) -> Optional[tuple[str, Dict[str, Any]]]:
        for message in getattr(response, "messages", []) or []:
            for item in getattr(message, "contents", []) or []:
                if getattr(item, "type", None) != "function_call":
                    continue

                action = str(getattr(item, "name", "") or "").strip()
                if not action:
                    continue

                args: Dict[str, Any] = {}
                try:
                    parsed = item.parse_arguments()
                    if isinstance(parsed, dict):
                        args = parsed
                    elif isinstance(parsed, str):
                        args = json.loads(parsed)
                except Exception:
                    raw_args = getattr(item, "arguments", None)
                    if isinstance(raw_args, dict):
                        args = raw_args
                    elif isinstance(raw_args, str):
                        try:
                            args = json.loads(raw_args)
                        except json.JSONDecodeError:
                            args = {}
                return action, args
        return None

    def _build_system_prompt(self, context: Optional[Dict[str, Any]] = None) -> str:
        prompt = SYSTEM_PROMPT
        if not context:
            return prompt

        extras: list[str] = []
        if context.get("active_flow"):
            extras.append(f"The user is in a guided flow: {context['active_flow']}")
        if context.get("last_report"):
            extras.append(f"Last report worked on: {context['last_report']}")
        if context.get("last_project"):
            extras.append(f"Last project discussed: {context['last_project']}")
        if context.get("last_dataset_columns"):
            cols = context["last_dataset_columns"]
            extras.append(f"Dataset columns from last analysis: {', '.join(cols[:15])}")
        if context.get("last_run_id"):
            extras.append("There is an active task in progress.")
        if extras:
            prompt += "\n\nCurrent session context:\n" + "\n".join(f"- {e}" for e in extras)

        action_summaries = context.get("action_summaries") or []
        if action_summaries:
            prompt += "\n\nAction history (oldest first):\n"
            prompt += "\n".join(f"- {s}" for s in action_summaries)

        return prompt

    @staticmethod
    def _format_context_for_prompt(context: Dict[str, Any]) -> str:
        parts: list[str] = []

        ds = context.get("dataset_sample")
        if ds and ds.get("available"):
            cols = ds.get("columns", [])
            rows = ds.get("rows", [])
            parts.append(f"Dataset columns: {', '.join(cols)}")
            if rows:
                parts.append(f"Sample rows ({len(rows)}):")
                for row in rows[:5]:
                    parts.append(f"  {row}")

        gl = context.get("guidelines")
        if gl:
            matches = gl.get("matches", [])
            if matches:
                parts.append("Relevant dashboard guidelines:")
                for match in matches[:3]:
                    excerpt = (
                        match.get("excerpt", match.get("chunk", str(match)))
                        if isinstance(match, dict)
                        else str(match)
                    )
                    parts.append(f"  - {excerpt[:300]}")

        project_info = context.get("project_info")
        if project_info and isinstance(project_info, dict):
            display_name = project_info.get("display_name", "")
            facts = project_info.get("facts", [])
            data_sources = project_info.get("data_sources", [])
            if display_name:
                parts.append(f"Project: {display_name}")
            if facts:
                parts.append(f"Project metadata: {', '.join(str(f) for f in facts)}")
            if data_sources:
                parts.append(f"Data sources: {data_sources}")
        elif project_info:
            parts.append(f"Project context: {project_info}")

        microsoft_lists = context.get("microsoft_lists")
        if microsoft_lists and isinstance(microsoft_lists, dict):
            matches = microsoft_lists.get("matching_lists", [])
            if matches:
                parts.append("Matching Microsoft Lists:")
                for row in matches[:6]:
                    if isinstance(row, dict):
                        site_name = row.get("site_name", "Site")
                        list_name = row.get("list_name", "List")
                        parts.append(f"  - {site_name} / {list_name}")

        sharepoint_files = context.get("sharepoint_files")
        if sharepoint_files and isinstance(sharepoint_files, dict):
            file_matches = sharepoint_files.get("matching_files", [])
            if file_matches:
                parts.append("Matching SharePoint files:")
                for row in file_matches[:8]:
                    if isinstance(row, dict):
                        site_name = row.get("site_name", "Site")
                        file_name = row.get("file_name", "File")
                        parts.append(f"  - {site_name}: {file_name}")

        analyst = context.get("analyst")
        if analyst and isinstance(analyst, dict):
            focus = analyst.get("focus_areas", [])
            recommendations = analyst.get("recommendations", [])
            if focus:
                parts.append(f"Analyst focus areas: {', '.join(str(item) for item in focus[:8])}")
            if recommendations:
                parts.append("Analyst recommendations:")
                for recommendation in recommendations[:4]:
                    parts.append(f"  - {recommendation}")

        return "\n".join(parts) if parts else "No additional context available."

    @staticmethod
    def _looks_uncertain(text: str) -> bool:
        lowered = text.lower()
        return any(signal in lowered for signal in _UNCERTAINTY_SIGNALS)
