# Azure AI Foundry PBIP Editor

A managed Power BI PBIP platform with Azure AI Foundry orchestration, cloud foundation services, API-first workflows, and optional MCP-backed model editing.

## Overview

This system provides:
- Explicit multi-agent roles:
	- Orchestrator Agent
	- Chat Agent
	- PBVIZ Agent
	- Microsoft MCP Agent PBIP Editor Agent
	- Database Agent
- Managed PBIP Uploads: Upload a PBIP zip and store a managed copy inside the service
- API-first Company Assistant contracts under `/api/v1`
- Planner-led orchestration scaffolding for analyze, propose, execute modes
- Governance gate support (approval before execution)
- Orchestrator skill learning loop: reusable lessons persisted as markdown and reused in later planning/Foundry prompts
- Persistent orchestrator state store so runs/uploads survive API restarts
- Specialist escalation agents inside one orchestration ecosystem:
	- Dataset Sample Agent for quick data-context fetches
	- Custom Visual Agent for mock PBIP custom visual attachment
	- Dashboard Guidelines RAG Agent for guideline retrieval from a folder or parameterized path
- Excel ingestion queue contract for structured database ingestion workflows
- Cloud foundation deployment assets under `infra/v1`
- Azure Integration: Blob Storage, Service Bus, Key Vault, Container Apps, SQL, App Insights
- Foundry persistent session layer (agent/thread reuse per project) with session visibility endpoints
- MCP Edit Path: The API can call Microsoft Power BI Modeling MCP when running on a host where the local MCP executable is installed

## Project Structure

```
├── excel/                  # Excel data files
├── powerbi/               # Power BI PBIP project
├── src/
│   ├── azure_ai/          # Azure AI Foundry integration
│   ├── pbip_editor/       # PBIP parsing and editing logic
│   └── api/               # REST API endpoints
├── tests/                 # Unit and integration tests
├── docs/                  # Documentation
├── config/                # Configuration files
└── scripts/               # Utility scripts
```

## Setup

### Prerequisites
- Python 3.9+
- Azure subscription with AI Foundry
- Git
- Power BI Desktop (optional, for testing)

### Installation

1. Clone the repository:
```bash
git clone <repository-url>
cd azure-ai-pbip-editor
```

2. Create virtual environment:
```bash
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
```

3. Install dependencies:
```bash
pip install -r requirements.txt
```

4. Configure Azure credentials:
```bash
cp config/.env.example .env
# Edit .env with your Azure credentials
```

5. Run setup script:
```bash
python scripts/setup.py
```

## Quick Start

### Start the API Server
```bash
python src/api/main.py
```

The API will be available at `http://localhost:8000`

### Interfaces

This system has two interfaces and no browser UI:

- **Microsoft Teams bot** — the primary user-facing interface (production traffic)
- **REST API** — programmatic access at `http://localhost:8000/docs` (OpenAPI) and `http://localhost:8000/api/v1` (Company Assistant)

### Typical Workflow

1. Submit planner request with `POST /api/v1/requests`
2. Check orchestration status with `GET /api/v1/runs/{run_id}`
3. Approve gated runs with `POST /api/v1/runs/{run_id}/approve`
4. Execute approved runs with `POST /api/v1/runs/{run_id}/execute`
5. Upload Excel for ingestion with `POST /api/v1/projects/{project_id}/data-uploads`
6. Review learned skills with `GET /api/v1/projects/{project_id}/skills`
7. Query dashboard guideline RAG with `POST /api/v1/projects/{project_id}/guidelines/query`

### Local Windows MCP Workflow

For real semantic model edits through Microsoft Power BI Modeling MCP, start the same app locally on Windows:

```powershell
.\scripts\start-local-mcp.ps1
```

If PowerShell blocks local scripts on your machine, use:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start-local-mcp.ps1
```

The launcher now auto-detects an existing install and, if needed, downloads the official Microsoft package into `data-local\tools\powerbi-modeling-mcp`.

If you want to install the executable first:

```powershell
.\scripts\install-powerbi-modeling-mcp.ps1
```

Useful helpers:

```powershell
.\scripts\sync-managed-project.ps1 -ProjectId "sales-demo-cloud"
.\scripts\publish-managed-project.ps1 -ProjectId "sales-demo-cloud" -ProjectPath ".\data-local\imports\sales-demo-cloud"
```

Detailed guide:

- [docs/BUILD_GUIDE.md § Phase 7 — Power BI MCP Integration](docs/BUILD_GUIDE.md)

### MCP Editing

Cloud-hosted chat, upload, versioning, and downloads work in Azure App Service.

Microsoft Power BI Modeling MCP edits support two runtime execution targets:

- Local target: this host runs the local stdio MCP executable directly.
- Cloud worker target: this host forwards `/modify` requests to a worker API host that has local MCP configured.

Cloud worker dispatch is loop-safe (`X-Coassist-MCP-Hop` header). A forwarded request executes remotely only once, then runs local MCP on the worker host.

### Cloud Worker /modify Dispatch

Set these values on the gateway API host (the host receiving public `/modify` calls):

```env
POWERBI_MCP_EXECUTION_TARGET=cloud_worker
POWERBI_MCP_WORKER_BASE_URL=http://<worker-host>:8000
POWERBI_MCP_WORKER_TIMEOUT_SECONDS=180
# Optional shared secret header sent to worker
POWERBI_MCP_WORKER_API_KEY=<secret>
```

Set these values on the worker API host (the host that actually runs MCP):

```env
POWERBI_MCP_EXECUTION_TARGET=local
POWERBI_MCP_TRANSPORT=stdio
POWERBI_MODELING_MCP_COMMAND=C:\mcp\installed\extension\server\powerbi-modeling-mcp.exe
POWERBI_MODELING_MCP_SKIP_CONFIRMATION=true
```

If you use your dedicated VM worker, keep managed projects synchronized to the worker host before calling `/modify`.

### Teams via Foundry (No custom bot endpoint)

Use Teams as the chat surface and route messages into this runtime through:

- `POST /api/teams/foundry/messages`
- `POST /api/teams/messages` (alias)

Recommended app settings:

```env
TEAMS_CHANNEL_MODE=foundry_agent
TEAMS_BRIDGE_ENABLED=true
TEAMS_CHAT_BACKEND=foundry
TEAMS_APP_CLIENT_ID=<entra-app-client-id>
TEAMS_APP_CLIENT_SECRET=<entra-app-client-secret>
TEAMS_APP_TENANT_ID=<entra-tenant-id>
```

Bridge security:

- If `TEAMS_BRIDGE_SHARED_SECRET` is set, send `X-Teams-Bridge-Secret`.

Conversation context behavior:

- Send `conversation_id` and `user_id` in each message payload.
- The runtime derives a stable `session_key` (`conversation_id:user_id`).
- Foundry persistent threads are isolated by `project_id + session_key` to avoid cross-user context bleed.
- For container durability, use `TEAMS_STATE_BACKEND=azure_blob`.

Example payload:

```json
{
	"type": "message",
	"text": "status run_abcd1234",
	"conversation_id": "19:teams-thread-id",
	"user_id": "aad-user-object-id"
}
```

Supported conversational commands:

- `help`
- `prompts`
- `create power bi`
- `status <run_id>`
- `approve <run_id> [reason]`
- `execute <run_id>`
- `what is happening`

### Static App-Identity Power BI Tool (Foundry Custom Tool)

For Teams-published Foundry workflows where user OBO passthrough is unavailable, this app now exposes a static workspace Power BI tool API using service principal identity.

Enable with:

```env
POWERBI_TOOL_ENABLED=true
POWERBI_TOOL_SHARED_SECRET=<shared-secret>
POWERBI_STATIC_WORKSPACE_IDS=["<workspace-guid-1>","<workspace-guid-2>"]
POWERBI_STATIC_DEFAULT_WORKSPACE_ID=<workspace-guid-1>
```

Endpoints (OpenAPI-importable in Foundry):

- `GET /api/tools/powerbi/workspaces`
- `GET /api/tools/powerbi/workspaces/{workspace_id}/reports`
- `GET /api/tools/powerbi/workspaces/{workspace_id}/datasets`
- `POST /api/tools/powerbi/workspaces/{workspace_id}/reports/{report_id}/clone`
- `POST /api/tools/powerbi/workspaces/{workspace_id}/reports/{report_id}/export-page`

Auth:

- Send header `X-PowerBI-Tool-Secret: <POWERBI_TOOL_SHARED_SECRET>`

Notes:

- Workspace access is strictly allow-listed by `POWERBI_STATIC_WORKSPACE_IDS`.
- This is static app access, not dynamic per-user access.
- See [docs/ARCHITECTURE.md § 5. API Layer](docs/ARCHITECTURE.md) for the route registration details.

### Use AI Foundry For Analysis
```python
from src.project_store import get_managed_project_service

service = get_managed_project_service()
response = service.query_project("sales-demo", "What is this model about?")
```

## API Endpoints

### System
- GET /api/system/status - Host capabilities and configuration summary
- GET /api/system/foundry/sessions - List persisted Foundry sessions (project -> agent/thread)
- DELETE /api/system/foundry/sessions/{project_id} - Clear persisted Foundry sessions (supports optional `session_scope` or `clear_all_scopes=true`)
- GET /api/system/topology - View orchestration topology graph payload (nodes/edges/runtime)
- GET /api/system/topology/ui - Visual topology graph UI (rendered from live topology payload)

### Managed Projects
- GET /api/projects - List managed projects
- POST /api/projects/register-upload - Upload a PBIP zip and optional context file
- POST /api/projects/{project_id}/context-upload - Upload or replace a RAG context file
- GET /api/projects/{project_id} - Get managed project details
- GET /api/projects/{project_id}/versions - List managed versions
- GET /api/projects/{project_id}/download - Download the managed PBIP zip
- POST /api/projects/{project_id}/query - Ask a RAG-backed question about the project
- POST /api/projects/{project_id}/modify - Run MCP-backed edits when MCP is configured on the host

For query responses, the payload includes lesson audit fields:
- applied_lessons: the exact learned lessons injected into the Foundry prompt
- applied_lessons_count: number of injected lessons

### Company Assistant (V1)
- POST /api/v1/requests - Submit planner-led request in analyze/propose/execute mode
- GET /api/v1/runs/{run_id} - Get planner/governance run status and artifacts
- POST /api/v1/runs/{run_id}/approve - Approve a blocked run
- POST /api/v1/runs/{run_id}/execute - Execute an approved run
- POST /api/v1/projects/{project_id}/data-uploads - Upload Excel and queue database ingestion batch
- GET /api/v1/projects/{project_id}/skills - List persisted markdown skill files and recent reusable lessons
- POST /api/v1/projects/{project_id}/guidelines/query - Query dashboard-building guidelines from default corpus or a parameterized path

### AI Operations
- POST /api/ai/analyze - Analyze a project
- POST /api/ai/generate-measure - Generate a measure suggestion
- POST /api/projects/{project_id}/analyze - Analyze a managed project

Foundry-backed project analysis and question/measure generation now include recent learned project lessons (from orchestrator markdown skills) as additional prompt context.

AI operation payloads also include lesson audit fields (applied_lessons and applied_lessons_count) so each run can be inspected for what reusable skill context was used.

During orchestration, planner routing can trigger:
- Dataset sample fetch to enrich proposals when data context is missing
- Custom visual generation/attachment when standard visuals are insufficient
- RAG guideline retrieval from `COMPANY_ASSISTANT_GUIDELINES_DIR` or request-provided corpus path

## Configuration

Configuration files are located in `config/`:
- settings.py - General application settings
- azure_config.py - Azure service configuration
- pbip_config.py - PBIP-specific settings

Environment variables should be set in `.env`:
```
AZURE_SUBSCRIPTION_ID=...
AZURE_RESOURCE_GROUP=...
AZURE_AI_PROJECT_NAME=...
AZURE_STORAGE_ACCOUNT=...
PBIP_PROJECT_PATH=...
COMPANY_ASSISTANT_GUIDELINES_DIR=docs/guides/dashboard_guidelines
COMPANY_ASSISTANT_CUSTOM_VISUAL_OUTPUT_DIR=powerbi/powerbifile.Report/definition/StaticResources/RegisteredResources
COMPANY_ASSISTANT_STATE_STORE_PATH=data/orchestrator-state/assistant-state.json
FOUNDRY_PERSISTENT_SESSIONS_ENABLED=true
FOUNDRY_SESSION_STORE_PATH=data/foundry-state/foundry-sessions.json
POWERBI_MCP_EXECUTION_TARGET=local
POWERBI_MCP_WORKER_BASE_URL=
POWERBI_MCP_WORKER_TIMEOUT_SECONDS=180
POWERBI_MCP_WORKER_API_KEY=
TEAMS_BRIDGE_ENABLED=false
TEAMS_BRIDGE_SHARED_SECRET=
TEAMS_BRIDGE_DEFAULT_PROJECT_ID=1
TEAMS_BRIDGE_DEFAULT_MODE=analyze
TEAMS_BRIDGE_DEFAULT_TARGET_ENVIRONMENT=dev
TEAMS_BRIDGE_DEFAULT_REQUIRE_APPROVAL=true
TEAMS_CHANNEL_MODE=foundry_agent
TEAMS_CHAT_BACKEND=foundry
TEAMS_APP_CLIENT_ID=
TEAMS_APP_CLIENT_SECRET=
TEAMS_APP_TENANT_ID=
TEAMS_STATE_BACKEND=file
TEAMS_STATE_PATH=data/teams-state
TEAMS_STATE_CONTAINER=teams-state
TEAMS_SESSION_BLOB_NAME=sessions.json
TEAMS_PREFERENCE_BLOB_NAME=user-preferences.json
```

Guideline corpus included for local testing:
- `docs/guides/dashboard_guidelines/executive_layout.md`
- `docs/guides/dashboard_guidelines/visual_storytelling.md`

## Managed Versioning

Managed PBIP artifacts are versioned inside the application's internal repository. Use the API to inspect the history:

```bash
curl http://localhost:8000/api/projects/sales-demo/versions
```

## Azure Blob Storage

Uploaded context files are cached locally and optionally mirrored to Azure Blob Storage. The managed project metadata includes the blob URL when storage is configured.

## Testing

Run tests:
```bash
pytest tests/
```

Run specific test file:
```bash
pytest tests/unit/test_pbip_parser.py -v
```

Generate coverage report:
```bash
pytest --cov=src tests/
```

## Documentation

Start here depending on what you want to do:

| I want to… | Read |
|---|---|
| Understand the whole system end-to-end | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| Know how charts get created from a Teams message | [docs/guides/chart_creation.md](docs/guides/chart_creation.md) |
| Build this thing from scratch, phase by phase | [docs/BUILD_GUIDE.md](docs/BUILD_GUIDE.md) |
| Deploy code changes to Azure Container Apps | [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) · [AZURE_DEPLOY.md](AZURE_DEPLOY.md) |
| Operate the Fabric cloud edit flow in production | [docs/BIBLE.md](docs/BIBLE.md) |
| Know what the REST API exposes | [docs/api/endpoints.md](docs/api/endpoints.md) |
| Edit PBIP files programmatically (local flow) | [docs/guides/pbip_editing.md](docs/guides/pbip_editing.md) |
| Integrate Azure AI Foundry | [docs/guides/azure_ai_integration.md](docs/guides/azure_ai_integration.md) |
| Apply the brand styling to new visuals | [docs/guides/dashboard_guidelines/](docs/guides/dashboard_guidelines/) |

### Day-to-day operations (live environment)

Current production target:

- **ACR:** `acrwzzflrodcgdko` (in `rg-coassist-prod`)
- **Container App:** `coassist-work-api` (in `rg-coassist-prod`)
- **Image tag convention:** `coassist-work-api:v<N>` — increment on each deploy
- **Teams entry:** `POST /api/teams/foundry/messages`

Build and roll a new revision:

```bash
# 1. Build image in ACR (no local Docker needed)
az acr build \
  --registry acrwzzflrodcgdko \
  --resource-group rg-coassist-prod \
  --image coassist-work-api:v<N> \
  --file Dockerfile .

# 2. Update the container app to the new image
az containerapp update \
  --name coassist-work-api \
  --resource-group rg-coassist-prod \
  --image acrwzzflrodcgdko.azurecr.io/coassist-work-api:v<N>

# 3. Confirm the new revision is Running and taking traffic
az containerapp revision list \
  --name coassist-work-api \
  --resource-group rg-coassist-prod \
  --query "[?properties.active].{name:name,running:properties.runningState,traffic:properties.trafficWeight,image:properties.template.containers[0].image}" \
  -o table
```

End-to-end test the chart pipeline against the live Fabric report without going through Teams:

```bash
python tools/dev-tests/verify-xzy.py    # inspect current state of the test report
python tools/dev-tests/reset-xzy.py     # reset xzy to pie-chart-only
python tools/dev-tests/test-xzy-flow.py # full pull → edit → push → verify cycle
```

See [docs/guides/chart_creation.md § 7](docs/guides/chart_creation.md#7-testing-the-pipeline-locally) for the full local test loop.

## Contributing

1. Create a feature branch: `git checkout -b feature/your-feature`
2. Make your changes
3. Add tests for new functionality
4. Commit: `git commit -am 'Add feature'`
5. Push: `git push origin feature/your-feature`
6. Create Pull Request

## License

MIT License - See LICENSE file for details

## Support

For issues, questions, or suggestions:
- Create an issue in the repository
- Ping on Teams in the `#coassist` channel

## Roadmap

- Local MCP bridge guidance for semantic model edits
- Additional PBIP save and diff tooling
- Better model-aware edit planning
- Richer version comparisons in the UI
- Improved large-project performance
