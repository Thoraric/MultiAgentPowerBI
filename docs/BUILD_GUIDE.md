# How to Build This System — Step-by-Step

> A timeline-driven guide that walks through building AutomatedAgent from zero.  
> Each phase explains **what** we build, **why** we chose that approach, **what alternatives** exist, and **what could still be improved**.
>
> **Channel mode update (2026-03-31):** The Teams Bot phase is historical context. Current target runtime is Foundry-first (`TEAMS_CHANNEL_MODE=foundry_agent`) without a custom bot endpoint.

---

## If you just need to build and ship

The narrative below is for understanding *how* the system was built — it's paced for learning. If you just want to rebuild the image and redeploy an existing checkout to the live Container App, you need these commands:

```bash
# Local dev loop (run the API on your machine)
python -m venv .venv && source .venv/Scripts/activate   # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
python startup.py                                        # serves http://localhost:8000

# Run the full chart pipeline without Teams (hits live Fabric)
python tools/dev-tests/reset-xzy.py      # clean the test report
python tools/dev-tests/test-xzy-flow.py  # pull → edit → push → verify
python tools/dev-tests/verify-xzy.py     # confirm state in Fabric

# Build the container image in ACR and roll the prod container app
az acr build --registry acrwzzflrodcgdko --resource-group rg-coassist-prod \
  --image coassist-work-api:v<N> --file Dockerfile . --no-logs
az containerapp update --name coassist-work-api --resource-group rg-coassist-prod \
  --image acrwzzflrodcgdko.azurecr.io/coassist-work-api:v<N>

# Confirm the revision is live
az containerapp revision list --name coassist-work-api --resource-group rg-coassist-prod \
  --query "[?properties.active].{name:name,running:properties.runningState,traffic:properties.trafficWeight,image:properties.template.containers[0].image}" -o table

# Run the test suite
pytest tests/ -q
```

Full deploy recipe with rollback, troubleshooting, and common pitfalls: [docs/DEPLOYMENT.md § Current production deploy](DEPLOYMENT.md#current-production-deploy-container-apps).
End-to-end chart pipeline walkthrough with code references: [docs/guides/chart_creation.md](guides/chart_creation.md).

---

## Table of Contents

- [Phase 0 — Foundations (Week 1)](#phase-0--foundations-week-1)
- [Phase 1 — REST API Skeleton (Week 1–2)](#phase-1--rest-api-skeleton-week-12)
- [Phase 2 — PBIP Parsing and Editing (Week 2–3)](#phase-2--pbip-parsing-and-editing-week-23)
- [Phase 3 — Project Store and Version Control (Week 3–4)](#phase-3--project-store-and-version-control-week-34)
- [Phase 4 — Azure AI Integration (Week 4–6)](#phase-4--azure-ai-integration-week-46)
- [Phase 5 — Company Assistant Orchestrator (Week 6–8)](#phase-5--company-assistant-orchestrator-week-68)
- [Phase 6 — Teams Bot (Week 8–11)](#phase-6--teams-bot-week-811)
- [Phase 7 — Power BI MCP Integration (Week 11–13)](#phase-7--power-bi-mcp-integration-week-1113)
- [Phase 8 — Containerisation and Deployment (Week 13–15)](#phase-8--containerisation-and-deployment-week-1315)
- [Phase 9 — Hardening and Production (Week 15+)](#phase-9--hardening-and-production-week-15)
- [Full Timeline Summary](#full-timeline-summary)
- [Architecture Decision Log](#architecture-decision-log)
- [Improvement Roadmap](#improvement-roadmap)

---

## Phase 0 — Foundations (Week 1)

### What we build
The project skeleton, configuration system, and development environment.

### Step 0.1 — Project structure

Create the directory layout:

```
automatedagent/
├── config/
│   ├── __init__.py
│   ├── settings.py
│   ├── azure_config.py
│   └── pbip_config.py
├── src/
│   ├── __init__.py
│   ├── api/
│   ├── pbip_editor/
│   ├── project_store/
│   ├── azure_ai/
│   ├── company_assistant/
│   ├── teams/
│   ├── powerbi_mcp/
│   ├── report_editor/
│   └── web/
├── tests/
├── data/
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
├── .env
├── .gitignore
└── .dockerignore
```

**Why this layout?** Flat `src/` packages grouped by domain. Each package is self-contained with its own models, services, and utilities. This avoids circular imports and makes it easy to test packages in isolation.

**Alternative:** A layered structure (`controllers/`, `services/`, `repositories/`). We rejected this because Power BI operations don't fit neatly into CRUD layers — the domain boundaries (PBIP editing, AI orchestration, Teams messaging) are more meaningful than technical layers.

**Improvement:** Add a `shared/` or `common/` package for cross-cutting utilities (logging config, error types). Currently some utilities live in `data_utils.py` in the teams package but are used elsewhere.

### Step 0.2 — Configuration with Pydantic

```python
# config/settings.py
from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    # ── App metadata ──
    app_name: str = "Azure AI Foundry PBIP Editor"
    app_version: str = "0.1.0"
    debug: bool = False

    # ── API server ──
    api_host: str = "0.0.0.0"
    api_port: int = 8000

    # ... 60+ settings across 10 groups

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"

settings = Settings()
```

**Why Pydantic?** Type-safe, validates on startup (fail fast), supports `.env` files, generates schema. One singleton used everywhere — no scattered `os.getenv()` calls.

**Why a singleton?** Settings are immutable at runtime. Creating one instance avoids repeated file I/O and validation. Every module imports the same `settings` object.

**Alternative:** `python-decouple`, `dynaconf`, or raw `os.getenv()`. Pydantic was chosen because:
- Type coercion is automatic (`"8000"` → `int`, `"true"` → `bool`)
- Validation errors are descriptive and immediate
- We already use Pydantic for API schemas, so no extra dependency

**Improvement:** Split settings into sub-models (e.g., `AzureSettings`, `TeamsSettings`) for better organisation. Currently all 60+ settings are in one flat class with section comments.

### Step 0.3 — Azure-specific config wrapper

```python
# config/azure_config.py
class AzureConfig:
    @property
    def is_foundry_configured(self) -> bool:
        return bool(settings.azure_ai_project_endpoint and settings.azure_ai_model_deployment)

    @property
    def blob_connection_string(self) -> str:
        return f"DefaultEndpointsProtocol=https;AccountName=..."
```

**Why a separate wrapper?** Derived properties (connection strings, availability checks) don't belong in raw settings. This keeps `settings.py` as a pure data class and `azure_config.py` as the logic layer.

**Improvement:** The `blob_connection_string` is constructed from account + key. Using `DefaultAzureCredential` for blob storage (like we do for Foundry) would eliminate the need to manage storage keys entirely.

### Step 0.4 — Dependencies

```
pip install fastapi uvicorn pydantic pydantic-settings
pip install azure-identity azure-storage-blob azure-ai-projects openai
pip install dulwich pandas openpyxl requests
pip install pytest pytest-asyncio pytest-mock
```

**Why these specific versions?**
- `fastapi 0.104.1` — stable release before the 0.110+ changes to default serialisation
- `azure-ai-projects 1.0.0` — first GA release of the Foundry SDK
- `dulwich 0.22.8` — pure Python Git (no system `git` dependency → simpler Docker image)
- `openai >=1.40.0` — minimum version supporting Azure API version `2024-10-21`

---

## Phase 1 — REST API Skeleton (Week 1–2)

### What we build
FastAPI application with health check, CORS, error handling, and route structure.

### Step 1.1 — FastAPI app setup

```python
# src/api/main.py
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title=settings.app_name, version=settings.app_version)

app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

@app.get("/health")
def health():
    return {"status": "healthy"}
```

**Why FastAPI?**
- Auto-generated OpenAPI docs (`/docs`)
- Native async support (important for AI calls that take seconds)
- Pydantic integration for request/response validation
- Middleware system for auth, logging, error handling

**Alternative:** Flask, Django REST Framework, Starlette (raw). Flask lacks async; Django is too heavy for a single-purpose API; Starlette would work but FastAPI adds validation and docs for free.

**Why `allow_origins=["*"]`?** Permissive defaults so local dev tools and the Teams Bot Framework connector can call the API without per-environment tweaks. For production, restrict this to known callers (Bot Service + any explicit clients).

**Improvement:** Replace wildcard CORS with explicit allowed origins from settings. Add rate limiting middleware. Add request ID tracing.

### Step 1.2 — Route modules

Create separate route files. Each gets its own `APIRouter` with a prefix and tag:

```python
# src/api/routes/pbip_routes.py
router = APIRouter(prefix="/api/pbip", tags=["PBIP Operations"])

# src/api/routes/project_routes.py
router = APIRouter(prefix="/api/projects", tags=["Managed Projects"])

# src/api/routes/ai_routes.py
router = APIRouter(prefix="/api/ai", tags=["AI Operations"])
```

Then register in `main.py`:

```python
app.include_router(pbip_routes.router)
app.include_router(project_routes.router)
# ... etc
```

**Why separate routers?** Each domain (PBIP editing, project management, AI, Teams, system) has its own authentication needs, rate limits, and testing strategy. Separate files keep each under 300 lines.

**Improvement:** Add API versioning (`/api/v1/`, `/api/v2/`). Currently the company assistant uses `/api/v1/` but other routes use `/api/` directly, creating an inconsistent URL scheme.

### Step 1.3 — Request/response schemas

```python
# src/api/schemas/pbip_schemas.py
from pydantic import BaseModel

class AddMeasureRequest(BaseModel):
    table_name: str
    measure_name: str
    expression: str
    format_string: str | None = None
    description: str | None = None
```

**Why Pydantic models for schemas?** FastAPI validates incoming requests automatically. Invalid payloads get a clear 422 error with field-level messages before your code even runs.

---

## Phase 2 — PBIP Parsing and Editing (Week 2–3)

### What we build
A parser that reads Power BI Project (PBIP) files and editors that modify them programmatically.

### Why PBIP?
Power BI introduced the **PBIP format** as a text-based, version-control-friendly representation of `.pbix` files. Instead of a binary blob, you get a folder of JSON and TMDL files describing the semantic model (tables, measures, relationships) and report (pages, visuals). This is what makes programmatic editing possible.

### Step 2.1 — PBIP parser

```python
# src/pbip_editor/parsers/pbip_parser.py
class PBIPParser:
    def parse(self, project_path: str) -> PBIPProject:
        # 1. Find manifest (.pbip file)
        # 2. Detect format: modern (TMDL folders) vs legacy (definition.bim JSON)
        # 3. Parse tables, columns, measures, relationships
        # 4. Extract data source bindings via regex
        # 5. Parse report definition if present
        return PBIPProject(...)
```

**Two formats to handle:**

| | Modern (TMDL) | Legacy (BIM) |
|---|---|---|
| Model | `*.SemanticModel/definition/tables/*.tmdl` | `Model/definition.bim` (single JSON) |
| Reports | `*.Report/definition/pages/*/visuals/*/visual.json` | `Report/definition.json` |
| Relationships | `relationships.tmdl` | Inside `definition.bim` |
| Introduced | 2023+ | Pre-2023 |

**Why support both?** Users bring existing projects in either format. The parser detects which one automatically and normalises to the same `PBIPProject` dataclass.

**Why regex for data source extraction?** M (Power Query) expressions like `File.Contents("C:\data.xlsx")` or `Sql.Database("server", "db")` have well-defined patterns. A full M parser would be overkill — regex catches the common patterns.

**Alternative:** Use the `pbi-tools` CLI or the Tabular Editor SDK. We avoided external dependencies because:
- `pbi-tools` requires .NET runtime → Docker complexity
- Tabular Editor is Windows-only
- Our regex approach handles the 90% case with zero dependencies

**Improvement:** Build (or integrate) a proper M expression parser for edge cases like nested function calls or line-continuation syntax.

### Step 2.2 — Data models

```python
# src/pbip_editor/models/pbip_models.py
@dataclass
class Table:
    name: str
    columns: list[dict]
    measures: list[Measure]
    source_expression: str | None

@dataclass
class PBIPProject:
    tables: list[Table]
    relationships: list[Relationship]
    data_sources: list[DataSource]
    reports: list[Report]
```

**Why dataclasses instead of Pydantic?** These are internal models, not API schemas. Dataclasses are lighter and faster. Pydantic is used only at the API boundary where validation matters.

### Step 2.3 — Editors

```python
# src/pbip_editor/editors/pbip_editor.py
class TableEditor(BaseEditor):
    def add_table(self, table: Table) -> None: ...
    def add_column(self, table_name: str, column: dict) -> None: ...

class ReportEditor(BaseEditor):
    def add_measure(self, table_name: str, measure: Measure) -> None: ...
```

**Why a BaseEditor pattern?** All editors need access to the parsed project and a shared `modified_date` tracker. The base class provides this.

### Step 2.4 — Validator

```python
class PBIPValidator:
    def validate(self, project: PBIPProject) -> dict:
        # Check: every relationship references existing tables
        # Check: every measure has a valid expression
        # Check: balanced parentheses in DAX
        # Check: data sources have connection info
```

**Why validate before editing?** Catching structural errors early (missing table references, broken DAX) prevents silent corruption that would only surface when opening the file in Power BI Desktop.

**Improvement:** Add DAX expression parsing (currently only checks parenthesis balancing). A proper DAX parser could validate function names, column references, and type compatibility.

---

## Phase 3 — Project Store and Version Control (Week 3–4)

### What we build
A managed project system that tracks PBIP projects with metadata, version history, and context files.

### Step 3.1 — Project registry

```python
# src/project_store/registry.py
class ProjectRegistry:
    def __init__(self, registry_path: str):
        self._path = registry_path  # data/project-registry.json

    def upsert_project(self, project_id: str, payload: dict): ...
    def get_project(self, project_id: str) -> dict | None: ...
    def list_projects(self) -> list[dict]: ...
```

**Why JSON file instead of a database?**
- Single-user system (one Azure Container App instance)
- Typically < 50 projects
- JSON is human-readable and easy to debug
- No database server to manage

**Alternative:** SQLite, PostgreSQL, CosmosDB. For this scale, a database adds deployment complexity without meaningful benefit. If the system scales to hundreds of concurrent users, move to SQLite (still file-based, but with proper concurrency) or CosmosDB (for Azure-native managed persistence).

**Improvement:** Add file locking or move to SQLite for safe concurrent access. Currently thread-safe via Python's GIL, but not safe across multiple processes.

### Step 3.2 — Git version control with dulwich

```python
# src/project_store/git_version_store.py
from dulwich.repo import Repo

class GitVersionStore:
    def store_project(self, project_id: str, source_path: str):
        # Copy PBIP files into data/pbip-repository/projects/{id}/
        # Initialize Git repo if needed
        # Create initial commit

    def commit_project(self, project_id: str, message: str):
        # Stage all changes → commit

    def list_versions(self, project_id: str, limit: int = 20):
        # Walk commit history → return [{sha, message, timestamp}]
```

**Why dulwich?**
- Pure Python — no `git` binary required
- Docker image stays slim (`python:3.11-slim` without `git` package for dulwich itself, though we install `git` for other reasons)
- Programmatic API (no shell subprocess calls)
- Handles all we need: init, add, commit, log

**Why Git at all?** Every AI-driven edit must be reversible. Git gives us:
1. Full history of every change with author and timestamp
2. Ability to diff any two versions
3. Free rollback to any prior state
4. Familiar model for developers

**Alternative:** Manual file copies with timestamps, Azure Blob versioning, SQLite change tracking. Git was chosen because it's the industry standard for tracking text file changes, and PBIP files are text.

**Improvement:** Add `diff` and `revert` commands to the API. Currently version history is read-only — you can list commits but can't revert to a specific version through the API.

### Step 3.3 — Managed project service

```python
# src/project_store/service.py
class ManagedProjectService:
    def register_project(self, project_id, source_path, ...):
        # 1. Copy to Git store
        # 2. Detach File.Contents() bindings (so paths don't break)
        # 3. Parse with PBIPParser
        # 4. Build summary
        # 5. Save to registry

    def attach_context_file(self, project_id, file_path):
        # 1. Cache locally
        # 2. Convert Excel → markdown (for RAG)
        # 3. Upload to Azure Blob Storage
        # 4. Index with Foundry vector store

    def modify_project_with_mcp(self, project_id, instruction):
        # 1. Detect: model change → MCP, report change → ReportEditor
        # 2. Execute modification
        # 3. Commit changes
```

**Why "detach" File.Contents()?** PBIP files often contain hardcoded local file paths like `File.Contents("C:\Users\me\data.xlsx")`. These break when moved to a server. We replace them with placeholders so the managed copy is portable.

**Why convert Excel to markdown for RAG?** Azure AI Foundry's FileSearchTool works best with text-based documents. Converting Excel sheets to markdown tables with column headers gives the RAG system structured context it can search effectively.

**Improvement:** Support more context file types (PDF, Word, PowerPoint). Currently only Excel is converted intelligently; other files are uploaded as-is.

---

## Phase 4 — Azure AI Integration (Week 4–6)

### What we build
The bridge to Azure AI Foundry for RAG queries, analysis, and planning — plus Azure Blob Storage for file persistence.

### Why Azure AI Foundry (not direct OpenAI)?
- **Managed agents** — Foundry handles agent lifecycle, thread management, and tool execution
- **Vector stores** — Built-in RAG with automatic chunking and retrieval
- **Persistent sessions** — Reuse agent/thread across multiple queries (cheaper, maintains context)
- **DefaultAzureCredential** — No API keys to manage when running on Azure

### Step 4.1 — Foundry client

```python
# src/azure_ai/foundry/foundry_client.py
from azure.ai.projects import AIProjectClient
from azure.identity import DefaultAzureCredential

class FoundryClient:
    def __init__(self):
        self.project_client = AIProjectClient(
            endpoint=azure_config.ai_project_endpoint,
            credential=DefaultAzureCredential(),
        )
        self.model_deployment = azure_config.ai_model_deployment

    def _run_agent_prompt(self, instructions, prompt, vector_store_id=None, project_id=None):
        # Core method — every Foundry interaction flows through here
        # 1. Look up existing session (if persistent sessions enabled)
        # 2. Create agent or reuse existing
        # 3. Create/reuse thread
        # 4. Send message, run, wait for completion
        # 5. Extract answer + citations
        # 6. Save session for reuse
```

**Why `_run_agent_prompt()` as the single entry point?** Every public method (answer questions, generate measures, plan MCP steps) follows the same pattern: create/reuse agent → send prompt → extract response. Centralising this avoids code duplication and ensures consistent session management.

**Why persistent sessions?** Creating a Foundry agent + vector store lookup costs ~2–5 seconds. Reusing an existing agent/thread for the same project eliminates this overhead on subsequent queries. We hash the instructions to detect when the agent needs recreation.

**Alternative:** Direct OpenAI API with custom RAG pipeline (embed → store in Pinecone/Qdrant → retrieve → prompt). Foundry was chosen because:
- Vector store management is built-in (no separate vector DB to run)
- Agent/thread abstraction matches our use case perfectly
- Authentication via DefaultAzureCredential (no API key rotation)

**Improvement:** Add token usage tracking per project. Currently we don't monitor Foundry costs at the project level. Add response caching for identical queries.

### Step 4.2 — Persistent session store

```python
# src/azure_ai/foundry/persistent_sessions.py
class FoundryPersistentSessionStore:
    # Thread-safe JSON storage for agent/thread IDs
    # Schema per session:
    #   project_id, agent_id, thread_id, vector_store_id,
    #   instructions_hash, run_count, created_utc, last_used_utc
```

**Why hash the instructions?** If the project summary changes (new tables, measures), the agent needs updated instructions. Hashing detects this automatically — changed hash → create new agent, same hash → reuse.

### Step 4.3 — Blob storage client

```python
# src/azure_ai/clients/blob_storage_client.py
class AzureBlobStorageClient:
    def upload_file(self, local_path, blob_name): ...
    def create_timestamped_backup(self, local_path, prefix): ...
    def download_backup(self, blob_name, local_path): ...
```

**Why Azure Blob Storage?**
- Context files need to persist across container restarts
- Backups need to survive redeployments
- Cheap, durable, Azure-native

**Alternative:** Azure Files (SMB mount), local volume mount. Blob Storage was chosen for simplicity — no mount configuration needed, just HTTP calls.

**Improvement:** Use Managed Identity for blob access instead of storage key. Currently we pass `AZURE_STORAGE_KEY` as an environment variable.

---

## Phase 5 — Company Assistant Orchestrator (Week 6–8)

### What we build
The AI orchestration engine that coordinates specialist agents to process complex user requests.

### Why an orchestrator with specialist agents?
A single LLM call can't reliably:
1. Plan the workflow
2. Assess risk
3. Fetch and format domain data
4. Generate a proposal
5. Evaluate governance constraints
6. Execute changes safely

Breaking this into 8 specialist agents, each with a focused prompt, produces more reliable results. Each agent does one thing well.

### Step 5.1 — The specialist agents

Build the agents in order of the pipeline:

```python
# src/company_assistant/agents.py

@dataclass
class PlannerAgent:
    """Step 1: Analyse request, assess risk, choose workflow"""
    def plan(self, request_text, project_summary, lessons) -> dict:
        # Returns: workflow type, risk level, required specialists

@dataclass
class DatabaseContextAgent:
    """Step 2: Enrich with project metadata"""
    def enrich(self, request_text, project_id) -> dict:
        # Pulls tables, columns, measures from project

@dataclass
class DatasetSampleAgent:
    """Step 3: Fetch CSV data sample"""
    def fetch_sample(self, project_id, dataset_key) -> dict:
        # Reads first N rows from dataset

@dataclass
class DashboardGuidelinesRAGAgent:
    """Step 4: Query company guidelines corpus"""
    def query(self, query_text, corpus_path) -> dict:
        # Local RAG: tokenise → score → return top matches

@dataclass
class ReportAssistantAgent:
    """Step 5: Generate proposal from all gathered context"""
    def propose(self, context) -> dict:
        # Uses Foundry to generate actionable proposal

@dataclass
class GovernanceAgent:
    """Step 6: Gate approval based on risk"""
    def evaluate(self, proposal, risk_level, mode) -> dict:
        # Decides: auto-approve or require human approval

@dataclass
class ExecutionAgent:
    """Step 7: Stage and execute PBIP mutations"""
    def execute(self, run_record) -> dict:
        # Applies changes via MCP or direct edit

@dataclass
class CustomVisualAgent:
    """Optional: Generate custom visual JSON scaffold"""
    def create_and_attach(self, spec) -> dict:
```

**Why dataclasses and not a base class hierarchy?** Each agent has a completely different interface (`plan()`, `enrich()`, `propose()`). A shared base class would add nothing. Dataclasses are the lightest container.

**Why local RAG for guidelines (instead of Foundry)?** Company guideline documents are small (< 50 files), don't change often, and need to work offline. A simple token-overlap scorer with 700-char excerpts is fast, free, and doesn't require an API call.

**Alternative:** LangChain agent framework, AutoGen, CrewAI. We avoided frameworks because:
- The pipeline is linear (not a graph), so framework overhead isn't justified
- We need precise control over what each agent sees
- Fewer dependencies = fewer breaking changes

**Improvement:**
- Make the pipeline configurable (skip agents that aren't needed)
- Add parallel execution where agents are independent (Steps 3 and 4 could run simultaneously)
- Add retry logic per agent (currently if one fails, the whole pipeline fails)

### Step 5.2 — Orchestrator service

```python
# src/company_assistant/service.py
class CompanyAssistantService:
    def submit_request(self, project_id, mode, request_text, require_approval, target_environment):
        # 1. Load lessons from OrchestratorLearningStore
        # 2. PlannerAgent.plan()
        # 3. DatabaseContextAgent.enrich()
        # 4. DatasetSampleAgent.fetch_sample()      (if planner requested)
        # 5. GuidelinesRAGAgent.query()              (if planner requested)
        # 6. ReportAssistantAgent.propose()
        # 7. GovernanceAgent.evaluate()
        # 8. Save RunRecord
        # 9. Save learning
        return run

    def approve_run(self, run_id, approved_by, reason): ...
    def execute_run(self, run_id): ...
```

**Why a run lifecycle (accepted → approved → executed)?** Destructive changes to Power BI models need human oversight. The approval gate lets users review what the AI proposes before it actually modifies files.

### Step 5.3 — Learning store

```python
# src/company_assistant/learning.py
class OrchestratorLearningStore:
    def save_run_learning(self, run):
        # Extract lessons from artifacts
        # Write to data/orchestrator-skills/{project_id}/{timestamp}-{run_id}.md

    def load_recent_lessons(self, project_id, limit=5):
        # Read last N lesson files → inject into future prompts
```

**Why persist lessons as markdown?** Human-readable, easy to inspect, and inexpensive. The Foundry agent receives them as soft context — it can use them but isn't forced to follow them.

**Improvement:** Add lesson quality scoring. Currently all lessons are treated equally. Old or contradicted lessons should be weighted lower.

### Step 5.4 — State store

```python
# src/company_assistant/state_store.py
class PersistentAssistantStateStore:
    # Thread-safe JSON file at data/orchestrator-state/assistant-state.json
    # Stores RunRecords and DataUploadRecords
```

**Same rationale as the project registry:** JSON file is sufficient for a single-instance system with low write volume.

---

## Phase 6 — Teams Bot (Week 8–11)

### What we build
A conversational AI assistant accessible through Microsoft Teams.

### Why Teams?
The primary users are business analysts who already work in Teams all day. Meeting them where they are (instead of requiring a separate app) dramatically increases adoption.

### Step 6.1 — Bot Framework client

```python
# src/teams/bot_client.py
class BotFrameworkClient:
    def get_access_token(self):
        # OAuth2 client-credentials → Bot Framework token

    def send_reply(self, activity, text):
        # POST to conversation endpoint with reply

    def send_typing(self, activity):
        # Send typing indicator (visual feedback)
```

**Why Bot Framework (not a webhook)?** Bot Framework handles:
- Authentication (validate incoming tokens)
- Conversation state management
- Adaptive Card rendering
- Proactive messaging

**Alternative:** A simple webhook that receives/sends JSON. Simpler to build, but loses typing indicators, proactive messages, and token validation.

**Improvement:** Add Adaptive Cards for richer UI (buttons, forms, carousels) instead of plain text. Currently all bot responses are Markdown text.

### Step 6.2 — Session management

```python
# src/teams/session_store.py
class SessionStore:
    # File-backed JSON with thread safety (Lock)
    # 7-day TTL with automatic pruning
    # Atomic writes (write to temp file → os.rename)
```

**Why file-backed sessions?** The container app has a persistent volume. File-based sessions are simple and require no external service (Redis, Cosmos). The 7-day TTL prevents unbounded growth.

**Why atomic writes?** If the container crashes mid-write, a partially written JSON file would corrupt all sessions. Writing to a temp file first, then renaming, ensures the file is always valid.

**Alternative:** Redis (fast, supports TTL natively), Azure Cache. For a single-instance bot, file-based is simpler and cheaper.

**Improvement:** Add session encryption at rest. Currently session data (conversation history, flow state) is stored in plaintext JSON.

### Step 6.3 — Message router

```python
# src/teams/message_router.py
class MessageRouter:
    def process(self, text, session_key, user_id, attachments=None):
        # Priority order:
        # 1. Empty + attachments → auto-detect file type
        # 2. Flow recovery (bare "1", "2" without session)
        # 3. Direct commands (help, approve, execute, status)
        # 4. Active guided flow → FlowEngine
        # 5. LLM routing → ChatAgent
```

**Why keyword-based routing before LLM?** Fast-path commands like "help" and "approve run-123" don't need an LLM call. Handling them directly saves 1–3 seconds of latency and reduces API costs.

**Why a composition pattern (not inheritance)?** `MessageRouter` holds references to `ConversationManager`, `DataSourceManager`, `ServiceRunner`, `FlowEngine`, and `ChatAgent`. Each can be tested independently and swapped out.

**Improvement:** Add intent classification as a lightweight step before LLM routing. Currently the router uses frozensets of keywords, which miss semantic variations (e.g., "I want to build a chart" vs. "create a report").

### Step 6.4 — LLM chat agent

```python
# src/teams/chat_agent.py
class ChatAgent:
    def __init__(self):
        self.client = AzureOpenAI(
            azure_endpoint=settings.azure_openai_endpoint,
            api_key=settings.azure_openai_key,
            api_version="2024-10-21",
        )

    def respond(self, text, history, system_context):
        # 1. Build system prompt with dynamic context injection
        # 2. Call Azure OpenAI with 7 function definitions
        # 3. If function_call → return tool name + args
        # 4. If text → return response directly
```

**Why Azure OpenAI (not Foundry) for chat?** Chat needs sub-second latency and function calling. Azure OpenAI's chat completions API is optimised for this. Foundry agents have higher latency (agent creation, thread management) and are better suited for complex multi-turn tasks.

**Why `gpt-4o-mini`?** Best cost/performance ratio for function calling and conversational responses. `gpt-4o` would be more capable but 10x more expensive. The system compensates with strong system prompts and progressive context loading.

**Progressive context loading:**
```
Attempt 1: 30 messages of history
    ↓ If response contains uncertainty signals
Attempt 2: 60 messages
    ↓ If still uncertain
Attempt 3: 100 messages (full history)
```

**Why?** Most questions can be answered with recent context. Loading all 100 messages every time wastes tokens. Progressive loading provides more context only when the LLM signals it needs it.

**The 7 tools** bridge the LLM to the system's capabilities. The LLM decides which tool to call based on the user's intent — this is more flexible than keyword routing.

**Improvement:**
- Add streaming responses (currently the bot waits for the full LLM response before replying)
- Add tool-call chaining (currently only one tool call per turn)
- Switch to structured outputs (`response_format`) for more reliable tool calls

### Step 6.5 — Guided flow engine

```python
# src/teams/flow_engine.py
class FlowEngine:
    # 8-step state machine stored in SessionStore:
    # choose_data_source → upload_excel → cloud_ingestion →
    # report_name → publish_target_type → select_workspace/site/library → submit
```

**Why a state machine?** The "Create Power BI" flow has strict ordering requirements (you can't pick a workspace before naming the report). A state machine enforces this, handles edge cases (user goes offline mid-flow), and survives container recycling.

**Why store flow state in SessionStore?** Azure Container Apps may recycle the container at any time. The flow state must survive this. Storing in the session file (same as conversation history) ensures recovery.

**Auto-selection:** When the user has access to exactly one Fabric workspace, the flow automatically selects it instead of showing a single-item menu. This reduces friction.

**Improvement:**
- Add "go back" capability (currently flows are forward-only)
- Support branching flows (currently linear)
- Add flow timeout (abandon stale flows after e.g. 24 hours)

### Step 6.6 — Data discovery

```python
# src/teams/data_sources.py
class DataSourceManager:
    def scan(self, session_key):
        # 1. Query Microsoft Graph → Fabric workspaces
        # 2. Query Microsoft Graph → SharePoint sites
        # 3. Load managed PBIP projects from registry
        # Return combined list
```

**Why scan at runtime?** User permissions change. Workspaces are created and deleted. Scanning live data ensures the bot always shows current options.

### Step 6.7 — Microsoft Graph client

```python
# src/teams/graph_client.py
class MicrosoftGraphClient:
    def list_fabric_workspaces(self): ...      # Power BI REST API
    def list_sharepoint_sites(self): ...       # Graph API
    def upload_file_to_sharepoint(self, ...): ...
    def export_report_page(self, ...): ...     # Power BI export-to-file
```

**Why a custom client (not the Microsoft Graph SDK)?** The Graph SDK for Python is heavyweight and adds complexity. Our client makes ~6 types of API calls — a thin `requests`-based wrapper is simpler and more debuggable.

**Thread-safe token caching:** The OAuth2 token is cached with a 60-second expiry buffer. Multiple concurrent requests share the same token without redundant auth calls.

**Improvement:** Use `msgraph-sdk` for better type hints and pagination handling. Use delegated permissions (user's own token) instead of application permissions for tenant-wide access.

### Step 6.8 — Formatters

```python
# src/teams/formatters.py
# 16 formatting functions for Teams messages
def help_text() -> str: ...
def flow_progress(step_index: int) -> str: ...  # "▓▓▓▓░░ Step 4 of 6"
def format_run_result(run, show_ids=False) -> str: ...
```

**Why dedicated formatters?** Mixing presentation logic into service code makes testing harder. Formatters are pure functions (input → string) that are trivially unit-testable.

---

## Phase 7 — Power BI MCP Integration (Week 11–13)

### What we build
A client for the Power BI Modeling MCP server (Model Context Protocol) and an AI-driven editing loop.

### What is MCP?
The **Model Context Protocol** is an open standard for connecting AI tools to external systems. The Power BI Modeling MCP server exposes semantic model operations (add measures, modify columns, manage relationships) as JSON-RPC tools that an AI agent can call.

### Step 7.1 — MCP client

```python
# src/powerbi_mcp/client.py
class PowerBIMCPClient:
    async def __aenter__(self):
        # Launch MCP server as subprocess
        self.process = await asyncio.create_subprocess_exec(
            settings.powerbi_modeling_mcp_command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )

    async def call_tool(self, tool_name, arguments):
        # Send JSON-RPC request on stdin
        # Read JSON-RPC response from stdout
        # 60-second timeout
```

**Why stdio (not HTTP)?** The MCP specification defines stdio as the primary transport for local tool servers. It's simpler than HTTP — no port management, no server startup wait.

**Why async?** MCP tool calls can take seconds (especially model operations). Async prevents blocking the API server's event loop.

**Alternative:** HTTP-based MCP (also in the spec). We support this via `POWERBI_MCP_TRANSPORT=sse` for remote MCP servers.

**Improvement:** Add connection pooling (reuse MCP process across requests). Currently each `modify_project()` call launches a new subprocess.

### Step 7.2 — Agentic MCP service

```python
# src/powerbi_mcp/service.py
class PowerBIMCPService:
    def modify_project(self, project_id, project_root, instruction, max_steps=10):
        # 1. Connect MCP client to semantic model
        # 2. List available tools and prompts
        # 3. AGENTIC LOOP:
        #    a. Send transcript to Foundry → get next planned step
        #    b. If "call_tool" → execute via MCP client
        #    c. If "completed" → break
        #    d. Append result to transcript
        #    e. Repeat up to max_steps
        # 4. Export updated model
```

**This is the key innovation.** The Foundry AI plans what MCP tools to call, MCP executes them, and the results feed back to Foundry for the next planning step. This creates an autonomous editing loop:

```
User: "Add a Total Revenue measure that sums the Amount column"
  ↓
Foundry: {action: "call_tool", tool: "add_measure", args: {table: "Sales", ...}}
  ↓
MCP: {result: "Measure added successfully"}
  ↓
Foundry: {action: "completed", summary: "Added Total Revenue measure to Sales table"}
```

**Why max_steps?** Safety guardrail. Without it, a confused AI could loop indefinitely. 10 steps is enough for any single user instruction.

**Why separate report edits from model edits?** The MCP server handles semantic model operations (tables, measures, relationships). Report visual operations (chart types, axis bindings) use a different file format (PBIR JSON) and are handled by `ReportEditorService`. The service detects which type of edit is needed and routes accordingly.

**Improvement:**
- Add rollback on failure (if step 5 of 7 fails, undo steps 1–4)
- Add cost estimation before executing (predict token usage)
- Support parallel tool calls (MCP spec allows batching)

---

## Phase 8 — Containerisation and Deployment (Week 13–15)

### What we build
Docker image, infrastructure-as-code, and deployment automation.

### Step 8.1 — Dockerfile

```dockerfile
FROM python:3.11-slim
WORKDIR /app
RUN apt-get update && apt-get install -y gcc git && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN mkdir -p /app/logs /app/temp
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD python -c "import requests; requests.get('http://localhost:8000/health', timeout=5)"
CMD ["uvicorn", "src.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

**Why `python:3.11-slim`?** Slim reduces image size from ~900MB to ~150MB. We add `gcc` (needed for some pip packages) and `git` (for dulwich operations on existing repos).

**Why `HEALTHCHECK`?** Azure Container Apps uses this to determine if the container is healthy. A failing health check triggers automatic restart.

**Alternative:** `alpine` base (even smaller but `musl` vs `glibc` causes subtle bugs with some Python packages). `distroless` (most secure but no shell for debugging).

**Improvement:**
- Multi-stage build (build deps in one stage, copy only runtime to final stage → smaller image)
- Pin the exact Python patch version (`3.11.7` not `3.11`)
- Use non-root user (`USER nobody`)

### Step 8.2 — docker-compose for local dev

```yaml
services:
  api:
    build: .
    ports: ["8000:8000"]
    volumes:
      - ./powerbi:/app/powerbi
      - ./excel:/app/excel
    environment:
      - AZURE_SUBSCRIPTION_ID=${AZURE_SUBSCRIPTION_ID}
      # ... (loaded from host env / .env file)
```

**Why docker-compose?** One `docker-compose up` starts the entire system. Volumes mount local PBIP and Excel directories for development.

### Step 8.3 — Infrastructure as Code (Bicep)

```bicep
// deploy.bicep
resource storageAccount 'Microsoft.Storage/storageAccounts@2023-01-01' = { ... }
resource appServicePlan 'Microsoft.Web/serverfarms@2023-01-01' = { ... }
resource webApp 'Microsoft.Web/sites@2023-01-01' = {
    identity: { type: 'SystemAssigned'  }    // Managed Identity
    siteConfig: {
        linuxFxVersion: 'PYTHON|3.11'       // Or Docker image
        healthCheckPath: '/health'
    }
}
```

**Why Bicep?** Azure-native IaC that:
- Has first-class VS Code support (intellisense, validation)
- Compiles to ARM templates (Azure's deployment engine)
- Is simpler than Terraform for Azure-only deployments
- Supports `what-if` deployments (preview changes before applying)

**Why System Managed Identity?** The web app gets an Azure AD identity automatically. This identity can access Foundry, Storage, and other Azure services without storing credentials. Eliminates API key management.

**Alternative:** Terraform (multi-cloud but more complex), Pulumi (code-based but requires SDK), ARM templates (verbose JSON). Bicep was chosen because we're Azure-only and it's the simplest option.

**Improvement:**
- Add Azure Container Apps to Bicep (currently deployed separately via `az containerapp up`)
- Add Key Vault for secret management
- Add Application Insights for monitoring
- Add VNet integration for network isolation

### Step 8.4 — Deployment scripts

```powershell
# quickstart.ps1 — Interactive 6-step wizard
# 1. Check Azure CLI
# 2. az login
# 3. Prompt for project name
# 4. Prompt for app name + region
# 5. Run deploy.ps1
# 6. Show URLs

# deploy.ps1 — Automated deployment
# 1. az group create
# 2. az deployment group create --template-file deploy.bicep
# 3. az webapp up
```

**Why PowerShell?** Cross-platform (runs on Windows, macOS, Linux), and Azure CLI commands are the same in PowerShell everywhere. Bash would require WSL on Windows.

---

## Phase 9 — Hardening and Production (Week 15+)

### Step 9.1 — Report editor service

```python
# src/report_editor/service.py
class ReportEditorService:
    def apply_instruction(self, project_root, instruction):
        # Parse instruction for chart type, axis bindings, page targets
        # Find target visuals in PBIR definition
        # Apply changes (clone, remap, rebind)
        # Write back to disk
```

**Why a separate report editor?** The MCP server handles semantic model changes (tables, measures). Report visuals (chart types, axis bindings) are stored in PBIR JSON files that MCP doesn't touch. The report editor fills this gap.

**42 private methods** handle the complexity of:
- Chart type conversion with valid field role transitions
- Fuzzy column matching against the semantic model
- Visual cloning with ID regeneration
- Query state remapping when chart type changes

### Step 9.2 — Testing

```
tests/
├── unit/
│   ├── test_project_registry.py      # CRUD operations
│   ├── test_pbip_parser.py           # Legacy BIM parsing
│   ├── test_pbip_parser_modern.py    # Modern TMDL parsing
│   ├── test_git_version_store.py     # Git without system git
│   └── test_powerbi_mcp_service.py   # Model path resolution
├── integration/
│   └── ...
├── local_chat_test.py                # End-to-end chat
└── two_turn_ctx_test.py              # Multi-turn context
```

**Improvement:**
- Add integration tests with Foundry mocks
- Add API endpoint tests (FastAPI TestClient)
- Add performance benchmarks for PBIP parsing
- Achieve >80% code coverage (currently focused on core modules)

---

## Full Timeline Summary

```
Week  1     ██ Phase 0: Project structure, config, settings
Week  1-2   ████ Phase 1: FastAPI skeleton, routes, schemas
Week  2-3   ████ Phase 2: PBIP parser, editors, validators
Week  3-4   ████ Phase 3: Project store, Git versioning, registry
Week  4-6   ██████ Phase 4: Azure AI Foundry client, blob storage
Week  6-8   ██████ Phase 5: Company assistant orchestrator, 8 agents
Week  8-11  ████████ Phase 6: Teams bot (router, LLM, flows, Graph)
Week 11-13  ██████ Phase 7: Power BI MCP client + agentic loop
Week 13-15  ██████ Phase 8: Docker, Bicep, deploy scripts
Week 15+    ░░░░░░ Phase 9: Report editor, testing, hardening
```

### Build order rationale

The phases follow a **bottom-up dependency chain**:

1. **Config first** — everything depends on settings
2. **API next** — provides the shell that everything hangs on
3. **PBIP parsing** — core domain logic with no external dependencies
4. **Project store** — needs parser, adds persistence
5. **AI integration** — needs project store (for context), adds intelligence
6. **Orchestrator** — needs AI, project store, parser
7. **Teams bot** — needs orchestrator, AI, project store (highest-level consumer)
8. **MCP** — independent track, plugs into project store
9. **Deployment** — wraps everything

Each phase builds on the previous one. You can test each phase independently before moving to the next.

---

## Architecture Decision Log

| # | Decision | Why | Alternative | Trade-off |
|---|----------|-----|-------------|-----------|
| 1 | Python 3.11 | Foundry SDK, FastAPI, data science ecosystem | Node.js (faster for bots), C# (better Azure SDK) | Slower than Node for I/O-bound bot work |
| 2 | FastAPI | Async, auto-docs, Pydantic integration | Flask, Django | Less battle-tested than Django for large apps |
| 3 | JSON files for state | Simple, no DB to manage, human-readable | SQLite, CosmosDB | No concurrent write safety across processes |
| 4 | dulwich for Git | Pure Python, no system dependency | pygit2 (faster), subprocess git | Slower than pygit2 for large repos |
| 5 | Azure OpenAI for chat | Sub-second latency, function calling | Foundry agents (higher latency) | Requires API key management |
| 6 | Foundry for RAG | Built-in vector stores, agent management | LangChain + Pinecone, direct embeddings | Vendor lock-in to Azure |
| 7 | Specialist agents | Focused prompts, predictable results | Single mega-prompt, LangChain agent graph | More code, harder to debug across agents |
| 8 | File-based sessions | Simple, no Redis/external service | Redis, CosmosDB, in-memory | Lost on container crash before write |
| 9 | MCP for model edits | Standard protocol, reusable tools | Direct TMDL file manipulation | Depends on external MCP server binary |
| 10 | Bicep for IaC | Azure-native, simpler than Terraform | Terraform (multi-cloud), Pulumi | Azure-only |
| 11 | Bot Framework for Teams | Official Microsoft SDK, full features | Simple webhook (less code) | Complex auth flow, heavyweight |
| 12 | Pydantic settings | Type-safe, validates on startup, .env support | python-decouple, raw os.getenv | All settings in one flat class |
| 13 | Composition over inheritance | Testable, swappable components | Class hierarchy, mixins | More boilerplate wiring |

---

## Improvement Roadmap

### High Priority
| Area | Improvement | Impact |
|------|-------------|--------|
| **Security** | Replace storage key with Managed Identity | Eliminate credential in env vars |
| **Security** | Restrict CORS origins to actual frontend domain | Prevent cross-origin attacks |
| **Security** | Add session encryption at rest | Protect conversation data |
| **Reliability** | Add retry logic per orchestrator agent | Resilience to transient failures |
| **Reliability** | Add MCP process pooling | Faster modifications, less resource churn |
| **API** | Consistent URL versioning (`/api/v1/` everywhere) | Cleaner API surface |

### Medium Priority
| Area | Improvement | Impact |
|------|-------------|--------|
| **Performance** | Streaming LLM responses to Teams | Sub-second perceived latency |
| **Performance** | Cache identical Foundry queries | Reduce API costs |
| **UX** | Adaptive Cards in Teams (buttons, forms) | Richer interaction |
| **UX** | "Go back" in guided flows | Reduce user frustration |
| **Ops** | Application Insights integration | Observability |
| **Ops** | Container Apps in Bicep template | Full IaC coverage |
| **Data** | Multi-process-safe state (SQLite) | Horizontal scaling |

### Low Priority / Future
| Area | Improvement | Impact |
|------|-------------|--------|
| **AI** | Tool-call chaining (multi-step per turn) | More capable LLM interactions |
| **AI** | Lesson quality scoring | Better learning loop |
| **Parser** | Full M expression parser | Handle edge-case data sources |
| **WebUI** | WebSocket real-time updates | Live edit previews |
| **Testing** | >80% code coverage | Catch regressions |
| **Docker** | Multi-stage build, non-root user | Smaller and more secure image |
| **API** | Rate limiting middleware | Protect against abuse |
