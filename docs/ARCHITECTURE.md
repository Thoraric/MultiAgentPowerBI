# AutomatedAgent — Complete System Documentation

> **Last updated:** 2026-04-15 (verified against `coassist-work-api:v12` in `rg-coassist-prod`)  
> **Runtime:** Python 3.11 · FastAPI · Azure Container Apps  
> **AI backbone:** Azure OpenAI (`gpt-4o-mini`) + Azure AI Foundry (agents, RAG, vector stores) + Microsoft Agent Framework skills
>
> **Channel mode:** Foundry-first (`TEAMS_CHANNEL_MODE=foundry_agent`) through `/api/teams/foundry/messages`. The legacy bot endpoint is deprecated.

---

## Table of Contents

1. [System Overview](#1-system-overview)
2. [High-Level Architecture](#2-high-level-architecture)
3. [Package Map](#3-package-map)
4. [Configuration (`config/`)](#4-configuration)
5. [API Layer (`src/api/`)](#5-api-layer)
6. [Teams Bot (`src/teams/`)](#6-teams-bot)
7. [Company Assistant Orchestrator (`src/company_assistant/`)](#7-company-assistant-orchestrator)
8. [Azure AI Integration (`src/azure_ai/`)](#8-azure-ai-integration)
9. [Project Store (`src/project_store/`)](#9-project-store)
10. [PBIP Editor (`src/pbip_editor/`)](#10-pbip-editor)
11. [Report Editor (`src/report_editor/`)](#11-report-editor)
12. [Power BI MCP (`src/powerbi_mcp/`)](#12-power-bi-mcp)
13. [Infrastructure & Deployment](#13-infrastructure--deployment)
14. [Data Flow Diagrams](#14-data-flow-diagrams)
15. [Environment Variables Reference](#15-environment-variables-reference)
16. [Dependencies](#16-dependencies)
17. [Tests](#17-tests)

---

## 1. System Overview

AutomatedAgent is an AI-powered Power BI assistant that lets users create, modify, analyse, and manage Power BI projects through:

- **Microsoft Teams bot** — conversational interface with guided workflows (primary user-facing surface)
- **REST API** — programmatic access to all capabilities (FastAPI / OpenAPI)

The system manages Power BI projects in the **PBIP (Power BI Project)** format, which stores semantic models and reports as text files that can be parsed, edited, and version-controlled.

### What it does

| Capability | Description |
|------------|-------------|
| **Create Power BI reports** | Guided 6-step wizard through Teams or API — upload data, choose destinations, submit build |
| **Analyse data** | Ask natural-language questions; the AI fetches samples, queries guidelines, and synthesises answers |
| **Modify reports** | LLM-planned edits to semantic models (via MCP) and report visuals (via ReportEditorService) |
| **Version control** | Every project is stored in a Git repository (dulwich); every edit creates a commit |
| **RAG context** | Upload context files (Excel, docs); they are vector-indexed in Azure AI Foundry for retrieval |
| **Learning loop** | Each run produces reusable lessons that improve future runs on the same project |

---

## 2. High-Level Architecture

```
┌────────────────────────────────────────────────────────────────────────┐
│                         ENTRY POINTS                                   │
│                                                                        │
│   Teams channel                     REST API                           │
│   (Foundry bridge)                  (FastAPI)                          │
│   POST /api/teams/foundry/messages  GET/POST /api/                     │
│                                       (v1, pbip, projects, ai,         │
│                                        system, tools, messages)        │
└────────┬───────────────────────────────────┬───────────────────────────┘
         │                                   │
         ▼                                   ▼
┌────────────────────────────────────────────────────────────────────────┐
│                        ORCHESTRATION LAYER                             │
│                                                                        │
│  MessageRouter ──→ ChatAgent (Azure OpenAI gpt-4o-mini)                │
│       │                  │                                             │
│       ├──→ FlowEngine     (guided workflow state machine)              │
│       ├──→ ConversationManager (history, preferences)                  │
│       ├──→ DataSourceManager (Fabric, SharePoint, PBIP discovery)      │
│       ├──→ ChecklistStore  (multi-step task state)                     │
│       ├──→ ProactiveNotifier (background status pushes)                │
│       └──→ ServiceRunner   (add_visual_to_report, analyst, QC, etc.)   │
│                                                                        │
│  CompanyAssistantService (planner → specialists → governance)          │
│       │                                                                │
│       ├── Planner & workflow                                           │
│       │     PlannerAgent · GovernanceAgent · ExecutionAgent            │
│       │                                                                │
│       ├── Data & source specialists                                    │
│       │     DatabaseAgent · DatabaseContextAgent                       │
│       │     MicrosoftListsAgent · SharePointFilesAgent                 │
│       │     DatasetSampleAgent                                         │
│       │                                                                │
│       ├── Report & visual specialists                                  │
│       │     AnalystAgent · ReportAssistantAgent                        │
│       │     PBVIZAgent · CustomVisualAgent                             │
│       │     DashboardGuidelinesRAGAgent                                │
│       │                                                                │
│       ├── MCP-backed editor                                            │
│       │     MicrosoftMCPPBIPEditorAgent                                │
│       │                                                                │
│       └── OrchestratorLearningStore · SkillLibrary                     │
│              (markdown skills, reusable lessons)                       │
│                                                                        │
│  Microsoft Agent Framework skills (src/skills/, used by agent_main.py) │
│       CompanyAssistantSkill · PowerBISkill · ProjectSkill              │
│       SharePointSkill · TeamsContextSkill                              │
└────────────────────────────────────────────────────────────────────────┘
         │                   │                      │
         ▼                                   ▼
┌────────────────────────────────────────────────────────────────────────┐
│                        SERVICE LAYER                                   │
│                                                                        │
│  ManagedProjectService    FoundryClient        PowerBIMCPService       │
│  (register, version,      (RAG agents,         (stdio JSON-RPC to      │
│   query, modify)           vector stores)       MCP server)            │
│       │                        │                      │                │
│       ├── ProjectRegistry      ├── AIProjectClient    ├── MCP exe      │
│       └── GitVersionStore      │    (agents, threads) └── cloud worker │
│            (dulwich)           └── PersistentSessions   (optional)     │
│                                                                        │
│  ReportEditorService           MicrosoftGraphClient                    │
│  (create_visual, PBIR          (Fabric workspaces,                     │
│   modern/legacy detection,      reports, semantic                      │
│   style merge)                  models; retrying                       │
│                                 Fabric getDefinition/                  │
│                                 updateDefinition with                  │
│                                 connection-reset defense)              │
│                                                                        │
│  PBIPParser · PBIPValidator · PBIPEditor (pbip_editor package)         │
└────────────────────────────────────────────────────────────────────────┘
         │                   │                      │
         ▼                   ▼                      ▼
┌────────────────────────────────────────────────────────────────────────┐
│                        EXTERNAL SERVICES                               │
│                                                                        │
│   Azure OpenAI          Azure AI Foundry        Microsoft Graph        │
│   (chat completion      (agent creation,        (SharePoint sites,     │
│    + function calling)   RAG, vector stores)     file upload/download) │
│                                                                        │
│   Azure Blob Storage    Fabric REST API         Power BI REST API      │
│   (backups, context,    (getDefinition,         (workspace listing,    │
│    teams state)          updateDefinition,       dataset tables,       │
│                          workspaces, items)      DAX queries)          │
│                                                                        │
│   Azure Container Apps (coassist-work-api in rg-coassist-prod)         │
│   Azure Container Registry (acrwzzflrodcgdko)                          │
└────────────────────────────────────────────────────────────────────────┘
```

---

## 3. Package Map

```
automatedagent/
├── config/                          # Configuration management
│   ├── settings.py                  #   Pydantic BaseSettings (all env vars)
│   ├── azure_config.py              #   Azure-specific config wrapper
│   └── pbip_config.py               #   PBIP file format constants
│
├── src/
│   ├── agent_main.py                # Microsoft Agent Framework local entrypoint
│   │
│   ├── api/                         # FastAPI REST API
│   │   ├── main.py                  #   App setup, CORS, routers, health check
│   │   ├── routes/
│   │   │   ├── pbip_routes.py               #   /api/pbip/* — parse, validate, edit PBIP
│   │   │   ├── project_routes.py            #   /api/projects/* — managed project CRUD
│   │   │   ├── ai_routes.py                 #   /api/ai/* — analyse, generate, modify
│   │   │   ├── company_assistant_routes.py  #   /api/v1/* — orchestrator requests
│   │   │   ├── teams_routes.py              #   /api/teams/foundry/messages bridge
│   │   │   ├── messages_routes.py           #   Shared message helpers
│   │   │   ├── powerbi_tool_routes.py       #   /api/tools/powerbi/* — static SP tool
│   │   │   └── system_routes.py             #   /api/system/* — status, topology
│   │   └── schemas/
│   │       ├── pbip_schemas.py      #   Pydantic models for PBIP/project APIs
│   │       └── company_assistant_schemas.py  # Pydantic models for assistant APIs
│   │
│   ├── teams/                       # Teams Foundry-bridge runtime
│   │   ├── message_router.py        #   Central message dispatcher (MessageRouter)
│   │   ├── chat_agent.py            #   Azure OpenAI LLM with function calling
│   │   ├── flow_engine.py           #   Guided workflow state machine
│   │   ├── conversation.py          #   History and preference persistence
│   │   ├── data_sources.py          #   Data source discovery (Fabric/SharePoint/PBIP)
│   │   ├── services.py              #   ServiceRunner — backend service execution
│   │   │                            #     · add_visual_to_report / _add_visual_via_fabric
│   │   │                            #     · _ensure_report_pages / _sync_pages_to_report_json
│   │   │                            #     · _collect_fabric_parts / _quality_control_visual
│   │   ├── formatters.py            #   Teams message formatting
│   │   ├── data_utils.py            #   File download, schema inference, SQL gen
│   │   ├── graph_client.py          #   MicrosoftGraphClient (Fabric + Graph REST)
│   │   ├── session_store.py         #   File-backed session + preference stores
│   │   ├── checklist.py             #   Multi-step checklist state for long tasks
│   │   └── proactive.py             #   Proactive status push messages
│   │
│   ├── company_assistant/           # AI orchestration engine
│   │   ├── service.py               #   CompanyAssistantService — main orchestrator
│   │   ├── agents.py                #   14 specialist agents (see list below)
│   │   ├── models.py                #   RunRecord, DataUploadRecord dataclasses
│   │   ├── learning.py              #   OrchestratorLearningStore (lesson persistence)
│   │   ├── skill_library.py         #   SkillLibrary (reusable markdown skills)
│   │   └── state_store.py           #   PersistentAssistantStateStore (JSON file)
│   │
│   ├── skills/                      # Microsoft Agent Framework skill adapters
│   │   ├── company_assistant_skill.py  # Wraps CompanyAssistantService as a skill
│   │   ├── powerbi_skill.py            # Fabric/Power BI tool surface
│   │   ├── project_skill.py            # Managed project operations skill
│   │   ├── sharepoint_skill.py         # SharePoint discovery skill
│   │   └── teams_context_skill.py      # Teams session context adapter
│   │
│   ├── azure_ai/                    # Azure AI Foundry integration
│   │   ├── foundry/
│   │   │   ├── foundry_client.py    #   FoundryClient — RAG, agents, vector stores
│   │   │   └── persistent_sessions.py  # Foundry agent/thread session persistence
│   │   └── clients/
│   │       └── blob_storage_client.py  # Azure Blob Storage wrapper
│   │
│   ├── project_store/               # PBIP project registry and versioning
│   │   ├── service.py               #   ManagedProjectService — register, query, modify
│   │   ├── registry.py              #   ProjectRegistry — JSON-backed project CRUD
│   │   ├── git_version_store.py     #   GitVersionStore — dulwich-based Git ops
│   │   └── models.py                #   ManagedProjectRecord, ContextAssetRecord
│   │
│   ├── pbip_editor/                 # PBIP file parsing and editing (local disk)
│   │   ├── parsers/
│   │   │   └── pbip_parser.py       #   PBIPParser — modern TMDL + legacy BIM
│   │   ├── editors/
│   │   │   └── pbip_editor.py       #   TableEditor, ReportEditor, RelationshipEditor
│   │   ├── validators/
│   │   │   └── pbip_validator.py    #   PBIPValidator — structure and quality checks
│   │   └── models/
│   │       └── pbip_models.py       #   PBIPProject, Table, Measure, Relationship, etc.
│   │
│   ├── report_editor/               # Direct PBIR visual editing (Fabric-compatible)
│   │   └── service.py               #   ReportEditorService — create_visual, style merge,
│   │                                #     modern-PBIR-aware theme handling
│   │
│   └── powerbi_mcp/                 # Power BI Modeling MCP integration
│       ├── client.py                #   PowerBIMCPClient — stdio JSON-RPC subprocess
│       └── service.py               #   PowerBIMCPService — agentic edit loop
│
├── data/                            # Runtime data (persisted state)
│   ├── project-registry.json        #   Project metadata registry
│   ├── pbip-repository/             #   Git-managed PBIP project files
│   ├── context-cache/               #   Cached RAG context files
│   ├── foundry-state/               #   Foundry agent/thread sessions
│   ├── orchestrator-state/          #   Run/upload state
│   ├── orchestrator-skills/         #   Learning notes per project (markdown)
│   └── fabric-snapshots/            #   Cached Fabric report pulls (QC / cache TTL)
│
├── docs/                            # Documentation (this file is docs/ARCHITECTURE.md)
├── scripts/                         # DevOps and automation scripts
├── tests/                           # Unit and integration tests
├── infra/                           # Bicep infrastructure templates
├── Dockerfile                       # Container image build (Python 3.11-slim)
├── docker-compose.yml               # Local development
├── azure.yaml                       # Azure Developer CLI (azd) manifest
├── .github/workflows/ci.yml         # GitHub Actions CI
├── startup.py                       # Uvicorn launcher (used by Container Apps)
├── requirements.txt                 # Python dependencies
│
├── tools/                           # One-off ops scripts (not part of the runtime)
│   ├── dev-tests/                   #   Fabric end-to-end test scripts
│   │   ├── verify-xzy.py            #     inspect the xzy test report
│   │   ├── reset-xzy.py             #     reset the bar chart on xzy
│   │   ├── test-xzy-flow.py         #     full pull → edit → push pipeline
│   │   ├── inspect-fabric-report.py
│   │   └── inspect-xzy*.ps1
│   ├── teams-app/                   #   Teams package upload helpers + zip
│   └── fabric-ops/                  #   Service principal + workspace admin
└── tools/README.md                  # What's in each subfolder
```

**Current specialist agents** (`src/company_assistant/agents.py`):

| Role | Class | Purpose |
|---|---|---|
| **Planning & governance** | `PlannerAgent` | Decides which specialists to run and in what order |
| | `GovernanceAgent` | Approval gate before execution |
| | `ExecutionAgent` | Executes approved plan steps |
| **Data & source** | `DatabaseAgent` | Direct database operations |
| | `DatabaseContextAgent` | Lightweight DB context (no writes) |
| | `MicrosoftListsAgent` | SharePoint / Lists integration |
| | `SharePointFilesAgent` | SharePoint file discovery |
| | `DatasetSampleAgent` | Fabric dataset sample fetch for enriched prompts |
| **Report & visual** | `AnalystAgent` | Multi-step analyst workflow (trend, comparison) |
| | `ReportAssistantAgent` | Report-level question answering |
| | `PBVIZAgent` | Visual-level suggestions and edits |
| | `CustomVisualAgent` | Custom-visual generation / attachment |
| | `DashboardGuidelinesRAGAgent` | Brand guidelines retrieval via RAG |
| **MCP editor** | `MicrosoftMCPPBIPEditorAgent` | Power BI Modeling MCP-backed model edits |

---

## 4. Configuration

### 4.1 `config/settings.py` — Central Settings

All settings are loaded from environment variables via Pydantic `BaseSettings` with `.env` file support.

| Group | Settings | Defaults |
|-------|----------|----------|
| **App metadata** | `app_name`, `app_version`, `debug` | `"Azure AI Foundry PBIP Editor"`, `"0.1.0"`, `False` |
| **API server** | `api_host`, `api_port`, `api_reload` | `0.0.0.0`, `8000`, `True` |
| **File paths** | `excel_path`, `pbip_path`, `app_data_path` | `./excel`, `./powerbi`, `./data` |
| **App data** | `pbip_repository_path`, `project_registry_path`, `context_cache_path` | Derived from `app_data_path` |
| **Company assistant** | `company_assistant_skill_dir`, `_state_store_path`, `_skill_context_items`, `_learning_max_lessons`, `_guidelines_dir`, `_custom_visual_output_dir` | Various defaults |
| **Azure AI** | `azure_ai_project_name`, `_endpoint`, `_model_deployment` | From env |
| **Azure OpenAI** | `azure_openai_endpoint`, `_key`, `_deployment` | `gpt-4o-mini` |
| **Foundry sessions** | `foundry_persistent_sessions_enabled`, `_session_store_path` | `True` |
| **Azure Storage** | `azure_storage_account`, `_key`, `_context_container`, `_backup_container` | `project-context`, `pbip-backups` |
| **Power BI MCP** | `powerbi_mcp_transport`, `_execution_target`, `_modeling_mcp_command`, `_server_url`, `_worker_base_url`, `_worker_timeout_seconds`, `_worker_api_key` | `stdio`, `local`, `180s` |
| **Teams** | `teams_bridge_enabled`, `_shared_secret`, `_default_project_id`, `_default_mode`, `_default_target_environment`, `_default_require_approval`, `teams_channel_mode`, `teams_app_client_id`, `teams_app_client_secret`, `teams_app_tenant_id`, `_state_path` | Foundry-first defaults |
| **Git** | `git_user_name`, `git_user_email`, `ai_cleanup_temp_agents` | `AutomatedAgent`, `noreply@...`, `True` |
| **Logging** | `log_level` | `INFO` |

### 4.2 `config/azure_config.py`

Wraps `settings` with convenience properties:

- `is_foundry_configured` — True if endpoint + deployment are set
- `is_storage_configured` — True if storage account is set
- `blob_connection_string` — Constructed from account + key
- `storage_account_url` — HTTPS blob endpoint

Singleton instance: `azure_config = AzureConfig()`

### 4.3 `config/pbip_config.py`

PBIP file format constants:

- File extensions: `.pbip`, `.pbix`
- Folder structure: `Model/`, `Report/`
- BIM file: `definition.bim`
- Supported DAX functions list

Singleton instance: `pbip_config = PBIPConfig()`

---

## 5. API Layer

### 5.1 `src/api/main.py` — FastAPI Application

```python
app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description='REST API for Azure AI Foundry PBIP Editor',
)
```

- **CORS:** All origins, all methods, all headers
- **Exception handler:** Catches unhandled exceptions → `500` with logged traceback
- **Entrypoint:** `uvicorn src.api.main:app`

### 5.2 Routes Overview

| Router | Prefix | Tag | Purpose |
|--------|--------|-----|---------|
| `pbip_routes` | `/api/pbip` | PBIP Operations | Parse, validate, edit raw PBIP files |
| `project_routes` | `/api/projects` | Managed Projects | Register, query, modify, download projects |
| `ai_routes` | `/api/ai` | AI Operations | Foundry-powered analysis, measure generation |
| `company_assistant_routes` | `/api/v1` | Company Assistant | Orchestrated requests with approval workflow |
| `teams_routes` | `/api/teams` | Teams Bridge | Teams bot message handling |
| `system_routes` | `/api/system` | System | Health, status, topology |

### 5.3 PBIP Routes (`/api/pbip`)

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/projects` | List PBIP project paths |
| GET | `/projects/{path}` | Parse and return project structure |
| POST | `/projects/{path}/validate` | Run validation rules |
| POST | `/projects/{path}/measures` | Add a DAX measure |
| POST | `/projects/{path}/tables` | Add a table |
| POST | `/projects/{path}/relationships` | Add a relationship |

**Flow:** Routes → `PBIPParser.parse()` → `PBIPValidator` / `TableEditor` / `ReportEditor` / `RelationshipEditor`

### 5.4 Project Routes (`/api/projects`)

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/` | List all managed projects |
| POST | `/register` | Register from local path |
| POST | `/register-upload` | Register from ZIP upload |
| GET | `/{id}` | Get project details |
| POST | `/{id}/context` | Attach context file by path |
| POST | `/{id}/context-upload` | Upload context file |
| GET | `/{id}/versions` | Git version history |
| GET | `/{id}/download` | Download as ZIP |
| POST | `/{id}/query` | Ask question (Foundry RAG) |
| POST | `/{id}/analyze` | Analyse project |
| GET | `/{id}/mcp/capabilities` | List MCP tools and prompts |
| POST | `/{id}/modify` | Modify via MCP or ReportEditor |

**Flow:** Routes → `ManagedProjectService` → `GitVersionStore` + `FoundryClient` + `PowerBIMCPService` + `ReportEditorService`

### 5.5 AI Routes (`/api/ai`)

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/analyze` | Analyse PBIP architecture |
| POST | `/generate-measure` | Generate DAX from natural language |
| POST | `/projects/{id}/query` | Foundry RAG query |
| POST | `/projects/{id}/modify` | MCP modification (API-key-gated) |
| POST | `/projects/{id}/evaluate-quality` | Quality scoring |
| POST | `/projects/{id}/optimize` | Optimization suggestions |

**Auth:** `/projects/{id}/modify` requires `x-coassist-worker-key` header matching `settings.powerbi_mcp_worker_api_key`.

**Flow:** Routes → `FoundryClient` (direct) or `ManagedProjectService` (via project_id)

### 5.6 Company Assistant Routes (`/api/v1`)

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/requests` | Submit orchestration request |
| GET | `/runs/{id}` | Check run status |
| POST | `/runs/{id}/approve` | Approve gated run |
| POST | `/runs/{id}/execute` | Execute approved run |
| POST | `/projects/{id}/data-uploads` | Upload Excel for ingestion |
| GET | `/projects/{id}/skills` | List learned skills |
| POST | `/projects/{id}/guidelines/query` | Query guideline corpus |

**Run state machine:**
```
accepted → in_progress → completed
    ↓                        ↑
blocked_for_approval → approved → in_progress → completed/failed
```

### 5.7 Teams Routes (`/api/teams`)

| Method | Path | Auth | Purpose |
|--------|------|------|---------|
| POST | `/messages` | `x-teams-bridge-secret` header | Simple bridge (request/response) |
| POST | `/foundry/messages` | `x-teams-bridge-secret` header | Foundry bridge alias endpoint |

**Singleton initialization:** `@lru_cache(maxsize=1)` factories for `SessionStore`, `UserPreferenceStore`, `MicrosoftGraphClient`, and `MessageRouter`.

### 5.8 System Routes (`/api/system`)

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/status` | Full system status (app, Foundry, storage, MCP) |
| GET | `/foundry/sessions` | List persistent Foundry agent/thread sessions |
| DELETE | `/foundry/sessions/{id}` | Clear session (optionally delete remote) |
| GET | `/topology` | System architecture graph (nodes + edges JSON) |
| GET | `/topology/ui` | Interactive HTML/SVG topology visualisation |

---

## 6. Teams Bot

The Teams bot is the primary conversational interface. It handles messages from Microsoft Teams through two entry points:

1. **Simple bridge** (`POST /api/teams/messages`) — stateless HTTP bridge using a shared secret
2. **Foundry bridge alias** (`POST /api/teams/foundry/messages`) — request/response alias for Teams Foundry traffic

### 6.1 `message_router.py` — Central Dispatcher

`MessageRouter` is the brain of the bot. Every incoming message flows through `process()`:

```
process(text, session_key, user_id, attachments)
│
├─ Empty text + attachments → _handle_attachments_only()
│   ├─ Excel/CSV → FlowEngine.start_proactive_attachment()
│   ├─ Images → ServiceRunner.run_visual_analysis()
│   └─ Other → help text
│
├─ Flow recovery (bare "1", "2" or Excel URL without active session)
│   └─ FlowEngine.recover_flow()
│
├─ Direct commands
│   ├─ "help" / "menu" → formatters.help_text() / prompt_menu()
│   ├─ "show ids" / "hide ids" → ConversationManager.set_show_ids()
│   ├─ "approve <id>" → ServiceRunner.approve_run()
│   ├─ "execute <id>" → ServiceRunner.execute_run()
│   └─ "status <id>" → ServiceRunner.get_run_status()
│
├─ File attachments (Excel → guided flow, images → visual analysis)
│
├─ Active guided flow → FlowEngine.handle_step()
│
└─ LLM routing → _chat_respond()
    ├─ ChatAgent.respond() → may return tool call
    ├─ _execute_action() → dispatch to handler
    └─ ConversationManager.save_turn()
```

**Sub-components** (composition pattern):
- `self.conversation` → `ConversationManager`
- `self.data_sources` → `DataSourceManager`
- `self.services` → `ServiceRunner`
- `self.flow` → `FlowEngine`
- `self.chat_agent` → `ChatAgent` (or `None` if OpenAI unavailable)

### 6.2 `chat_agent.py` — LLM with Function Calling

Uses **Azure OpenAI** (`gpt-4o-mini`, API version `2024-10-21`) with 7 function-calling tools:

| Tool | Purpose | Dispatched to |
|------|---------|---------------|
| `start_create_power_bi` | Start guided report creation wizard | `FlowEngine.start_create_power_bi()` |
| `run_analysis` | Analyse data / answer questions | `ServiceRunner.run_analyst()` |
| `change_report` | Modify existing report | `ServiceRunner.run_change_request()` |
| `check_progress` | Check active task status | `ServiceRunner.describe_progress()` |
| `show_data_sources` | List available data sources | `DataSourceManager.scan()` |
| `get_project_details` | Look up project metadata | `DataSourceManager.get_project_details()` |
| `create_dashboard_from_project` | Create dashboard from managed project | `DataSourceManager.create_dashboard()` |

**Progressive context loading:** Starts with 30 messages of history, expands to 60 then 100 if the LLM response looks uncertain (contains phrases from `_UNCERTAINTY_SIGNALS`).

**System prompt** includes:
- Active flow state, last report, last project, dataset columns, run ID
- Action summaries from `ConversationManager` for long-term recall
- Strict rules against canned/predefined text

**Analysis synthesis:** `synthesize_analysis()` takes gathered context (dataset samples, guidelines, project info) and composes a natural-language analysis using a dedicated `SYNTHESIS_SYSTEM_PROMPT`.

### 6.3 `flow_engine.py` — Guided Workflow State Machine

Manages the **"Create Power BI"** multi-step flow stored in the session store:

```
Step 0: choose_data_source     → Pick data source type (1-based menu)
Step 1: upload_excel            → Upload file or paste URL
Step 2: cloud_ingestion         → Choose: Azure Blob / SharePoint / Fabric
Step 3: report_name             → Name the report, scan destinations
Step 4: publish_target_type     → Pick: SharePoint / Fabric / Both
Step 5: select_*                → Pick workspace, site, library (auto-select if only 1)
Step 6: _submit_build           → Submit to CompanyAssistantService
```

**Key features:**
- **Auto-selection:** When only one Fabric workspace or SharePoint site exists, it is auto-selected
- **Destination discovery:** Uses `MicrosoftGraphClient.scan_publish_destinations()` at step 3
- **Schema inference:** Downloads Excel, infers columns and generates `CREATE TABLE` SQL
- **Flow recovery:** If the container recycles mid-conversation, bare numeric input ("1", "2") or Excel URLs trigger rehydration
- **Proactive attachment:** Detects Excel uploads before the user explicitly starts a flow

### 6.4 `conversation.py` — History & Preferences

`ConversationManager` wraps `SessionStore` and `UserPreferenceStore`:

| Method | Purpose |
|--------|---------|
| `get_history(session_key)` | Last 100 conversation turns |
| `save_turn(session_key, user_text, assistant_text)` | Persist a turn |
| `save_action_summary(session_key, action, detail)` | Compact recall — injected into system prompt (max 30) |
| `get_show_ids(session_key, user_id)` | Whether to show internal IDs in responses |
| `set_show_ids(session_key, user_id, enabled)` | Toggle ID visibility |

### 6.5 `data_sources.py` — Discovery

`DataSourceManager` discovers all data sources the user can access:

| Method | Purpose |
|--------|---------|
| `scan()` | Queries Graph API for Fabric workspaces + SharePoint sites, loads managed PBIP projects |
| `get_project_details(session_key, project_name)` | Fuzzy-match project by name, return tables/columns/measures |
| `create_dashboard(session_key, project_name, report_name)` | Start guided flow pre-populated with project data |

### 6.6 `services.py` — Backend Execution

`ServiceRunner` maps LLM tool calls to `CompanyAssistantService`:

| Method | Purpose |
|--------|---------|
| `run_analyst(session_key, question, conversation_manager)` | Submit analysis → synthesise via LLM |
| `run_change_request(session_key, request_text, conversation_manager)` | Submit modification request |
| `run_visual_analysis(session_key, image_ref, attachments)` | Analyse Power BI screenshot |
| `get_run_status(run_id)` | Check background task status |
| `approve_run(text)` | Parse "approve `<id>` [reason]" and approve |
| `execute_run(text)` | Parse "execute `<id>`" and execute |
| `create_table_from_last(session_key)` | Generate SQL from last upload |
| `describe_progress(session_key)` | Describe active flow step or last task |

**Helper functions:**
- `extract_run_context(run)` — pulls dataset samples, guidelines, project info from run artifacts
- `build_reference_links(artifacts)` — generates Markdown links for Fabric/SharePoint/report

### 6.7 `graph_client.py` — Microsoft Graph

`MicrosoftGraphClient` provides thread-safe access to Microsoft APIs:

| Method | API | Purpose |
|--------|-----|---------|
| `list_fabric_workspaces()` | Power BI REST `/v1.0/myorg/groups` | List Fabric workspaces |
| `list_sharepoint_sites()` | Graph `/sites?search=*` | List SharePoint sites |
| `list_sharepoint_libraries(site_id)` | Graph `/sites/{id}/drives` | List document libraries |
| `upload_file_to_sharepoint(...)` | Graph `/sites/{id}/drives/{id}/root:/{path}` | Upload file |
| `download_file_from_sharepoint(...)` | Graph `/sites/{id}/drives/{id}/root:/{path}` | Download file |
| `scan_publish_destinations()` | Combined | Scan all Fabric + SharePoint targets |
| `export_report_page(workspace_id, report_id)` | Power BI `/ExportTo` | Export report page as PNG |

**Token management:** OAuth2 client-credentials flow with thread-safe caching and 60-second expiry buffer.

### 6.8 Bot Framework Removal (Foundry-only Runtime)

`src/teams/bot_client.py` and `/api/teams/bot/messages` were removed.
Current Teams integration is Foundry bridge only:
- `POST /api/teams/messages`
- `POST /api/teams/foundry/messages`

### 6.9 `session_store.py` — Persistence

**`SessionStore`** — File-backed JSON with thread safety:
- 7-day TTL with automatic pruning
- Atomic writes (temp file → rename)
- Methods: `get()`, `set()`, `update()`, `pop()`, `setdefault()`

**`UserPreferenceStore`** — Per-user named preferences:
- Methods: `get(user_id, name)`, `set(user_id, name, value)`, `get_all(user_id)`
- Same atomic persistence as `SessionStore`

### 6.10 `data_utils.py` — File Utilities

| Function | Purpose |
|----------|---------|
| `extract_attachments(attachments, allowed_ext)` | Filter Teams attachments by extension |
| `download_excel_to_temp(url, name, bot_token)` | Download file to temp directory |
| `infer_schema_and_staging_sql(file_path)` | Detect columns → generate `CREATE TABLE` SQL |
| `looks_like_excel_url(text)` | Check if text is a URL ending in .xlsx/.xls/.csv |

### 6.11 `formatters.py` — Message Formatting

| Function | Purpose |
|----------|---------|
| `help_text()` | Available commands list |
| `prompt_menu()` | Numbered action menu |
| `small_talk_response()` | Greeting with suggestions |
| `out_of_scope_response()` | "Outside Power BI domain" message |
| `format_run_status(run)` | Compact status display |
| `format_run_result(run)` | Full result with artifacts, references, guidelines |
| `format_data_source_scan(scan, managed_projects)` | Format Fabric/SharePoint/project scan |
| `flow_progress(step_index)` | Progress bar for guided flow (6 steps) |
| `format_name_with_optional_id(name, id, show_ids)` | Conditionally show technical IDs |

---

## 7. Company Assistant Orchestrator

The Company Assistant is the AI orchestration engine that coordinates specialist agents to process user requests.

### 7.1 `service.py` — CompanyAssistantService

The main orchestrator. Every request follows this pipeline:

```
submit_request(project_id, mode, request_text, require_approval, target_environment)
│
├─ 1. Load learned lessons ← OrchestratorLearningStore.load_recent_lessons()
├─ 2. Plan request         ← PlannerAgent.plan()
├─ 3. Enrich context       ← DatabaseContextAgent.enrich()
├─ 4. Fetch dataset sample ← DatasetSampleAgent.fetch_sample()    (if planner requests)
├─ 5. Query guidelines     ← GuidelinesRAGAgent.query()           (if planner requests)
├─ 6. Generate proposal    ← ReportAssistantAgent.propose()
├─ 7. Evaluate governance  ← GovernanceAgent.evaluate()
├─ 8. Create RunRecord     → PersistentAssistantStateStore.save_run()
└─ 9. Save learning        → OrchestratorLearningStore.save_run_learning()
```

**Modes:** `analyze` | `propose` | `execute`

**Additional operations:**
- `approve_run(run_id, approved_by, reason)` — gate approval
- `execute_run(run_id)` — execute approved run via `ExecutionAgent`
- `queue_data_upload(...)` — queue Excel ingestion with SHA256 hash
- `list_project_skills(project_id)` — list skill files + recent lessons
- `query_guidelines(query_text, corpus_path)` — RAG over guideline docs

### 7.2 `agents.py` — Specialist Agents

All agents are `@dataclass` classes with focused responsibilities:

| Agent | Method | Responsibility |
|-------|--------|---------------|
| **PlannerAgent** | `plan()` | Select workflow, assess risk, request specialists |
| **DatabaseContextAgent** | `enrich()` | Pull project metadata (tables, measures, relationships) |
| **ReportAssistantAgent** | `propose()` | Generate proposal from gathered context |
| **GovernanceAgent** | `evaluate()` | Decide if approval is needed (risk × mode) |
| **ExecutionAgent** | `execute()` | Stage PBIP mutation for pipeline |
| **DatasetSampleAgent** | `fetch_sample()` | Read CSV rows from dataset file |
| **DashboardGuidelinesRAGAgent** | `query()` | Local RAG over `.md`/`.txt` guideline corpus |
| **CustomVisualAgent** | `create_and_attach()` | Generate custom visual JSON scaffold |

**Risk assessment** (PlannerAgent):
- **High:** Keywords `delete`, `drop`, `overwrite`, `replace model`, `publish to prod`
- **Medium:** Mode is `propose` or `execute`
- **Low:** Everything else

**Guidelines RAG** (DashboardGuidelinesRAGAgent):
- Tokenises query and corpus chunks
- Scores by token overlap
- Returns top-k matches with 700-char excerpts

### 7.3 `models.py` — Data Models

**`RunRecord`:**
```
run_id, request_id, project_id, mode, request_text, target_environment,
status, risk_level, requires_approval, selected_workflow, summary,
artifacts (list of typed dicts), created_at_utc, approved_by, approval_reason
```

**`DataUploadRecord`:**
```
upload_id, ingestion_batch_id, project_id, source_file_name, source_file_hash (SHA256),
replace_strategy, dataset_key, status, uploaded_at_utc
```

### 7.4 `learning.py` — OrchestratorLearningStore

Persists reusable lessons as markdown files per project:

```
data/orchestrator-skills/{project_id}/{timestamp}-{run_id}.md
```

Each file contains:
- Outcome summary
- Reusable lessons (bullet points)
- Agent reports (all artifacts serialised)

**Learning loop:**
```
Run completes → Extract lessons from artifacts → Save as markdown
     ↓
Next run → load_recent_lessons(project_id) → Append to Foundry prompts
     ↓
Agent uses lessons as soft context (doesn't override data source-of-truth)
```

### 7.5 `state_store.py` — PersistentAssistantStateStore

Thread-safe JSON file storage at `data/orchestrator-state/assistant-state.json`.

Methods: `save_run(run)`, `get_run(run_id)`, `save_upload(upload)`

---

## 8. Azure AI Integration

### 8.1 `foundry_client.py` — FoundryClient

The bridge to **Azure AI Foundry**. Uses the `azure-ai-projects` SDK to create agents, manage threads, and execute RAG queries.

**Initialisation:**
```python
self.project_client = AIProjectClient(
    endpoint=azure_config.ai_project_endpoint,
    credential=DefaultAzureCredential(),
)
self.model_deployment = azure_config.ai_model_deployment  # e.g. "gpt-4o"
```

**Core method: `_run_agent_prompt()`**

Every Foundry interaction goes through this method:

```
_run_agent_prompt(instructions, prompt, vector_store_id?, project_id?, ...)
│
├─ Session lookup (if persistent sessions enabled + project_id)
│   ├─ Reuse existing agent/thread if instructions unchanged
│   └─ Create new agent if instructions hash changed
│
├─ Agent creation (if needed)
│   ├─ model = self.model_deployment
│   ├─ name = "pbip-rag-{project_id}-{uuid}"
│   ├─ tools = [FileSearchTool(vector_store_ids=[...])] if vector_store
│   └─ project_client.agents.create_agent(**kwargs)
│
├─ Send prompt
│   ├─ project_client.agents.messages.create(thread_id, role='user', content=prompt)
│   └─ project_client.agents.runs.create_and_process(thread_id, agent_id)
│
├─ Extract response
│   ├─ Parse assistant messages from thread
│   └─ Extract citations (file_citation, url_citation)
│
└─ Return {'answer': str, 'citations': list[dict]}
```

**Public methods:**

| Method | Purpose |
|--------|---------|
| `index_context_file(project_id, file_path)` | Upload file to Foundry, create vector store |
| `answer_project_question(summary, question, ...)` | RAG Q&A over project |
| `analyze_project_summary(summary, focus, ...)` | Architecture analysis |
| `generate_measure(summary, table_name, requirement, ...)` | DAX measure generation |
| `evaluate_project_quality(summary, ...)` | Quality scoring |
| `optimize_project(summary, ...)` | Optimisation suggestions |
| `plan_powerbi_mcp_step(project_id, instruction, tools, transcript, ...)` | Plan next MCP tool call |
| `run_json_task(instructions, prompt, ...)` | Generic JSON-output task |
| `list_persistent_sessions()` | List all active Foundry sessions |
| `clear_persistent_session(project_id, delete_remote?)` | Clear local/remote session |

### 8.2 `persistent_sessions.py` — FoundryPersistentSessionStore

Thread-safe JSON storage for Foundry agent/thread IDs:

```json
{
  "project_id": "1",
  "agent_id": "asst_abc123",
  "thread_id": "thread_xyz",
  "vector_store_id": "vs_456",
  "instructions_hash": "uuid5-hash",
  "run_count": 5,
  "created_utc": "2026-03-28T...",
  "last_used_utc": "2026-03-28T...",
  "persistent": true
}
```

Enables **session reuse** — if the same project sends a new query, the existing agent and thread are reused (avoiding the overhead of creating new Foundry resources).

### 8.3 `blob_storage_client.py` — AzureBlobStorageClient

| Method | Purpose |
|--------|---------|
| `upload_file(local_path, blob_name)` | Upload file, return URL |
| `download_backup(blob_name, local_path)` | Download blob |
| `list_backups(prefix)` | List blobs with metadata |
| `delete_backup(blob_name)` | Delete blob |
| `create_timestamped_backup(local_path, prefix)` | Backup with timestamp |

---

## 9. Project Store

### 9.1 `service.py` — ManagedProjectService

The central service for managed PBIP project lifecycle:

**Registration:**
```
register_project(project_id, source_path, ...)
├─ Copy project to Git version store
├─ Detach local file bindings (replace File.Contents() with placeholders)
├─ Parse with PBIPParser → extract metadata
├─ Build summary (tables, measures, relationships, reports)
├─ Optionally attach context file
└─ Return ManagedProjectRecord
```

**Context indexing:**
```
attach_context_file(project_id, file_path)
├─ Cache to data/context-cache/{project_id}/{timestamp}_{filename}
├─ Convert Excel to RAG markdown (via pandas)
├─ Upload to Azure Blob Storage
├─ Index with Foundry (create vector store)
├─ Clean up old context if ai_cleanup_temp_agents=true
└─ Return updated record with foundry IDs
```

**MCP modification:**
```
modify_project_with_mcp(project_id, instruction, ...)
├─ Detect: report instruction → delegate to ReportEditorService
├─ Detect: model instruction → delegate to PowerBIMCPService
├─ Or: dispatch to cloud worker (if execution_target=cloud_worker)
├─ Commit changes
└─ Return {status, summary, tool_trace, remaining_risks}
```

**AI queries:**
- `query_project(project_id, question)` → Foundry RAG answer with citations
- `analyze_project(project_id, focus)` → Architecture analysis
- `generate_measure(project_id, table_name, requirement)` → DAX generation
- `evaluate_project_quality(project_id)` → Quality report
- `optimize_project(project_id)` → Optimisation suggestions

### 9.2 `registry.py` — ProjectRegistry

JSON-backed CRUD for project metadata. Single file at `settings.project_registry_path`.

Methods: `list_projects()`, `get_project(id)`, `upsert_project(id, payload)`, `delete_project(id)`

### 9.3 `git_version_store.py` — GitVersionStore

Git-backed version control using **dulwich** (pure Python Git):

```
data/pbip-repository/
├── .git/                    ← dulwich-managed
└── projects/
    ├── 1/                   ← project files (full PBIP structure)
    ├── 2/
    └── ...
```

Methods: `store_project()`, `commit_project()`, `head_commit()`, `list_versions(project_id, limit=20)`

### 9.4 `models.py` — Data Models

**`ManagedProjectRecord`:**
```
project_id, display_name, source_path, managed_path,
pbip_manifest_path, latest_commit, created_at, updated_at,
summary (dict), context (ContextAssetRecord | None), metadata (dict)
```

**`ContextAssetRecord`:**
```
original_filename, local_cache_path,
blob_name, blob_url (Azure Blob),
foundry_file_id, vector_store_id (Foundry),
uploaded_at, metadata
```

---

## 10. PBIP Editor

### 10.1 `pbip_parser.py` — PBIPParser

Parses both **modern (TMDL)** and **legacy (BIM)** PBIP formats:

**Modern TMDL format:**
- Reads `.pbip` manifest → resolves artifacts
- Parses `tables/*.tmdl` files for columns, measures, M expressions
- Parses `relationships.tmdl` for relationship definitions
- Extracts external bindings (File.Contents, Web.Contents, Sql.Database) via regex

**Legacy BIM format:**
- Parses `Model/definition.bim` JSON for model structure
- Parses `Report/definition.json` for report visuals and pages

**Output:** `PBIPProject` object with tables, measures, relationships, data sources, reports.

### 10.2 `pbip_editor.py` — Editors

| Editor | Methods |
|--------|---------|
| `ReportEditor` | `add_measure()`, `remove_measure()`, `update_measure()` |
| `TableEditor` | `add_table()`, `remove_table()`, `add_column()` |
| `RelationshipEditor` | `add_relationship()`, `remove_relationship()` |
| `DataSourceEditor` | `add_data_source()`, `remove_data_source()`, `update_connection_string()` |

All extend `BaseEditor` which stores the project and updates `modified_date`.

### 10.3 `pbip_validator.py` — PBIPValidator

Validates PBIP structure:
- **Tables:** Names, sources, columns exist
- **Relationships:** Referenced tables/columns exist, valid cardinality
- **Measures:** Names, expressions exist, balanced parentheses/quotes
- **Data sources:** Names and types assigned

Returns: `{"is_valid": bool, "error_count": int, "warning_count": int, "errors": [...], "warnings": [...]}`

### 10.4 `pbip_models.py` — Data Models

`PBIPProject`, `Table`, `Measure`, `Relationship`, `DataSource`, `Report` — all `@dataclass` with typed fields.

---

## 11. Report Editor

### `service.py` — ReportEditorService

Directly edits **PBIR report visuals** (JSON-based report definition files) for supported chart types:

**Supported chart types:** pie, bar, column, line, area, waterfall, ribbon

**Main flow:**
```
apply_instruction(project_root, instruction)
├─ Parse instruction (detect chart type changes, axis bindings, page targets)
├─ Resolve report root (find .Report/definition/ folder)
├─ Collect existing visuals from report pages
├─ Select target visuals (by type, name, or page)
├─ Apply change (clone, remap query state, update bindings)
└─ Write modified visual JSON back to disk
```

**Key capabilities:**
- Convert chart types (e.g., bar → pie)
- Modify axis bindings (category, value, legend)
- Create new visuals from templates
- Fuzzy column resolution against semantic model
- Validate field role transitions

### Chart pipeline code map (from Teams message to Fabric visual)

When a user says *"add a bar chart to the xzy report"* in Teams, the request takes this exact path. Every row below points at a real function you can open in an editor.

| # | Step | File | Line | Function |
|---|------|------|------|----------|
| 1 | HTTP entry point | `src/api/routes/teams_routes.py` | 311 | `handle_foundry_channel_message` |
| 2 | Intent detection | `src/teams/message_router.py` | 237 | `MessageRouter._try_direct_visual_action` |
| 3 | Local vs cloud dispatch | `src/teams/services.py` | 921 | `ServiceRunner.add_visual_to_report` |
| 4 | Cloud fabric flow | `src/teams/services.py` | 974 | `ServiceRunner._add_visual_via_fabric` |
| 5 | Report cache lookup | `src/teams/services.py` | 143 | `_get_cached_report` |
| 6 | Fabric pull | `src/teams/graph_client.py` | 637 | `pull_fabric_item_definition` |
| 7 | Async poll helper | `src/teams/graph_client.py` | ~804 | `_poll_fabric_operation` |
| 8 | Ensure editable layout | `src/teams/services.py` | 1936 | `_ensure_report_pages` |
| 9 | Summarize existing visuals | `src/teams/services.py` | 1727 | `_summarise_existing_visuals` |
| 10 | Build the new visual | `src/report_editor/service.py` | 1096 | `ReportEditorService.create_visual` |
| 11 | Theme handling (modern PBIR no-op) | `src/report_editor/service.py` | 1346 | `ReportEditorService.write_report_theme` |
| 12 | Sync pages back (modern PBIR no-op) | `src/teams/services.py` | 2216 | `_sync_pages_to_report_json` |
| 13 | Collect parts for push | `src/teams/services.py` | 2321 | `_collect_fabric_parts` |
| 14 | Fabric push | `src/teams/graph_client.py` | 684 | `push_fabric_item_definition` |
| 15 | Async write poll | `src/teams/graph_client.py` | ~727 | `_poll_fabric_write_operation` |
| 16 | Quality control verification | `src/teams/services.py` | 1816 | `_quality_control_visual` |
| 17 | Cache invalidation on write | `src/teams/services.py` | 179 | `_invalidate_report_cache` |

**Hardening notes worth knowing:**

- **Connection reset defense** (steps 6, 7, 14, 15): all Fabric HTTP calls use a fresh `requests.Session()` per call with a `Connection: close` header, plus 4-attempt retry with exponential backoff for transient `ConnectionError` / `ChunkedEncodingError` / `Timeout` / 5xx. This is necessary because Fabric's frontend closes keep-alive sockets after long-running operations, and reusing them guarantees a `ConnectionResetError(104)`.
- **Modern PBIR detection** (steps 11, 12): modern PBIR (schema 3.2.0) stores each visual as its own `definition/pages/{pid}/visuals/{vid}/visual.json` file and does not use a top-level `sections` array. The legacy sync and theme paths early-return when they detect the absence of `sections`, preventing the destructive "delete pages, write legacy sections" bug we had pre-v11.
- **2-second grace delay** (step 16): QC sleeps 2 seconds between the push polling reaching `succeeded` and the verification re-pull, giving Fabric's backend time to commit the write.

For the full walkthrough in prose, including the shape of a modern PBIR `visual.json` file and the `query.queryState` projection structure, read [docs/guides/chart_creation.md](guides/chart_creation.md).

---

## 12. Power BI MCP

### 12.1 `client.py` — PowerBIMCPClient

Async stdio-based JSON-RPC client that launches the **Power BI Modeling MCP** server as a subprocess:

```python
async with PowerBIMCPClient() as client:
    tools = await client.list_tools()
    result = await client.call_tool("connection_operations", {"action": "connect", ...})
```

- **Transport:** stdin/stdout JSON-RPC 2.0
- **Protocol:** Request-response with correlation IDs, plus server→client notifications
- **Timeout:** 60 seconds per request
- **Cleanup:** Graceful termination (5s timeout then kill)

### 12.2 `service.py` — PowerBIMCPService

High-level orchestration of MCP-driven semantic model edits:

```
modify_project(project_id, project_root, instruction, max_steps)
│
├─ Validate instruction (not report-related)
├─ Resolve semantic model path (*.SemanticModel/definition)
│
├─ Spawn MCP client
│   ├─ List tools and prompts
│   ├─ Load "ConnectToPBIP" prompt
│   └─ Connect to semantic model
│
├─ Agentic loop (up to max_steps)
│   ├─ Foundry.plan_powerbi_mcp_step()
│   │   → Returns {status: "call_tool"|"completed"|"error", tool_name, arguments}
│   ├─ If "call_tool": Execute tool via MCP client
│   ├─ If "completed": Break loop
│   └─ Append to transcript
│
├─ Export updated model to TMDL folder
└─ Return {status, summary, tool_trace, remaining_risks}
```

**The Foundry ↔ MCP interaction** is the core AI-driven editing loop:
1. **Foundry plans** the next step (which MCP tool to call, with what arguments)
2. **MCP executes** the tool (add measure, modify column, etc.)
3. **Result is fed back** to Foundry for the next planning step
4. Loop continues until Foundry says "completed" or max steps reached

---

## 13. Infrastructure & Deployment

### 13.1 Dockerfile

```dockerfile
FROM python:3.11-slim
WORKDIR /app
# Install gcc, git
# Copy requirements.txt → pip install
# Copy application code
# Create /app/logs, /app/temp
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
  CMD curl -f http://localhost:8000/health || exit 1
CMD ["uvicorn", "src.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

### 13.2 docker-compose.yml

- **Service:** `api` (builds from Dockerfile)
- **Port:** 8000:8000
- **Volumes:** `./powerbi`, `./excel`, `./logs`
- **Environment:** Azure credentials from host
- **Restart:** unless-stopped

### 13.3 deploy.bicep (Azure IaC)

Creates:
- **Storage Account** (Standard_LRS, StorageV2, hot tier, TLS 1.2)
- **Blob Container** (`pbip-backups`, private)
- **App Service Plan** (Linux, configurable SKU: F1–P1V2)
- **Web App** (System Managed Identity, HTTPS-only, Python 3.11 or Docker)

### 13.4 deploy.ps1

PowerShell deployment script:
1. Validate Azure CLI installation and login
2. Create resource group
3. Deploy Bicep template
4. Deploy application code via `az webapp up`

### 13.5 quickstart.ps1

Interactive 6-step setup wizard:
1. Check Azure CLI
2. Azure login
3. Prompt for AI Foundry project name
4. Prompt for app name and region
5. Run `deploy.ps1`
6. Show summary with URLs

### 13.6 Scripts

| Script | Purpose |
|--------|---------|
| `start-local-mcp.ps1` | Local dev: loads Azure settings, creates venv, starts uvicorn with MCP |
| `install-powerbi-modeling-mcp.ps1` | Download MCP server from VS Code marketplace |
| `powerbi-modeling-mcp-common.ps1` | Shared MCP helper functions |
| `bootstrap-mcp-worker-vm.ps1` | Initialize Azure VM as MCP worker |
| `publish-managed-project.ps1` | ZIP and publish PBIP project |
| `sync-managed-project.ps1` | Sync project between local and managed storage |

---

## 14. Data Flow Diagrams

### 14.1 Teams Message → Response

```
User sends message in Teams
         │
         ▼
Foundry bridge endpoint
         │
         ▼
MessageRouter.process()
         │
    ┌────┴────────────────────────────────┐
    │                                      │
    ▼                                      ▼
FlowEngine                          ChatAgent.respond()
(if guided flow active)              (Azure OpenAI gpt-4o-mini)
    │                                      │
    │                              ┌───────┴───────┐
    │                              │ Tool call?     │
    │                              │               │
    │                          No  │           Yes │
    │                              ▼               ▼
    │                         Text reply    _execute_action()
    │                                              │
    │                              ┌───────────────┴──────────────────────┐
    │                              │               │                      │
    │                              ▼               ▼                      ▼
    │                     run_analyst()     show_data_sources()    start_create_power_bi()
    │                              │               │                      │
    │                              ▼               ▼                      ▼
    │                  CompanyAssistant    Graph API scan          Start FlowEngine
    │                  .submit_request()   + Project store
    │                              │
    │                              ▼
    │                     synthesize_analysis()
    │                     (Azure OpenAI)
    │
    ▼
Response sent to Teams
```

### 14.2 Guided Flow: Create Power BI

```
start_create_power_bi()
         │
    ┌────┴───────────────────────────────────────────────────────┐
    │                                                             │
    ▼                                                             │
Step 0: Choose data source                                        │
    │ (Excel, PBIP project, Blob, SharePoint, Fabric)            │
    ▼                                                             │
Step 1: Upload Excel/CSV                                          │
    │ (Teams attachment or URL)                                   │
    ▼                                                             │
Step 2: Cloud ingestion                                           │
    │ ├─ download_excel_to_temp()                                 │
    │ ├─ infer_schema_and_staging_sql()                           │
    │ └─ company_assistant.queue_data_upload()                    │
    ▼                                                             │
Step 3: Name the report                                           │
    │ └─ graph_client.scan_publish_destinations()                 │
    ▼                                                             │
Step 4: Choose publish target (SharePoint / Fabric / Both)        │
    │ └─ Auto-select if only 1 option                            │
    ▼                                                             │
Step 5: Select workspace/site/library                             │
    │                                                             │
    ▼                                                             │
_submit_build()                                                   │
    │ └─ company_assistant.submit_request(mode='analyze')         │
    │                                                             │
    ▼                                                             │
Run record created ← status: accepted or blocked_for_approval    │
└─────────────────────────────────────────────────────────────────┘
```

### 14.3 Project Modification via MCP

```
POST /api/projects/{id}/modify
  { instruction: "Add a measure..." }
         │
         ▼
ManagedProjectService.modify_project_with_mcp()
         │
    ┌────┴────────────────────┐
    │ Report instruction?      │ Model instruction?
    ▼                          ▼
ReportEditorService        PowerBIMCPService.modify_project()
.apply_instruction()              │
    │                             ├─ Spawn MCP subprocess
    │                             ├─ Connect to semantic model
    │                             │
    │                             ▼
    │                      ┌─────────────────────┐
    │                      │  Agentic Loop        │
    │                      │                      │
    │                      │  Foundry plans step  │◄──┐
    │                      │       │              │   │
    │                      │       ▼              │   │
    │                      │  MCP executes tool   │   │
    │                      │       │              │   │
    │                      │       ▼              │   │
    │                      │  Result → Foundry    │───┘
    │                      │                      │
    │                      │  Until "completed"   │
    │                      │  or max_steps        │
    │                      └─────────────────────┘
    │                             │
    │                             ▼
    │                      Export to TMDL folder
    │                             │
    └──────────┬──────────────────┘
               ▼
    GitVersionStore.commit_project()
               │
               ▼
    Return {status, summary, tool_trace, risks}
```

### 14.4 Foundry RAG Query

```
"What columns are in the Sheet1 table?"
         │
         ▼
ManagedProjectService.query_project(project_id, question)
         │
         ├─ Build project summary (tables, measures, relationships)
         ├─ Load vector_store_id from context record
         ├─ Load learned lessons
         │
         ▼
FoundryClient.answer_project_question(summary, question, vector_store_id, ...)
         │
         ▼
_run_agent_prompt()
         │
         ├─ Create/reuse Foundry agent with FileSearchTool
         ├─ Send prompt to thread
         ├─ Foundry runs agent (RAG retrieval + generation)
         ├─ Extract answer + citations
         │
         ▼
Return {answer, citations, applied_lessons}
```

---

## 15. Environment Variables Reference

### Azure AI

| Variable | Required | Default | Purpose |
|----------|----------|---------|---------|
| `AZURE_AI_PROJECT_NAME` | Yes (for Foundry) | — | Azure AI Foundry project name |
| `AZURE_AI_PROJECT_ENDPOINT` | Yes (for Foundry) | — | Foundry endpoint URL |
| `AZURE_AI_MODEL_DEPLOYMENT` | Yes (for Foundry) | — | Model deployment name (e.g. `gpt-4o`) |
| `AZURE_OPENAI_ENDPOINT` | Yes (for Teams bot) | — | Azure OpenAI endpoint |
| `AZURE_OPENAI_KEY` | Yes (for Teams bot) | — | Azure OpenAI API key |
| `AZURE_OPENAI_DEPLOYMENT` | No | `gpt-4o-mini` | Azure OpenAI deployment name |

### Azure Infrastructure

| Variable | Required | Default | Purpose |
|----------|----------|---------|---------|
| `AZURE_SUBSCRIPTION_ID` | No | — | Azure subscription |
| `AZURE_RESOURCE_GROUP` | No | — | Resource group |
| `AZURE_STORAGE_ACCOUNT` | No | — | Blob storage account name |
| `AZURE_STORAGE_KEY` | No | — | Blob storage access key |

### Teams Integration

| Variable | Required | Default | Purpose |
|----------|----------|---------|---------|
| `TEAMS_BRIDGE_ENABLED` | No | `False` | Enable simple bridge endpoint |
| `TEAMS_BRIDGE_SHARED_SECRET` | Yes (if bridge) | — | Auth secret for bridge |
| `TEAMS_CHANNEL_MODE` | No | `foundry_agent` | Teams channel mode (Foundry-only runtime) |
| `TEAMS_APP_CLIENT_ID` | Yes (if Graph/Fabric discovery enabled) | — | Entra app client ID |
| `TEAMS_APP_CLIENT_SECRET` | Yes (if Graph/Fabric discovery enabled) | — | Entra app client secret |
| `TEAMS_APP_TENANT_ID` | Yes (if Graph/Fabric discovery enabled) | — | Entra tenant ID |

### MCP

| Variable | Required | Default | Purpose |
|----------|----------|---------|---------|
| `POWERBI_MCP_TRANSPORT` | No | `stdio` | MCP transport type |
| `POWERBI_MCP_EXECUTION_TARGET` | No | `local` | `local` or `cloud_worker` |
| `POWERBI_MODELING_MCP_COMMAND` | Yes (for MCP) | — | Path to MCP executable |
| `POWERBI_MCP_WORKER_BASE_URL` | No | — | Cloud worker URL |
| `POWERBI_MCP_WORKER_API_KEY` | No | — | Cloud worker auth key |

### Application

| Variable | Required | Default | Purpose |
|----------|----------|---------|---------|
| `API_HOST` | No | `0.0.0.0` | Server bind address |
| `API_PORT` | No | `8000` | Server port |
| `APP_DATA_PATH` | No | `./data` | Runtime data directory |
| `DEBUG` | No | `False` | Debug mode |
| `LOG_LEVEL` | No | `INFO` | Logging level |

---

## 16. Dependencies

### Core Framework
- `fastapi 0.104.1` — Web framework
- `uvicorn 0.24.0` — ASGI server
- `pydantic 2.5.0` / `pydantic-settings 2.1.0` — Validation and settings

### Azure SDKs
- `azure-identity 1.14.0` — DefaultAzureCredential
- `azure-storage-blob 12.19.0` — Blob storage client
- `azure-ai-projects 1.0.0` — AI Foundry SDK (agents, threads, vector stores)
- `openai >=1.40.0` — Azure OpenAI client

### Data Processing
- `pandas 2.1.3` — DataFrames (Excel → RAG markdown)
- `openpyxl 3.1.5` — Excel reading
- `numpy 1.26.2` — Numerical computing

### Source Control
- `dulwich 0.22.8` — Pure Python Git (no system Git required)

### Other
- `requests 2.31.0` — HTTP client
- `lxml 4.9.3` — XML parsing
- `python-json-logger 2.0.7` — Structured logging
- `python-dotenv 1.0.0` — `.env` file loading

---

## 17. Tests

| Test File | Module Under Test | What It Tests |
|-----------|-------------------|---------------|
| `tests/unit/test_project_registry.py` | `ProjectRegistry` | Upsert and read operations |
| `tests/unit/test_pbip_parser.py` | `PBIPParser` | PBIP structure parsing with fixtures |
| `tests/unit/test_pbip_parser_modern.py` | `PBIPParser` | Modern TMDL format parsing |
| `tests/unit/test_git_version_store.py` | `GitVersionStore` | Version control without system Git |
| `tests/unit/test_powerbi_mcp_service.py` | `PowerBIMCPService` | Semantic model path resolution |
| `tests/local_chat_test.py` | Chat integration | End-to-end chat flow |
| `tests/two_turn_ctx_test.py` | Multi-turn context | Context preservation across turns |
