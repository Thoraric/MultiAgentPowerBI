# CoAssist Work Bot: The Complete Architecture Bible

> **Purpose:** This document is the definitive guide to understanding, building, maintaining, and expanding the CoAssist multi-agent Power BI orchestration system. If you had to rebuild this from scratch, this is the blueprint.

---

## Table of Contents

1. [What This System Does](#1-what-this-system-does)
2. [Architecture Overview](#2-architecture-overview)
3. [Building Blocks in Order](#3-building-blocks-in-order)
4. [Layer-by-Layer Deep Dive](#4-layer-by-layer-deep-dive)
5. [The Fabric Cloud Edit Flow (Hardest Part)](#5-the-fabric-cloud-edit-flow)
6. [Data Flow: End-to-End Request Lifecycle](#6-data-flow-end-to-end-request-lifecycle)
7. [File Reference Map](#7-file-reference-map)
8. [Configuration & Environment Variables](#8-configuration--environment-variables)
9. [Azure Infrastructure](#9-azure-infrastructure)
10. [Pitfalls & Hard Lessons](#10-pitfalls--hard-lessons)
11. [Maintenance Guide (Without a Coding Agent)](#11-maintenance-guide-without-a-coding-agent)
12. [Expansion Playbook](#12-expansion-playbook)
13. [Testing Strategy](#13-testing-strategy)
14. [Glossary](#14-glossary)

---

## 1. What This System Does

A user opens Microsoft Teams, messages a bot, and says:

> "Please edit my xzy report by adding a pie chart with doctors"

Behind the scenes, this triggers a chain of 8+ coordinated steps:
1. The LLM understands the intent and picks the right tool
2. The system auto-discovers the "xzy" report in the user's Fabric workspace
3. It pulls the report definition from Fabric's REST API
4. It pulls the semantic model (TMDL) to understand available tables/columns
5. An LLM picks the best table (`DimDoctor`) and fields (`doctorname`, `specialization`)
6. It converts from Fabric's format (PBIR) to an editable format (PBIP)
7. It creates the visual with proper field bindings
8. It converts back to PBIR format and pushes to Fabric
9. A quality control agent verifies the visual was saved correctly
10. The user sees progress updates in Teams throughout

**In short:** Natural language in Teams -> automated Power BI report editing in the cloud.

---

## 2. Architecture Overview

```
+-----------------+      +------------------------+      +--------------------+
| Microsoft Teams | ---> | Azure Container Apps   | ---> | Fabric / Power BI  |
| (Bot Framework) |      | coassist-work-api:v12  |      | Graph / SharePoint |
+-----------------+      +------------------------+      +--------------------+
                                    |
         +--------------------------+----------------------------+
         |                          |                            |
   +------------+          +----------------+             +--------------+
   | ChatAgent  |          | MessageRouter  |             | GraphClient  |
   | (LLM tool  |  -----> | (dispatch +    | --------->  | (Fabric /    |
   |  picker)   |          |  checklist/    |             |  PowerBI /   |
   +------------+          |  flow engine)  |             |  Graph APIs) |
                           +----------------+             +--------------+
                                    |
                           +----------------+
                           | ServiceRunner  |  <--- ReportEditorService
                           | (add_visual,   |  <--- CompanyAssistantService
                           |  analyst, QC,  |         |
                           |  screenshot)   |         v
                           +----------------+   14 specialist agents
                                                (Planner, Governance,
                                                 Analyst, PBVIZ, ...)
```

### The Three Pillars

| Pillar | What It Does | Key Files |
|--------|-------------|-----------|
| **Language Understanding** | LLM interprets user messages, picks tools | `src/teams/chat_agent.py` |
| **Action Execution** | Dispatches to services, coordinates agents | `src/teams/message_router.py`, `src/teams/services.py` |
| **External APIs** | Talks to Fabric, Graph, Power BI, SharePoint | `src/teams/graph_client.py` |

---

## 3. Building Blocks in Order

If you were to build this from scratch, here is the exact order:

### Phase 1: Foundation (Week 1-2)

**Step 1: FastAPI Server**
- File: `src/api/main.py`
- A basic HTTP server with health check, CORS, and error handling.
- This is your container's entry point: `uvicorn src.api.main:app`

**Step 2: Configuration System**
- File: `config/settings.py`
- Pydantic `BaseSettings` class that reads all config from environment variables.
- Every feature flag, API key, and path is defined here with sensible defaults.
- **Rule:** Never hardcode secrets. Everything goes through `settings.`

**Step 3: Session Store**
- File: `src/teams/session_store.py`
- Thread-safe key-value store for conversation state.
- Supports two backends: local JSON file or Azure Blob Storage.
- Sessions auto-expire after 7 days.
- **Why first:** Every other component needs to read/write session state.

**Step 4: Microsoft Graph Client**
- File: `src/teams/graph_client.py`
- OAuth2 client credentials flow for Service Principal authentication.
- Token caching with thread-safe scope-based management.
- Methods for: Fabric workspaces, Power BI reports/datasets, SharePoint sites/files, report export.
- **This is the most API-dense file.** Every external Microsoft API call goes through here.

### Phase 2: Teams Integration (Week 2-3)

**Step 5: Bot Framework Endpoint**
- File: `src/api/routes/teams_routes.py`
- `POST /api/messages` receives Bot Framework activities from Teams.
- Parses user ID, conversation ID, message text.
- Authenticates bot replies via Bot Service connector token.
- **Three token strategies:** Client credentials, Managed Identity, DefaultAzureCredential.

**Step 6: Chat Agent (LLM Layer)**
- File: `src/teams/chat_agent.py`
- Wraps Azure OpenAI or AI Foundry for natural language understanding.
- Defines a **system prompt** with rules and 24 tool definitions.
- The LLM picks a tool (e.g., `add_visual_to_report`) but does NOT execute it.
- Context-tier retry: if LLM seems uncertain, retry with more conversation history.

**Step 7: Message Router**
- File: `src/teams/message_router.py`
- Central dispatcher: receives message, asks ChatAgent for intent, executes the action.
- Maps 24+ tool names to handler functions.
- Handles: direct commands, attachments, guided flows, and LLM-routed actions.

**Step 8: Conversation Manager**
- File: `src/teams/conversation.py`
- Clean wrapper over SessionStore for conversation history and preferences.
- Stores action summaries so the LLM has long-term memory of what happened.

### Phase 3: Core Business Logic (Week 3-5)

**Step 9: Service Runner**
- File: `src/teams/services.py` (~2000 lines, the largest file)
- Executes all tool actions: analyst, visual editing, screenshots, data queries.
- Contains the Fabric pull/edit/push flow.
- Contains LLM-driven field resolution and quality control.

**Step 10: Report Editor Service**
- File: `src/report_editor/service.py`
- Creates/modifies visuals in PBIP format.
- Knows all Power BI visual types (pieChart, clusteredColumnChart, lineChart, etc.)
- Handles field binding (queryState with projections).
- Works with local file system (temp directory in cloud flow).

**Step 11: Company Assistant Service (Orchestrator)**
- File: `src/company_assistant/service.py`
- Central orchestrator that coordinates 14 specialist agents.
- Three-phase workflow: Planning -> Parallel Specialist Execution -> Governance.
- ThreadPoolExecutor for parallel agent runs (max 6 workers).

**Step 12: Specialist Agents**
- File: `src/company_assistant/agents.py` (~1080 lines, 14 specialist agents)
- Each agent is a `@dataclass` with a single responsibility.
- Examples: PlannerAgent, DatabaseAgent, AnalystAgent, PBVIZAgent, DashboardGuidelinesRAGAgent, CustomVisualAgent.

### Phase 4: Advanced Features (Week 5-7)

**Step 13: Proactive Messaging**
- File: `src/teams/proactive.py`
- Sends messages to Teams WITHOUT the user sending one first.
- Stores conversation references (serviceUrl + conversationId) per session.
- Methods: `send_text()`, `send_image()`, `send_checklist()`, `send_confirmation_card()`.
- In-memory image cache with 10-minute TTL for report previews.

**Step 14: Checklist Executor**
- File: `src/teams/checklist.py`
- LLM decomposes complex requests into 3-8 ordered steps.
- Runs in a background daemon thread.
- Sends proactive progress updates per step.
- Maps step actions to ServiceRunner methods.

**Step 15: Guided Flow Engine**
- File: `src/teams/flow_engine.py`
- State machine for multi-step "Create Power BI" workflow.
- Steps: choose data source -> upload file -> pick destination -> name report -> publish.
- Auto-selection logic (skip steps with only one option).

**Step 16: Data Source Manager**
- File: `src/teams/data_sources.py`
- Scans Fabric workspaces + SharePoint + managed projects.
- Fuzzy-matches project names for user queries.

### Phase 5: Cloud Edit Flow (Week 7-8)

**Step 17: Fabric PBIR <-> PBIP Conversion**
- File: `src/teams/services.py` (methods: `_ensure_report_pages`, `_sync_pages_to_report_json`, `_pbip_visual_to_pbir_container`)
- **This was the hardest part to get right.** See Section 5 for details.

**Step 18: Smart Field Resolution**
- File: `src/teams/services.py` (method: `_resolve_visual_fields`)
- Reads TMDL files to build model summary.
- Asks LLM to pick the best table and columns for the requested visual.

**Step 19: Quality Control**
- File: `src/teams/services.py` (method: `_quality_control_visual`)
- After pushing to Fabric, pulls the report back and verifies:
  - The visual type exists in sections
  - Field projections are present in config

### Phase 6: Infrastructure (Week 8-9)

**Step 20: Docker + Azure Container App**
- Files: `Dockerfile`, `infra/azd/main.bicep`, `azure.yaml`
- Python 3.11-slim base image.
- Azure Container Registry for image storage.
- Azure Container App for serverless hosting.

**Step 21: Bot Registration**
- File: `teams-app-package/manifest.json`
- Azure Bot Service registration with messaging endpoint.
- Teams app package (manifest + icons).

---

## 4. Layer-by-Layer Deep Dive

### Layer 1: HTTP Entry Points

```
src/api/main.py                    # FastAPI app, CORS, health check
src/api/routes/teams_routes.py     # POST /api/messages (Bot Framework)
src/api/routes/ai_routes.py        # POST /api/ai/analyze, /modify, etc.
src/api/routes/project_routes.py   # CRUD for managed PBIP projects
src/api/routes/pbip_routes.py      # Direct PBIP file operations
src/api/routes/company_assistant_routes.py  # Orchestrator API
src/api/routes/powerbi_tool_routes.py      # Static Power BI tool (OpenAPI)
src/api/routes/system_routes.py    # System status, topology, sessions
```

Every route is a thin wrapper that calls into service classes. No business logic in routes.

### Layer 2: Teams Message Processing Pipeline

```
Incoming Teams Message
    |
    v
teams_routes.py: handle_bot_framework_activity()
    |-- Parse activity (userId, conversationId, text, attachments)
    |-- Store conversation reference for proactive messaging
    |-- Build session_key = "{conversationId}:{userId}"
    |
    v
message_router.py: MessageRouter.process()
    |-- Check for empty text / attachments
    |-- Check for direct commands (help, approve, status)
    |-- Check for active guided flow -> FlowEngine
    |-- Otherwise -> ChatAgent.respond()
    |
    v
chat_agent.py: ChatAgent.respond()
    |-- Build system prompt with session context
    |-- Call Azure OpenAI / Foundry with conversation history
    |-- Extract tool call from response (if any)
    |-- Return ChatResponse(text, action, action_args)
    |
    v
message_router.py: _execute_action()
    |-- Map action name to handler function
    |-- Call ServiceRunner / DataSourceManager / FlowEngine
    |-- Return user-friendly response text
    |
    v
teams_routes.py: Send reply via Bot Framework connector
```

### Layer 3: Service Execution

```
services.py: ServiceRunner
    |
    |-- run_analyst()           -> CompanyAssistantService
    |-- add_visual_to_report()  -> ReportEditorService + Fabric APIs
    |-- run_change_request()    -> CompanyAssistantService
    |-- query_data_source()     -> pandas (Excel/CSV reading)
    |-- capture_report_screenshot() -> Power BI Export API
    |-- plan_and_execute_report_task() -> ChecklistExecutor
    |-- fabric_list_workspace() -> Graph Client (Power BI API)
    |-- sharepoint_browse_files() -> Graph Client (Graph API)
    |-- get_design_guidelines() -> DashboardGuidelinesRAGAgent
```

### Layer 4: Agent Orchestration

```
company_assistant/service.py: CompanyAssistantService
    |
    |-- PLANNING:    PlannerAgent.plan()
    |-- PHASE ONE:   Parallel(DatabaseContextAgent, DatasetSampleAgent,
    |                         DashboardGuidelinesRAGAgent, PBVIZAgent,
    |                         MicrosoftListsAgent, SharePointFilesAgent)
    |-- PHASE TWO:   Parallel(DatabaseAgent, AnalystAgent)
    |-- PROPOSAL:    ReportAssistantAgent.propose()
    |-- GOVERNANCE:  GovernanceAgent.evaluate()
    |-- EXECUTION:   ExecutionAgent + MicrosoftMCPPBIPEditorAgent
    |                + CustomVisualAgent + DatabaseAgent
```

### Layer 5: External APIs

```
graph_client.py: MicrosoftGraphClient
    |
    |-- Token Management (OAuth2 client credentials, thread-safe cache)
    |
    |-- Fabric API (scope: https://api.fabric.microsoft.com/.default)
    |   |-- pull_fabric_item_definition()  # getDefinition
    |   |-- push_fabric_item_definition()  # updateDefinition
    |   |-- _poll_fabric_operation()       # Async 202 polling
    |
    |-- Power BI API (scope: https://analysis.windows.net/powerbi/api/.default)
    |   |-- list_powerbi_reports()
    |   |-- list_powerbi_datasets()
    |   |-- list_dataset_tables()
    |   |-- clone_powerbi_report()
    |   |-- export_report_page()
    |
    |-- Microsoft Graph (scope: https://graph.microsoft.com/.default)
    |   |-- list_sharepoint_sites()
    |   |-- list_drive_children()
    |   |-- download_file_from_sharepoint()
    |   |-- upload_file_to_sharepoint()
    |   |-- list_site_lists()
```

---

## 5. The Fabric Cloud Edit Flow

**This is the most complex part of the system and the one with the most pitfalls.**

> For a verified, line-number-precise walkthrough of the chart pipeline (from Teams message to Fabric visual), see **[docs/guides/chart_creation.md](guides/chart_creation.md)**. This section is the conceptual overview; `chart_creation.md` is the implementation map.

### Fabric Edit Lifecycle (State Machine)

```
  [IDLE]
    |
    |  user: "add a pie chart to xzy"
    v
  [RESOLVE REPORT]  ---- not found ---> [ERROR: report missing]
    |  found report_id
    v
  [PULL REPORT PBIR]                   (graph.pull_fabric_item_definition, async 202)
    |                                  |
    |  202 Accepted                    v
    |                              [POLL /operations/{id}]  (retry w/ backoff)
    |  <----------- succeeded ---------+
    |
    v
  [PULL SEMANTIC MODEL TMDL]           (same pattern, different itemType)
    |
    v
  [CONVERT PBIR -> PBIP]               (_ensure_report_pages)
    |
    v
  [LLM PICKS TABLE + FIELDS]           (_resolve_visual_fields)
    |
    v
  [CREATE VISUAL (PBIP)]               (ReportEditorService.create_visual)
    |
    v
  [CONVERT PBIP -> PBIR]               (_sync_pages_to_report_json +
    |                                   _pbip_visual_to_pbir_container)
    v
  [PUSH REPORT PBIR]                   (graph.push_fabric_item_definition, 202)
    |                                  |
    |                                  v
    |                              [POLL /operations/{id}]
    |  <----------- succeeded ---------+
    |
    v
  [GRACE DELAY 2s]                     (avoid stale-read race)
    |
    v
  [PULL REPORT BACK + QC]              (_quality_control_visual)
    |
    |  type + projections present? --> [SUCCESS] -> proactive msg to Teams
    |
    |  missing? --> [QC WARNING] -> still report success but flag in Teams
    v
  [IDLE]
```

Error paths: any step can hit `ConnectionResetError`, HTTP 429, or 5xx from Fabric. Since v11 these are handled by the 4-attempt retry with backoff + fresh `requests.Session()` per call in `graph_client.py`. `Connection: close` is set on every Fabric request to prevent stale keep-alive sockets.

### The Problem

Fabric stores report definitions in **PBIR format** (Power BI Internal Report format):
```json
// report.json
{
  "sections": [{
    "name": "ReportSection1",
    "displayName": "Overview",
    "visualContainers": [{
      "x": 30, "y": 30, "width": 580, "height": 380,
      "config": "{\"singleVisual\":{\"visualType\":\"pieChart\",...}}",
      "query": "{\"Commands\":[{\"SemanticQueryDataShapeCommand\":{...}}]}",
      "filters": "[]"
    }]
  }]
}
```

But `ReportEditorService.create_visual()` expects **PBIP format** (Power BI Project):
```
definition/pages/pages.json          # {"pageOrder": ["page1"]}
definition/pages/page1/page.json     # {"displayName": "Overview"}
definition/pages/page1/visuals/v1/visual.json  # Structured JSON
```

Key differences:
| Aspect | PBIR (Fabric) | PBIP (Local) |
|--------|--------------|--------------|
| Pages | `sections[]` array in report.json | `definition/pages/` directories |
| Position | Flat: `x`, `y`, `width`, `height` | Nested: `position: {x, y, ...}` |
| Config | **Stringified JSON** in `config` field | Structured object in `visual` field |
| Query | **Stringified JSON** in `query` field | Structured in `visual.query.queryState` |
| Projections | In config: `singleVisual.projections` | In queryState role objects |

### The Solution: Two-Way Conversion

```
Fabric                    Temp Directory                    Fabric
(PBIR)    -- PULL -->    (PBIR files)                      (PBIR)
                             |
                    _ensure_report_pages()
                    (PBIR sections -> PBIP pages)
                             |
                    create_visual()
                    (adds visual in PBIP format)
                             |
                    _sync_pages_to_report_json()
                    (PBIP pages -> PBIR sections)
                             |
                    _pbip_visual_to_pbir_container()
                    (converts visual.json -> visualContainer)
                             |
                         -- PUSH -->
```

### Conversion Details

**PBIR -> PBIP** (`_ensure_report_pages`):
1. Parse `report.json` sections array
2. For each section, create `definition/pages/{sectionName}/`
3. Write `page.json` with displayName and dimensions
4. Extract existing `visualContainers` into `visuals/{name}/visual.json`
5. Create `pages.json` with `pageOrder` array

**PBIP -> PBIR** (`_sync_pages_to_report_json` + `_pbip_visual_to_pbir_container`):
1. Read all visual.json files from pages directories
2. Convert each to PBIR format:
   - Flatten `position` to top-level `x`, `y`, `width`, `height`
   - Build `config` as stringified JSON with `singleVisual.visualType`, `projections`, `prototypeQuery`, `layouts`
   - Build `query` as stringified JSON with `SemanticQueryDataShapeCommand`, `Binding`, `DataReduction`
   - Set `filters` to `"[]"`
3. Update `report.json` sections with new visualContainers
4. Delete the temporary `definition/pages/` directory
5. Push only original PBIR files back to Fabric

### Smart Field Resolution

When the user says "add a pie chart with doctors", the LLM needs to pick the right table and columns:

1. `_summarise_tmdl()` reads all `.tmdl` files and builds a compact model summary:
   ```
   Table: DimDoctor
     - doctorid (int64)
     - doctorname (string)
     - specialization (string)
     - experienceyears (int64)
   ```

2. `_resolve_visual_fields()` sends this to the LLM with a specialized prompt:
   ```
   "Pick the best TABLE and FIELDS for a pie chart.
    User mentioned 'doctors'. Prefer names over IDs."
   ```

3. LLM returns: `{"table": "DimDoctor", "fields": {"category": "doctorname", "y": "experienceyears"}}`

### Quality Control

After pushing, `_quality_control_visual()`:
1. Pulls the report back from Fabric
2. Parses `report.json` sections
3. Checks each `visualContainer.config` for matching `visualType`
4. Verifies `projections` exist in the config
5. Sends proactive message: "Quality check passed" or warning

---

## 6. Data Flow: End-to-End Request Lifecycle

### Example: "Please edit xzy by adding a pie chart with doctors"

```
1. USER sends message in Teams
   |
2. Bot Framework POSTs to /api/messages
   |-> teams_routes.py extracts text, session_key, stores conversation ref
   |
3. MessageRouter.process()
   |-> No active flow, no direct command
   |-> Calls ChatAgent.respond()
   |
4. ChatAgent builds prompt with:
   |-> System prompt (REPORT IDENTIFICATION RULES, VISUAL EDITING RULES)
   |-> Conversation history (last 30-100 messages)
   |-> Session context (last_report, action_summaries)
   |-> 24 tool definitions
   |
5. Azure OpenAI returns tool call:
   |-> action: "add_visual_to_report"
   |-> args: {visual_type: "pie chart", report_name: "xzy", fields: {}}
   |
6. MessageRouter._execute_action()
   |-> Calls ServiceRunner.add_visual_to_report()
   |
7. ServiceRunner.add_visual_to_report()
   |-> No local project found
   |-> Falls through to _add_visual_via_fabric()
   |
8. _add_visual_via_fabric():
   a. _find_fabric_report("xzy") -> lists workspace, fuzzy matches -> report_id
   b. Proactive message: "Pulling report xzy from Fabric..."
   c. graph.pull_fabric_item_definition(report) -> 5 PBIR parts
   d. graph.pull_fabric_item_definition(semanticModel, TMDL) -> 22 TMDL parts
   e. Write all parts to temp directory as PBIP structure
   f. _ensure_report_pages() -> convert PBIR sections to PBIP pages
   g. _resolve_visual_fields() -> LLM picks DimDoctor + doctorname
   h. Proactive message: "Adding pie chart to the report..."
   i. ReportEditorService.create_visual() -> creates visual.json in pages
   j. _sync_pages_to_report_json() -> converts back to PBIR format
   k. Proactive message: "Pushing changes back to Fabric..."
   l. _collect_fabric_parts() -> reads all files as base64
   m. graph.push_fabric_item_definition() -> pushes to Fabric
   n. _quality_control_visual() -> pulls back, verifies
   o. Proactive message: "Quality check passed"
   |
9. Response sent back to Teams with visual creation summary
```

---

## 7. File Reference Map

### Core Application
| File | Lines | Purpose |
|------|-------|---------|
| `src/api/main.py` | ~60 | FastAPI app, CORS, health check, route registration |
| `config/settings.py` | ~180 | All environment variables with Pydantic validation |
| `config/azure_config.py` | ~50 | Azure-specific computed properties |
| `config/pbip_config.py` | ~80 | Power BI file structure constants |

### Teams Integration (The Brain)
| File | Lines | Purpose |
|------|-------|---------|
| `src/teams/chat_agent.py` | ~550 | LLM integration, system prompt, 24 tool definitions |
| `src/teams/message_router.py` | ~500 | Central dispatcher, action execution |
| `src/teams/services.py` | ~2000 | ALL service execution logic, Fabric flow, QC |
| `src/teams/graph_client.py` | ~800 | Microsoft Graph/Fabric/Power BI API client |
| `src/teams/proactive.py` | ~150 | Send messages to Teams without user trigger |
| `src/teams/checklist.py` | ~120 | Multi-step task decomposition and execution |
| `src/teams/flow_engine.py` | ~600 | Guided "Create Power BI" state machine |
| `src/teams/session_store.py` | ~200 | Durable session storage (file or Azure Blob) |
| `src/teams/conversation.py` | ~80 | Conversation history and preferences |
| `src/teams/data_sources.py` | ~200 | Data source scanning and fuzzy matching |
| `src/teams/formatters.py` | ~150 | User-friendly message templates |
| `src/teams/data_utils.py` | ~120 | Excel/CSV processing and schema inference |

### Agent System (The Specialists)
| File | Lines | Purpose |
|------|-------|---------|
| `src/company_assistant/service.py` | ~530 | Central orchestrator, 3-phase workflow |
| `src/company_assistant/agents.py` | ~1080 | 14 specialist agents (Planner, Database, MicrosoftLists, SharePointFiles, Analyst, PBVIZ, MicrosoftMCPPBIPEditor, DatabaseContext, ReportAssistant, Governance, Execution, DatasetSample, DashboardGuidelinesRAG, CustomVisual) |
| `src/company_assistant/state_store.py` | ~140 | Persistent run state (JSON) |
| `src/company_assistant/learning.py` | ~140 | Lesson storage per project |
| `src/company_assistant/models.py` | ~80 | RunRecord, DataUploadRecord |

### Report Editing
| File | Lines | Purpose |
|------|-------|---------|
| `src/report_editor/service.py` | ~1200 | Visual creation, type mapping, field binding |
| `src/pbip_editor/editors/pbip_editor.py` | ~200 | Direct PBIP file manipulation |
| `src/pbip_editor/parsers/pbip_parser.py` | ~300 | Parse PBIP project structure |

### Project Management
| File | Lines | Purpose |
|------|-------|---------|
| `src/project_store/service.py` | ~400 | Project registration, MCP modification, context |
| `src/project_store/registry.py` | ~40 | JSON-backed project registry |
| `src/project_store/git_version_store.py` | ~100 | Git versioning for PBIP files |

### MCP Integration
| File | Lines | Purpose |
|------|-------|---------|
| `src/powerbi_mcp/service.py` | ~300 | Power BI MCP agentic loop |
| `src/powerbi_mcp/client.py` | ~100 | MCP tool execution client |

### Azure AI
| File | Lines | Purpose |
|------|-------|---------|
| `src/azure_ai/foundry/foundry_client.py` | ~200 | Azure AI Foundry integration |
| `src/azure_ai/foundry/persistent_sessions.py` | ~100 | Foundry session persistence |
| `src/azure_ai/clients/blob_storage_client.py` | ~80 | Azure Blob operations |

### API Routes
| File | Lines | Purpose |
|------|-------|---------|
| `src/api/routes/teams_routes.py` | ~200 | Bot Framework endpoint, proactive reply, image serving |
| `src/api/routes/ai_routes.py` | ~150 | AI analysis, measure generation, project modification |
| `src/api/routes/project_routes.py` | ~200 | Project CRUD, upload, versioning |
| `src/api/routes/company_assistant_routes.py` | ~140 | Orchestrator request/approve/execute |
| `src/api/routes/powerbi_tool_routes.py` | ~180 | Static Power BI tool for Foundry OpenAPI |
| `src/api/routes/system_routes.py` | ~100 | Health, topology, session management |

### Infrastructure
| File | Purpose |
|------|---------|
| `Dockerfile` | Container image build |
| `docker-compose.yml` | Local development |
| `azure.yaml` | Azure Developer CLI config |
| `infra/azd/main.bicep` | Container Registry + Container App |
| `infra/azd/modules/container-app.bicep` | App configuration, scaling, env vars |
| `infra/azd/modules/container-registry.bicep` | ACR setup |
| `deploy.bicep` | App Service deployment (alternative) |
| `teams-app-package/manifest.json` | Teams bot manifest |

---

## 8. Configuration & Environment Variables

### Critical Variables (Must Set for Production)

| Variable | Example | Used By |
|----------|---------|---------|
| `TEAMS_APP_CLIENT_ID` | `abc123-...` | Graph Client (Service Principal) |
| `TEAMS_APP_CLIENT_SECRET` | `secret~...` | Graph Client (OAuth2) |
| `TEAMS_APP_TENANT_ID` | `4b7100b5-...` | Graph Client (Token endpoint) |
| `FABRIC_DEFAULT_WORKSPACE_ID` | `8c594253-...` | Fabric API calls |
| `BOT_APP_ID` | `abc123-...` | Bot Framework authentication |
| `BOT_APP_SECRET` | `secret~...` | Bot Framework token |
| `AZURE_AI_PROJECT_ENDPOINT` | `https://...` | AI Foundry / OpenAI |
| `AZURE_OPENAI_ENDPOINT` | `https://...` | Azure OpenAI API |
| `AZURE_OPENAI_KEY` | `sk-...` | Azure OpenAI API |
| `AZURE_OPENAI_DEPLOYMENT` | `gpt-4o-mini` | LLM model name |

### Feature Flags

| Variable | Default | Effect |
|----------|---------|--------|
| `TEAMS_BRIDGE_ENABLED` | `false` | Enable legacy bridge endpoints |
| `TEAMS_CHAT_BACKEND` | `foundry` | `foundry` or `azure_openai` |
| `TEAMS_CHANNEL_MODE` | `foundry_agent` | Channel processing mode |
| `TEAMS_STATE_BACKEND` | `file` | `file` or `azure_blob` |
| `POWERBI_TOOL_ENABLED` | `false` | Enable static Power BI tool |
| `POWERBI_MCP_TRANSPORT` | `stdio` | MCP transport mechanism |

### File Paths (Defaults work for development)

| Variable | Default | Purpose |
|----------|---------|---------|
| `APP_DATA_PATH` | `./data` | Application data root |
| `PBIP_REPOSITORY_PATH` | `./data/pbip-repository` | Git-managed PBIP storage |
| `PROJECT_REGISTRY_PATH` | `./data/project-registry.json` | Project metadata |

---

## 9. Azure Infrastructure

### Required Azure Resources

1. **Azure Container Registry (ACR)** - Stores Docker images
2. **Azure Container App** - Runs the API (serverless, 0.5 CPU, 1GB RAM)
3. **Azure Bot Service** - Bot Framework registration
4. **Azure AI Foundry** (or Azure OpenAI) - LLM endpoint
5. **App Registration** (Service Principal) - For Fabric/Graph API access

### Service Principal Permissions

The app registration needs these API permissions:

| API | Permission | Type | Purpose |
|-----|-----------|------|---------|
| Power BI Service | `Tenant.Read.All` | Application | List workspaces, reports |
| Power BI Service | `Tenant.ReadWrite.All` | Application | Push report definitions |
| Microsoft Graph | `Sites.Read.All` | Application | SharePoint file access |

**Plus:** The Service Principal must be added as a **Workspace Admin** in each Fabric workspace it needs to access.

### Deployment Commands

```bash
# Build and push image
az acr build --registry <acr-name> --resource-group <rg> \
  --image automatedagent:latest --file Dockerfile . --no-logs

# Update container app
az containerapp update --name <app-name> --resource-group <rg> \
  --image <acr>.azurecr.io/automatedagent:latest

# Restart to pick up new tokens
az containerapp revision restart --name <app-name> --resource-group <rg> \
  --revision <revision-name>
```

---

## 10. Pitfalls & Hard Lessons

### Authentication Pitfalls

1. **Wrong Power BI role IDs.** The Azure portal's "Add permission" dialog for Power BI shows wrong GUIDs for `Tenant.Read.All`. The correct IDs are:
   - `Tenant.Read.All`: `654b31ae-d941-4e22-8798-7add8fdf049f`
   - `Tenant.ReadWrite.All`: `28379fa9-8596-4fd9-869e-cb60a93b5d84`
   Use `POST /servicePrincipals/{spId}/appRoleAssignments` to grant the correct roles.

2. **Workspace access != API access.** Even with `Tenant.Read.All`, the Power BI API returns 401 for workspace contents unless the Service Principal is a **workspace member/admin**. Add it via `POST /admin/groups/{id}/users` with `principalType: "App"`.

3. **Cached tokens after permission changes.** After granting new permissions, the container still uses old tokens. **Must restart the container revision** to force new token acquisition.

4. **Fabric API uses a different scope.** Don't use the Power BI scope (`analysis.windows.net/...`) for Fabric endpoints. Use `https://api.fabric.microsoft.com/.default`.

### Fabric Format Pitfalls

5. **PBIR vs PBIP format mismatch.** Fabric `getDefinition` returns PBIR format (report.json with sections). `ReportEditorService.create_visual()` expects PBIP format (definition/pages/). You MUST convert between formats.

6. **Stringified JSON in PBIR.** In PBIR `visualContainers`, `config`, `query`, and `filters` are **JSON strings** (double-encoded). You can't just put a JSON object in the `config` field -- it must be `JSON.stringify()`'d.

7. **Missing projections = empty visual.** If `config.singleVisual.projections` is missing, Power BI renders the visual with no data. You MUST include the projection mapping (e.g., `{"Category": [{"queryRef": "Table.Column"}]}`).

8. **Fabric async operations.** `getDefinition` and `updateDefinition` may return 202 with a `Location` header. You must poll that URL until `status: "succeeded"`, then fetch the result from `{location}/result`.

### LLM Routing Pitfalls

9. **LLM calls wrong tool.** "Edit xyz by adding a pie chart" was routed to `get_project_details` instead of `add_visual_to_report`. Fix: Be extremely explicit in the system prompt with negative rules ("NEVER call X when user wants Y").

10. **LLM doesn't pass fields.** The LLM called `add_visual_to_report` but left `fields` empty. Fix: Smart field resolution (`_resolve_visual_fields`) that uses the LLM + TMDL model to pick fields automatically.

11. **Project '1' not found.** Default project ID is `'1'` but no local project exists. Fix: Fall through to Fabric cloud flow when local project lookup fails.

### Infrastructure Pitfalls

12. **ACR build uploads everything.** `.dockerignore` only applies during Docker build, not during `az acr build` source upload. A 76MB `data-local/` directory was uploaded every time. Fix: Move large test data outside the project or use a separate `.acrignore`.

13. **Windows encoding issues.** `az acr build` log streaming fails with `'charmap' codec can't encode characters`. Fix: Use `--no-logs` flag.

14. **Bot Framework token strategies.** The order matters: try client credentials first, then ManagedIdentity, then DefaultAzureCredential. Each has different scopes and behaviors.

---

## 11. Maintenance Guide (Without a Coding Agent)

### Adding a New Visual Type

**Files to modify:** Just `src/report_editor/service.py`

1. Find the `EXTENDED_VISUAL_TYPES` dict (~line 900). Add your mapping:
   ```python
   'your visual': 'yourVisualType',
   'your chart': 'yourVisualType',
   ```

2. Find `EXTENDED_REQUIRED_ROLES` dict. Add the required data roles:
   ```python
   'yourVisualType': ('Category', 'Y'),  # or whatever roles it needs
   ```

3. No other files need changes -- the chat agent tool description already says "etc."

### Adding a New Tool/Action

**Files to modify: 3 files, always the same pattern:**

1. **`src/teams/chat_agent.py`** - Add tool to `TOOLS` list:
   ```python
   {
       "type": "function",
       "function": {
           "name": "your_new_tool",
           "description": "What it does",
           "parameters": {...}
       }
   }
   ```
   Also update `SYSTEM_PROMPT` with rules for when to use it.

2. **`src/teams/message_router.py`** - Add action handler in `_execute_action()`:
   ```python
   if action == 'your_new_tool':
       arg1 = args.get('arg1', '')
       return self.services.your_new_method(session_key, arg1)
   ```

3. **`src/teams/services.py`** - Add the actual implementation:
   ```python
   def your_new_method(self, session_key: str, arg1: str) -> str:
       # Business logic here
       return "Result message for user"
   ```

**Pattern:** Tool definition -> Router dispatch -> Service implementation. Always these 3 files.

### Adding a New Specialist Agent

**Files to modify: 2 files:**

1. **`src/company_assistant/agents.py`** - Add new `@dataclass` agent:
   ```python
   @dataclass(slots=True)
   class YourNewAgent:
       def your_method(self, ...) -> Dict[str, Any]:
           return {'status': 'ok', 'result': ...}
   ```

2. **`src/company_assistant/service.py`** - Wire it into the orchestration:
   - Add to phase one or phase two parallel execution
   - Import and instantiate the agent
   - Collect its output into `run.artifacts`

### Changing the System Prompt

**File:** `src/teams/chat_agent.py`, variable `SYSTEM_PROMPT`

The prompt has sections:
- Tool listing and brief descriptions
- `REPORT IDENTIFICATION RULES` - When to use which tool for report names
- `MULTI-STEP TASK RULES` - When to use plan_and_execute
- `DATA UNDERSTANDING RULES` - When to query data first
- `VISUAL EDITING RULES` - Chart creation rules
- `SCREENSHOT AND CONFIRMATION RULES` - Post-edit verification
- `CRITICAL RESPONSE RULES` - Formatting and security rules

**Tips:**
- Add **negative rules** (NEVER do X) when the LLM keeps making wrong choices
- Be extremely specific about tool selection criteria
- Test changes by redeploying and trying in Teams

### Modifying the Fabric Edit Flow

**File:** `src/teams/services.py`, method `_add_visual_via_fabric()`

The flow has clearly numbered steps (Step 1 through Step 8). Each step is a few lines. To modify:
- **Change what gets pulled:** Modify Step 1-2 (pull calls)
- **Change how fields are picked:** Modify `_resolve_visual_fields()`
- **Change how visuals are created:** Modify Step 5 (create_visual call)
- **Change what gets pushed:** Modify `_collect_fabric_parts()`
- **Change QC behavior:** Modify `_quality_control_visual()`

### Updating Dependencies

**File:** `requirements.txt`

After changing dependencies:
```bash
# Rebuild and deploy
az acr build --registry <acr> --resource-group <rg> \
  --image automatedagent:latest --file Dockerfile . --no-logs
az containerapp update --name <app> --resource-group <rg> \
  --image <acr>.azurecr.io/automatedagent:latest
```

### Monitoring & Debugging

1. **Container logs:** `az containerapp logs show --name <app> --resource-group <rg>`
2. **Health check:** `GET https://<app-url>/health`
3. **System status:** `GET https://<app-url>/api/system/status`
4. **Topology:** `GET https://<app-url>/api/system/topology/ui` (visual diagram)
5. **Sessions:** `GET https://<app-url>/api/system/foundry/sessions`

### Common Maintenance Tasks

| Task | Where to Change |
|------|----------------|
| Add new visual type | `src/report_editor/service.py` |
| Add new tool/action | `chat_agent.py` + `message_router.py` + `services.py` |
| Change LLM behavior | `src/teams/chat_agent.py` (SYSTEM_PROMPT) |
| Add new API endpoint | `src/api/routes/` (new file or existing) |
| Change Fabric flow | `src/teams/services.py` (_add_visual_via_fabric) |
| Add new agent | `src/company_assistant/agents.py` + `service.py` |
| Fix auth issues | `src/teams/graph_client.py` (_get_token) |
| Change session storage | `src/teams/session_store.py` |
| Update bot manifest | `teams-app-package/manifest.json` |

---

## 12. Expansion Playbook

### Want to support a new data source (e.g., SQL Server)?

1. Add connection settings to `config/settings.py`
2. Add a new agent in `src/company_assistant/agents.py` (e.g., `SQLServerAgent`)
3. Add a method in `src/teams/services.py` (e.g., `query_sql_server`)
4. Add a tool in `chat_agent.py` and a route in `message_router.py`
5. Wire the agent into `company_assistant/service.py` phase one

### Want to add a new Teams card type?

1. Build the Adaptive Card JSON in `src/teams/proactive.py`
2. Add a new `send_*()` method to `ProactiveMessenger`
3. Call it from the relevant service method

### Want to support multi-workspace editing?

1. Add `workspace_name` parameter to `add_visual_to_report` tool definition
2. In `_find_fabric_report()`, search across multiple workspaces
3. Store workspace ID per report in session artifacts

### Want to add approval workflows for edits?

1. Use the existing `GovernanceAgent.evaluate()` in `company_assistant/agents.py`
2. Add a "pending approval" state between create_visual and push_fabric
3. Store pending edits in session
4. Add an "approve" tool and handler

### Want to integrate with another LLM provider?

1. The ChatAgent already supports two backends (OpenAI + Foundry)
2. Add a new backend class following the same pattern
3. Set `TEAMS_CHAT_BACKEND=your_provider` in env vars
4. The key interface: takes messages array, returns text + optional tool call

---

## 13. Testing Strategy

### Unit Tests
```bash
python -m pytest tests/unit/ -v
```

Key test files:
- `tests/unit/test_chat_agent_backends.py` - LLM integration
- `tests/unit/test_multi_agent_orchestration.py` - Agent coordination
- `tests/unit/test_pbip_parser.py` - PBIP file parsing
- `tests/unit/test_teams_session_store.py` - Session persistence

### Integration Tests
```bash
python -m pytest tests/test_fabric_flow_e2e.py -v
```

Tests the full PBIR <-> PBIP round-trip:
1. `test_ensure_report_pages_creates_pages_from_sections`
2. `test_ensure_report_pages_preserves_existing_visuals`
3. `test_create_visual_works_after_ensure_pages`
4. `test_sync_pages_to_report_json`
5. `test_full_round_trip_parts`

### Manual Testing Checklist

1. **List workspace:** Message bot "list my Power BI files"
2. **Add visual:** Message bot "edit xzy by adding a bar chart with specialization"
3. **Verify in Fabric:** Open the report in Power BI Service, check visual exists with data
4. **Multi-step:** Message bot "build a dashboard with KPIs and charts"
5. **Screenshot:** Message bot "show me a preview of the report"

---

## 14. Glossary

| Term | Definition |
|------|-----------|
| **PBIP** | Power BI Project - folder-based format with separate files for pages, visuals, model |
| **PBIR** | Power BI Internal Report - Fabric's format with report.json containing sections array |
| **TMDL** | Tabular Model Definition Language - text files defining tables, columns, measures |
| **PBIVIZ** | Power BI Visual - custom visual package format |
| **Fabric** | Microsoft Fabric - unified data platform (successor to Power BI Service) |
| **Semantic Model** | The data model behind a Power BI report (tables, columns, relationships, measures) |
| **Visual Container** | A chart/visual instance in a PBIR report section |
| **Query State** | PBIP format for field bindings (role -> column projections) |
| **Proactive Messaging** | Sending Teams messages without user first sending one |
| **Service Principal** | Azure app registration used for API authentication (non-user) |
| **MCP** | Model Context Protocol - protocol for AI tool execution |
| **MAF** | Microsoft Agent Framework - Azure AI agent SDK |
| **Bot Framework** | Microsoft's SDK for building conversational bots |
| **Adaptive Card** | Rich interactive card format for Teams messages |
| **DAX** | Data Analysis Expressions - Power BI's formula language |
| **Run Record** | Persistent state object tracking an orchestrator request lifecycle |

---

> **Last updated:** 2026-04-18 (verified against `coassist-work-api:v12` in `rg-coassist-prod`)
>
> **Total codebase:** ~8,000 lines of core logic across 40+ source files; 14 specialist agents in `src/company_assistant/agents.py`; 5 Microsoft Agent Framework skills in `src/skills/`.
>
> **Key principle:** Language Understanding (ChatAgent) -> Action Dispatch (MessageRouter) -> Service Execution (ServiceRunner) -> External APIs (GraphClient). Always these 4 layers.
