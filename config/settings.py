"""Application settings loaded from environment variables.

Uses Pydantic BaseSettings to read from .env files and environment
variables.  All settings have sensible defaults for local development.

Settings are grouped into sections:
- App metadata (name, version, debug)
- API server (host, port, reload)
- File paths (PBIP, Excel, app data, context cache)
- Company assistant (skills, state, guidelines)
- Azure resources (subscription, AI project, storage)
- Power BI MCP (transport, execution target, timeout)
- Teams integration (Foundry channel mode and bridge)
- Git settings (user, email, cleanup)
"""

import json
import os
import shlex
from typing import List, Optional

from pydantic_settings import BaseSettings


def _get_bool_env(name: str, default: str) -> bool:
    return os.getenv(name, default).lower() == 'true'


def _get_list_env(name: str, default: List[str]) -> List[str]:
    raw_value = os.getenv(name)
    if raw_value is None or not raw_value.strip():
        return list(default)

    try:
        parsed = json.loads(raw_value)
        if isinstance(parsed, list):
            return [str(item) for item in parsed]
    except json.JSONDecodeError:
        pass

    return shlex.split(raw_value, posix=os.name != 'nt')


class Settings(BaseSettings):
    '''Application settings loaded from environment variables.'''

    # -- App metadata --------------------------------------------------------
    app_name: str = 'Azure AI Foundry PBIP Editor'
    app_version: str = '0.1.0'
    debug: bool = _get_bool_env('DEBUG', 'False')

    # -- API server ----------------------------------------------------------
    api_host: str = os.getenv('API_HOST', '0.0.0.0')
    api_port: int = int(os.getenv('API_PORT', 8000))
    api_reload: bool = _get_bool_env('API_RELOAD', 'True')

    # -- File paths ----------------------------------------------------------
    excel_path: str = os.getenv('EXCEL_PATH', './excel')
    pbip_path: str = os.getenv('PBIP_PATH', './powerbi')

    # -- App data paths ------------------------------------------------------
    app_data_path: str = os.getenv('APP_DATA_PATH', './data')
    pbip_repository_path: str = os.getenv(
        'PBIP_REPOSITORY_PATH',
        os.path.join(app_data_path, 'pbip-repository'),
    )
    project_registry_path: str = os.getenv(
        'PROJECT_REGISTRY_PATH',
        os.path.join(app_data_path, 'project-registry.json'),
    )
    context_cache_path: str = os.getenv(
        'CONTEXT_CACHE_PATH',
        os.path.join(app_data_path, 'context-cache'),
    )
    # -- Company assistant ---------------------------------------------------
    company_assistant_skill_dir: str = os.getenv(
        'COMPANY_ASSISTANT_SKILL_DIR',
        os.path.join(app_data_path, 'orchestrator-skills'),
    )
    company_assistant_state_store_path: str = os.getenv(
        'COMPANY_ASSISTANT_STATE_STORE_PATH',
        os.path.join(app_data_path, 'orchestrator-state', 'assistant-state.json'),
    )
    company_assistant_skill_context_items: int = int(
        os.getenv('COMPANY_ASSISTANT_SKILL_CONTEXT_ITEMS', 12)
    )
    company_assistant_learning_max_lessons: int = int(
        os.getenv('COMPANY_ASSISTANT_LEARNING_MAX_LESSONS', 20)
    )
    company_assistant_guidelines_dir: str = os.getenv(
        'COMPANY_ASSISTANT_GUIDELINES_DIR',
        os.path.join('docs', 'guides', 'dashboard_guidelines'),
    )
    company_assistant_custom_visual_output_dir: str = os.getenv(
        'COMPANY_ASSISTANT_CUSTOM_VISUAL_OUTPUT_DIR',
        os.path.join(
            'powerbi',
            'powerbifile.Report',
            'definition',
            'StaticResources',
            'RegisteredResources',
        ),
    )

    # -- Azure resources -----------------------------------------------------
    azure_subscription_id: Optional[str] = os.getenv('AZURE_SUBSCRIPTION_ID')
    azure_resource_group: Optional[str] = os.getenv('AZURE_RESOURCE_GROUP')
    azure_ai_project_name: Optional[str] = os.getenv('AZURE_AI_PROJECT_NAME')
    azure_ai_project_endpoint: Optional[str] = os.getenv('AZURE_AI_PROJECT_ENDPOINT')
    azure_ai_model_deployment: Optional[str] = os.getenv('AZURE_AI_MODEL_DEPLOYMENT')
    azure_openai_endpoint: Optional[str] = os.getenv('AZURE_OPENAI_ENDPOINT')
    azure_openai_key: Optional[str] = os.getenv('AZURE_OPENAI_KEY')
    azure_openai_deployment: str = os.getenv('AZURE_OPENAI_DEPLOYMENT', 'gpt-4o-mini')
    foundry_persistent_sessions_enabled: bool = _get_bool_env(
        'FOUNDRY_PERSISTENT_SESSIONS_ENABLED',
        'True',
    )
    foundry_session_store_path: str = os.getenv(
        'FOUNDRY_SESSION_STORE_PATH',
        os.path.join(app_data_path, 'foundry-state', 'foundry-sessions.json'),
    )
    azure_storage_account: Optional[str] = os.getenv('AZURE_STORAGE_ACCOUNT')
    azure_storage_key: Optional[str] = os.getenv('AZURE_STORAGE_KEY')
    azure_storage_connection_string: Optional[str] = os.getenv('AZURE_STORAGE_CONNECTION_STRING')
    azure_context_container_name: str = os.getenv(
        'AZURE_CONTEXT_CONTAINER_NAME',
        'project-context',
    )
    azure_backup_container_name: str = os.getenv(
        'AZURE_BACKUP_CONTAINER_NAME',
        'pbip-backups',
    )

    # -- Power BI MCP -------------------------------------------------------
    powerbi_mcp_transport: str = os.getenv('POWERBI_MCP_TRANSPORT', 'stdio').lower()
    powerbi_mcp_execution_target: str = os.getenv(
        'POWERBI_MCP_EXECUTION_TARGET',
        'local',
    ).lower()
    powerbi_modeling_mcp_command: Optional[str] = os.getenv('POWERBI_MODELING_MCP_COMMAND')
    powerbi_modeling_mcp_args: List[str] = _get_list_env('POWERBI_MODELING_MCP_ARGS', [])
    powerbi_modeling_mcp_skip_confirmation: bool = _get_bool_env(
        'POWERBI_MODELING_MCP_SKIP_CONFIRMATION',
        'True',
    )
    powerbi_mcp_server_url: Optional[str] = os.getenv('POWERBI_MCP_SERVER_URL')
    powerbi_mcp_worker_base_url: Optional[str] = os.getenv('POWERBI_MCP_WORKER_BASE_URL')
    powerbi_mcp_worker_timeout_seconds: int = int(os.getenv('POWERBI_MCP_WORKER_TIMEOUT_SECONDS', '180'))
    powerbi_mcp_worker_api_key: Optional[str] = os.getenv('POWERBI_MCP_WORKER_API_KEY')

    # -- Teams integration ---------------------------------------------------
    teams_bridge_enabled: bool = _get_bool_env('TEAMS_BRIDGE_ENABLED', 'False')
    teams_bridge_shared_secret: Optional[str] = os.getenv('TEAMS_BRIDGE_SHARED_SECRET')
    teams_bridge_default_project_id: str = os.getenv('TEAMS_BRIDGE_DEFAULT_PROJECT_ID', '1')
    teams_bridge_default_mode: str = os.getenv('TEAMS_BRIDGE_DEFAULT_MODE', 'analyze')
    teams_bridge_default_target_environment: str = os.getenv('TEAMS_BRIDGE_DEFAULT_TARGET_ENVIRONMENT', 'dev')
    teams_bridge_default_require_approval: bool = _get_bool_env('TEAMS_BRIDGE_DEFAULT_REQUIRE_APPROVAL', 'False')
    teams_channel_mode: str = os.getenv('TEAMS_CHANNEL_MODE', 'foundry_agent').lower()
    teams_app_client_id: Optional[str] = os.getenv('TEAMS_APP_CLIENT_ID')
    teams_app_client_secret: Optional[str] = os.getenv('TEAMS_APP_CLIENT_SECRET')
    teams_app_tenant_id: Optional[str] = os.getenv('TEAMS_APP_TENANT_ID')
    teams_chat_backend: str = os.getenv('TEAMS_CHAT_BACKEND', 'foundry').lower()
    powerbi_tool_enabled: bool = _get_bool_env('POWERBI_TOOL_ENABLED', 'False')
    powerbi_tool_shared_secret: Optional[str] = os.getenv('POWERBI_TOOL_SHARED_SECRET')
    powerbi_static_workspace_ids: str = os.getenv('POWERBI_STATIC_WORKSPACE_IDS', '')
    powerbi_static_default_workspace_id: Optional[str] = os.getenv('POWERBI_STATIC_DEFAULT_WORKSPACE_ID')
    teams_state_backend: str = os.getenv('TEAMS_STATE_BACKEND', 'file').lower()
    teams_state_path: str = os.getenv(
        'TEAMS_STATE_PATH',
        os.path.join(app_data_path, 'teams-state'),
    )
    teams_state_container: str = os.getenv('TEAMS_STATE_CONTAINER', 'teams-state')
    teams_session_blob_name: str = os.getenv('TEAMS_SESSION_BLOB_NAME', 'sessions.json')
    teams_preference_blob_name: str = os.getenv('TEAMS_PREFERENCE_BLOB_NAME', 'user-preferences.json')

    # -- Bot Framework (Azure Bot Service → /api/messages) -------------------
    bot_app_id: Optional[str] = os.getenv('BOT_APP_ID')
    bot_app_secret: Optional[str] = os.getenv('BOT_APP_SECRET')
    bot_tenant_id: Optional[str] = os.getenv('BOT_TENANT_ID')

    # -- SharePoint agent (hardcoded site for file access) ------------------
    sharepoint_site_id: Optional[str] = os.getenv('SHAREPOINT_SITE_ID')
    sharepoint_drive_id: Optional[str] = os.getenv('SHAREPOINT_DRIVE_ID')

    # -- Fabric / Power BI agent -------------------------------------------
    fabric_default_workspace_id: Optional[str] = (
        os.getenv('FABRIC_DEFAULT_WORKSPACE_ID')
        or os.getenv('POWERBI_STATIC_DEFAULT_WORKSPACE_ID')
    )
    fabric_dax_sampling_enabled: bool = _get_bool_env('FABRIC_DAX_SAMPLING_ENABLED', 'False')

    # -- Git settings --------------------------------------------------------
    git_user_name: str = os.getenv('GIT_USER_NAME', 'AutomatedAgent')
    git_user_email: str = os.getenv('GIT_USER_EMAIL', 'noreply@automatedagent.local')
    ai_cleanup_temp_agents: bool = _get_bool_env('AI_CLEANUP_TEMP_AGENTS', 'True')

    log_level: str = os.getenv('LOG_LEVEL', 'INFO')

    class Config:
        env_file = '.env'
        case_sensitive = False

    @property
    def powerbi_static_workspace_ids_list(self) -> List[str]:
        raw = str(self.powerbi_static_workspace_ids or '').strip()
        if not raw:
            return []

        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(item).strip() for item in parsed if str(item).strip()]
        except json.JSONDecodeError:
            pass

        if raw.startswith('[') and raw.endswith(']'):
            trimmed = raw[1:-1].strip()
            if trimmed:
                return [
                    part.strip().strip('"').strip("'")
                    for part in trimmed.split(',')
                    if part.strip().strip('"').strip("'")
                ]
            return []

        return [item for item in _get_list_env('POWERBI_STATIC_WORKSPACE_IDS', [raw]) if item]


settings = Settings()
