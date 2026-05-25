import json

from fastapi import APIRouter, Query
from fastapi.responses import HTMLResponse

from config.azure_config import azure_config
from config.settings import settings
from src.azure_ai.foundry.foundry_client import FoundryClient
from src.azure_ai.foundry.persistent_sessions import get_foundry_persistent_session_store

router = APIRouter(prefix='/api/system', tags=['System'])


@router.get('/status')
async def get_system_status():
    local_mcp_configured = bool(
        settings.powerbi_mcp_transport == 'stdio'
        and settings.powerbi_modeling_mcp_command
        and settings.powerbi_modeling_mcp_skip_confirmation
    )
    cloud_worker_configured = bool(
        settings.powerbi_mcp_execution_target == 'cloud_worker'
        and settings.powerbi_mcp_worker_base_url
    )
    mcp_configured = local_mcp_configured or cloud_worker_configured

    if cloud_worker_configured:
        mcp_message = (
            'Modify requests are dispatched to a cloud worker API target. '
            'This host acts as an MCP gateway.'
        )
    elif settings.powerbi_mcp_transport != 'stdio':
        mcp_message = 'Only the Microsoft Power BI Modeling MCP stdio server is supported in this build.'
    elif local_mcp_configured:
        mcp_message = (
            'MCP editing is configured for this host. Modify requests can use the Modeling MCP server.'
        )
    else:
        mcp_message = (
            'Cloud chat, upload, RAG, versioning, and downloads are available here. '
            'Microsoft Power BI Modeling MCP edits still require a host where the local stdio '
            'MCP executable is installed, typically a Windows machine running this API locally.'
        )

    return {
        'app': {
            'name': settings.app_name,
            'version': settings.app_version,
            'docs_url': '/docs',
            'company_assistant_api_base': '/api/v1',
            'ui_status': 'deprecated',
        },
        'agent_roles': [
            'orchestrator_agent',
            'chat_agent',
            'analyst_agent',
            'pbviz_agent',
            'microsoft_mcp_agent_pbip_editor_agent',
            'database_agent',
        ],
        'foundry': {
            'configured': azure_config.is_foundry_configured,
            'project_name': settings.azure_ai_project_name,
            'project_endpoint': settings.azure_ai_project_endpoint,
            'model_deployment': settings.azure_ai_model_deployment,
            'persistent_sessions_enabled': settings.foundry_persistent_sessions_enabled,
            'session_store_path': settings.foundry_session_store_path,
        },
        'storage': {
            'configured': azure_config.is_storage_configured,
            'account': settings.azure_storage_account,
            'context_container': settings.azure_context_container_name,
            'backup_container': settings.azure_backup_container_name,
            'teams_state_backend': settings.teams_state_backend,
            'teams_state_container': settings.teams_state_container,
        },
        'mcp': {
            'transport': settings.powerbi_mcp_transport,
            'execution_target': settings.powerbi_mcp_execution_target,
            'configured': mcp_configured,
            'can_modify_on_this_host': mcp_configured,
            'local_configured': local_mcp_configured,
            'cloud_worker_configured': cloud_worker_configured,
            'cloud_worker_base_url': settings.powerbi_mcp_worker_base_url,
            'message': mcp_message,
        },
        'teams_chat': {
            'backend_preference': settings.teams_chat_backend,
            'azure_openai_configured': bool(
                settings.azure_openai_endpoint and settings.azure_openai_key and settings.azure_openai_deployment
            ),
            'foundry_chat_configured': bool(
                settings.azure_ai_project_endpoint and settings.azure_ai_model_deployment
            ),
        },
        'teams_channel': {
            'mode': settings.teams_channel_mode,
            'bridge_enabled': settings.teams_bridge_enabled,
            'bridge_endpoint': '/api/teams/foundry/messages',
        },
    }


@router.get('/foundry/sessions')
async def list_foundry_sessions():
    store = get_foundry_persistent_session_store()
    sessions = store.list_sessions()
    return {
        'persistent_sessions_enabled': settings.foundry_persistent_sessions_enabled,
        'session_store_path': settings.foundry_session_store_path,
        'session_count': len(sessions),
        'sessions': sessions,
    }


@router.delete('/foundry/sessions/{project_id}')
async def clear_foundry_session(
    project_id: str,
    delete_remote: bool = Query(False, description='If true, also attempt to delete remote Foundry thread/agent.'),
    session_scope: str | None = Query(
        None,
        description='Optional conversation/session scope. When omitted with clear_all_scopes=true, clears all scopes for the project.',
    ),
    clear_all_scopes: bool = Query(
        False,
        description='Clear all persisted scopes for the project.',
    ),
):
    store = get_foundry_persistent_session_store()
    if clear_all_scopes and not session_scope:
        if delete_remote and azure_config.is_foundry_configured:
            client = FoundryClient()
            return client.clear_persistent_session(
                project_id,
                delete_remote=True,
                clear_all_scopes=True,
            )
        removed = store.clear_project_sessions(project_id)
        return {
            'project_id': project_id,
            'session_scope': None,
            'cleared': bool(removed),
            'cleared_count': len(removed),
            'deleted_remote': False,
            'previous_sessions': removed,
        }

    existing = store.get_session(project_id, session_scope=session_scope)
    if existing is None:
        return {
            'project_id': project_id,
            'session_scope': session_scope,
            'cleared': False,
            'message': 'No persisted session found for this project.',
        }

    if delete_remote and azure_config.is_foundry_configured:
        client = FoundryClient()
        return client.clear_persistent_session(
            project_id,
            delete_remote=True,
            session_scope=session_scope,
        )

    cleared = store.clear_session(project_id, session_scope=session_scope)
    return {
        'project_id': project_id,
        'session_scope': session_scope,
        'cleared': cleared is not None,
        'deleted_remote': False,
        'previous_session': cleared,
    }


@router.get('/topology')
async def get_system_topology():
    store = get_foundry_persistent_session_store()
    sessions = store.list_sessions()
    return {
        'name': 'foundry-orchestrator-topology',
        'nodes': [
            {'id': 'teams-channel', 'label': 'Microsoft Teams Channel', 'kind': 'external'},
            {'id': 'orchestrator', 'label': 'Orchestrator Agent', 'kind': 'core'},
            {'id': 'planner-agent', 'label': 'Planning Agent', 'kind': 'specialist'},
            {'id': 'tool-mapper', 'label': 'Tool Mapping Agent', 'kind': 'specialist'},
            {'id': 'clarification-agent', 'label': 'Clarification Agent', 'kind': 'specialist'},
            {'id': 'context-manager', 'label': 'Conversation Context Manager', 'kind': 'storage'},
            {'id': 'auth-scan-agent', 'label': 'Auth + Environment Scanner', 'kind': 'specialist'},
            {'id': 'sharepoint-agent', 'label': 'SharePoint Files Agent', 'kind': 'specialist'},
            {'id': 'microsoft-list-agent', 'label': 'Microsoft Lists Agent', 'kind': 'specialist'},
            {'id': 'excel-agent', 'label': 'Excel Agent (SharePoint)', 'kind': 'specialist'},
            {'id': 'fabric-powerbi-agent', 'label': 'Fabric / Power BI Access Agent', 'kind': 'specialist'},
            {'id': 'chat-agent', 'label': 'Chat Agent', 'kind': 'specialist'},
            {'id': 'analyst-agent', 'label': 'Analyst Agent', 'kind': 'specialist'},
            {'id': 'pbviz-agent', 'label': 'PBVIZ Agent', 'kind': 'specialist'},
            {
                'id': 'mcp-pbip-editor-agent',
                'label': 'Microsoft MCP Agent PBIP Editor Agent',
                'kind': 'specialist',
            },
            {'id': 'database-agent', 'label': 'Database Agent', 'kind': 'specialist'},
            {'id': 'dataset-sample-agent', 'label': 'Dataset Sample Agent', 'kind': 'specialist'},
            {'id': 'guidelines-rag-agent', 'label': 'Dashboard Guidelines RAG Agent', 'kind': 'specialist'},
            {'id': 'custom-visual-agent', 'label': 'Custom Visual Agent', 'kind': 'specialist'},
            {'id': 'foundry', 'label': 'Azure AI Foundry', 'kind': 'external'},
            {'id': 'graph-api', 'label': 'Microsoft Graph API', 'kind': 'external'},
            {'id': 'powerbi-api', 'label': 'Power BI REST API', 'kind': 'external'},
            {'id': 'state-store', 'label': 'Persistent Orchestrator State Store', 'kind': 'storage'},
            {'id': 'teams-state-store', 'label': 'Teams Conversation State Store', 'kind': 'storage'},
            {'id': 'skill-store', 'label': 'Orchestrator Skill Markdown Store', 'kind': 'storage'},
        ],
        'edges': [
            {'from': 'teams-channel', 'to': 'orchestrator', 'label': 'user request'},
            {'from': 'orchestrator', 'to': 'planner-agent', 'label': 'understand + plan'},
            {'from': 'planner-agent', 'to': 'tool-mapper', 'label': 'map tools + parallel tasks'},
            {'from': 'tool-mapper', 'to': 'clarification-agent', 'label': 'uncertainty detected'},
            {'from': 'clarification-agent', 'to': 'teams-channel', 'label': 'ask clarifying question'},
            {'from': 'teams-channel', 'to': 'orchestrator', 'label': 'clarification response'},
            {'from': 'orchestrator', 'to': 'context-manager', 'label': 'read/write context'},
            {'from': 'context-manager', 'to': 'orchestrator', 'label': 'conversation memory'},
            {'from': 'orchestrator', 'to': 'auth-scan-agent', 'label': 'authenticate + scan environment'},
            {'from': 'auth-scan-agent', 'to': 'graph-api', 'label': 'SharePoint/Lists discovery'},
            {'from': 'auth-scan-agent', 'to': 'powerbi-api', 'label': 'Fabric/Power BI discovery'},
            {'from': 'auth-scan-agent', 'to': 'orchestrator', 'label': 'access scope map'},
            {'from': 'orchestrator', 'to': 'sharepoint-agent', 'label': 'browse files / SharePoint'},
            {'from': 'orchestrator', 'to': 'microsoft-list-agent', 'label': 'query Lists'},
            {'from': 'orchestrator', 'to': 'excel-agent', 'label': 'analyze Excel on SharePoint'},
            {'from': 'orchestrator', 'to': 'fabric-powerbi-agent', 'label': 'access reports on Fabric'},
            {'from': 'orchestrator', 'to': 'mcp-pbip-editor-agent', 'label': 'edit model / PBIP actions'},
            {'from': 'orchestrator', 'to': 'custom-visual-agent', 'label': 'custom PBIP visual assets'},
            {'from': 'orchestrator', 'to': 'guidelines-rag-agent', 'label': 'policy + dashboard guidelines'},
            {'from': 'orchestrator', 'to': 'database-agent', 'label': 'database access / schema'},
            {'from': 'orchestrator', 'to': 'dataset-sample-agent', 'label': 'dataset sampling'},
            {'from': 'orchestrator', 'to': 'analyst-agent', 'label': 'cross-source + visual analysis'},
            {'from': 'orchestrator', 'to': 'pbviz-agent', 'label': 'visual quality specialist'},
            {'from': 'orchestrator', 'to': 'chat-agent', 'label': 'response composition'},
            {'from': 'analyst-agent', 'to': 'foundry', 'label': 'advanced reasoning'},
            {'from': 'mcp-pbip-editor-agent', 'to': 'foundry', 'label': 'MCP planning loop'},
            {'from': 'guidelines-rag-agent', 'to': 'foundry', 'label': 'retrieval + grounding'},
            {'from': 'sharepoint-agent', 'to': 'orchestrator', 'label': 'specialist result'},
            {'from': 'microsoft-list-agent', 'to': 'orchestrator', 'label': 'specialist result'},
            {'from': 'excel-agent', 'to': 'orchestrator', 'label': 'specialist result'},
            {'from': 'fabric-powerbi-agent', 'to': 'orchestrator', 'label': 'specialist result'},
            {'from': 'database-agent', 'to': 'orchestrator', 'label': 'specialist result'},
            {'from': 'dataset-sample-agent', 'to': 'orchestrator', 'label': 'specialist result'},
            {'from': 'analyst-agent', 'to': 'orchestrator', 'label': 'specialist result'},
            {'from': 'pbviz-agent', 'to': 'orchestrator', 'label': 'specialist result'},
            {'from': 'custom-visual-agent', 'to': 'orchestrator', 'label': 'specialist result'},
            {'from': 'guidelines-rag-agent', 'to': 'orchestrator', 'label': 'specialist result'},
            {'from': 'chat-agent', 'to': 'teams-channel', 'label': 'progress updates + final response'},
            {'from': 'orchestrator', 'to': 'state-store', 'label': 'runs/uploads persistence'},
            {'from': 'teams-channel', 'to': 'teams-state-store', 'label': 'conversation history persistence'},
            {'from': 'orchestrator', 'to': 'skill-store', 'label': 'learning memory'},
        ],
        'runtime': {
            'foundry_sessions': len(sessions),
            'foundry_persistent_sessions_enabled': settings.foundry_persistent_sessions_enabled,
            'foundry_session_store_path': settings.foundry_session_store_path,
            'orchestrator_state_store_path': settings.company_assistant_state_store_path,
            'orchestrator_skill_dir': settings.company_assistant_skill_dir,
            'teams_state_path': settings.teams_state_path,
            'teams_state_backend': settings.teams_state_backend,
            'orchestrator_entrypoint': '/api/teams/foundry/messages',
            'design_mode': 'orchestrator_first_with_parallel_specialists',
        },
    }


@router.get('/topology/ui', response_class=HTMLResponse)
async def get_system_topology_ui():
        topology = await get_system_topology()
        topology_json = json.dumps(topology)
        return HTMLResponse(
                content=f"""
<!doctype html>
<html lang=\"en\">
<head>
    <meta charset=\"utf-8\" />
    <meta name=\"viewport\" content=\"width=device-width,initial-scale=1\" />
    <title>Orchestrator Topology</title>
    <style>
        :root {{
            --bg: #f7f8fa;
            --panel: #ffffff;
            --ink: #0f172a;
            --muted: #475569;
            --line: #cbd5e1;
            --accent: #0f766e;
            --core: #1d4ed8;
            --specialist: #9333ea;
            --storage: #047857;
            --external: #b45309;
        }}
        * {{ box-sizing: border-box; }}
        body {{
            margin: 0;
            background: radial-gradient(circle at 10% 10%, #eef2ff, transparent 35%),
                                    radial-gradient(circle at 90% 80%, #ecfeff, transparent 40%),
                                    var(--bg);
            color: var(--ink);
            font-family: Segoe UI, Tahoma, Geneva, Verdana, sans-serif;
        }}
        .wrap {{ max-width: 1200px; margin: 0 auto; padding: 20px; }}
        .header {{
            background: var(--panel);
            border: 1px solid var(--line);
            border-radius: 14px;
            padding: 14px 16px;
            display: grid;
            grid-template-columns: 1fr auto;
            gap: 12px;
            align-items: center;
            margin-bottom: 14px;
        }}
        .title {{ font-size: 20px; font-weight: 700; }}
        .meta {{ color: var(--muted); font-size: 13px; }}
        .legend {{ display: flex; gap: 10px; flex-wrap: wrap; justify-content: flex-end; }}
        .chip {{
            background: var(--panel);
            border: 1px solid var(--line);
            border-radius: 999px;
            padding: 4px 10px;
            font-size: 12px;
            color: var(--muted);
            display: flex;
            align-items: center;
            gap: 6px;
        }}
        .dot {{ width: 10px; height: 10px; border-radius: 999px; display: inline-block; }}
        .panel {{
            background: var(--panel);
            border: 1px solid var(--line);
            border-radius: 14px;
            padding: 10px;
        }}
        svg {{ width: 100%; height: min(72vh, 760px); display: block; }}
        .node-label {{ font-size: 12px; fill: #0b1220; font-weight: 600; text-anchor: middle; }}
        .edge-label {{ font-size: 11px; fill: #334155; text-anchor: middle; }}
        .runtime {{
            margin-top: 12px;
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
            gap: 10px;
        }}
        .card {{
            border: 1px solid var(--line);
            border-radius: 10px;
            padding: 10px;
            background: #f8fafc;
        }}
        .k {{ font-size: 12px; color: var(--muted); }}
        .v {{ font-size: 13px; font-weight: 700; margin-top: 4px; word-break: break-word; }}
    </style>
</head>
<body>
    <div class=\"wrap\">
        <div class=\"header\">
            <div>
                <div class=\"title\">Orchestrator-Specialist Topology</div>
                <div class=\"meta\">Live from /api/system/topology</div>
            </div>
            <div class=\"legend\">
                <div class=\"chip\"><span class=\"dot\" style=\"background:var(--core)\"></span>Core</div>
                <div class=\"chip\"><span class=\"dot\" style=\"background:var(--specialist)\"></span>Specialist</div>
                <div class=\"chip\"><span class=\"dot\" style=\"background:var(--external)\"></span>External</div>
                <div class=\"chip\"><span class=\"dot\" style=\"background:var(--storage)\"></span>Storage</div>
            </div>
        </div>

        <div class=\"panel\">
            <svg id=\"graph\" viewBox=\"0 0 1100 760\" xmlns=\"http://www.w3.org/2000/svg\">
                <defs>
                    <marker id=\"arrow\" markerWidth=\"10\" markerHeight=\"10\" refX=\"8\" refY=\"3\" orient=\"auto\" markerUnits=\"strokeWidth\">
                        <path d=\"M0,0 L0,6 L9,3 z\" fill=\"#64748b\" />
                    </marker>
                </defs>
                <g id=\"edges\"></g>
                <g id=\"edgeLabels\"></g>
                <g id=\"nodes\"></g>
            </svg>

            <div class=\"runtime\" id=\"runtime\"></div>
        </div>
    </div>

    <script>
        const topology = {topology_json};

        const palette = {{
            core: getComputedStyle(document.documentElement).getPropertyValue('--core').trim(),
            specialist: getComputedStyle(document.documentElement).getPropertyValue('--specialist').trim(),
            external: getComputedStyle(document.documentElement).getPropertyValue('--external').trim(),
            storage: getComputedStyle(document.documentElement).getPropertyValue('--storage').trim(),
            other: '#64748b',
        }};

        const pos = {{
            'teams-channel': [90, 360],
            orchestrator: [270, 360],
            'planner-agent': [430, 250],
            'tool-mapper': [430, 470],
            'clarification-agent': [260, 180],
            'context-manager': [260, 560],
            'auth-scan-agent': [600, 120],
            'sharepoint-agent': [620, 250],
            'microsoft-list-agent': [760, 250],
            'excel-agent': [900, 250],
            'fabric-powerbi-agent': [620, 380],
            'mcp-pbip-editor-agent': [760, 380],
            'pbviz-agent': [900, 380],
            'analyst-agent': [620, 510],
            'database-agent': [760, 510],
            'dataset-sample-agent': [900, 510],
            'guidelines-rag-agent': [620, 640],
            'custom-visual-agent': [760, 640],
            'chat-agent': [900, 640],
            foundry: [1030, 360],
            'graph-api': [820, 80],
            'powerbi-api': [980, 120],
            'state-store': [430, 700],
            'teams-state-store': [90, 620],
            'skill-store': [1030, 620],
        }};

        const edgeG = document.getElementById('edges');
        const edgeLabelG = document.getElementById('edgeLabels');
        const nodeG = document.getElementById('nodes');

        function nodeColor(kind) {{
            return palette[kind] || palette.other;
        }}

        function drawEdge(edge) {{
            const from = pos[edge.from] || [120, 120];
            const to = pos[edge.to] || [980, 620];
            const [x1, y1] = from;
            const [x2, y2] = to;

            const line = document.createElementNS('http://www.w3.org/2000/svg', 'line');
            line.setAttribute('x1', x1);
            line.setAttribute('y1', y1);
            line.setAttribute('x2', x2);
            line.setAttribute('y2', y2);
            line.setAttribute('stroke', '#94a3b8');
            line.setAttribute('stroke-width', '2');
            line.setAttribute('marker-end', 'url(#arrow)');
            edgeG.appendChild(line);

            const label = document.createElementNS('http://www.w3.org/2000/svg', 'text');
            label.setAttribute('x', (x1 + x2) / 2);
            label.setAttribute('y', (y1 + y2) / 2 - 8);
            label.setAttribute('class', 'edge-label');
            label.textContent = edge.label || '';
            edgeLabelG.appendChild(label);
        }}

        function drawNode(node) {{
            const [x, y] = pos[node.id] || [550, 360];
            const fill = nodeColor(node.kind);

            const circle = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
            circle.setAttribute('cx', x);
            circle.setAttribute('cy', y);
            circle.setAttribute('r', 34);
            circle.setAttribute('fill', fill);
            circle.setAttribute('opacity', '0.9');
            circle.setAttribute('stroke', '#0f172a');
            circle.setAttribute('stroke-width', '1');
            nodeG.appendChild(circle);

            const label = document.createElementNS('http://www.w3.org/2000/svg', 'text');
            label.setAttribute('x', x);
            label.setAttribute('y', y + 54);
            label.setAttribute('class', 'node-label');
            label.textContent = node.label;
            nodeG.appendChild(label);
        }}

        (topology.edges || []).forEach(drawEdge);
        (topology.nodes || []).forEach(drawNode);

        const runtime = topology.runtime || {{}};
        const runtimeHost = document.getElementById('runtime');
        Object.keys(runtime).forEach((key) => {{
            const card = document.createElement('div');
            card.className = 'card';
            const k = document.createElement('div');
            k.className = 'k';
            k.textContent = key;
            const v = document.createElement('div');
            v.className = 'v';
            v.textContent = String(runtime[key]);
            card.appendChild(k);
            card.appendChild(v);
            runtimeHost.appendChild(card);
        }});
    </script>
</body>
</html>
"""
        )
