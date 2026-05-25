"""Power BI custom tool routes for Foundry/OpenAPI integration.

These endpoints are designed for static app-identity access from a
Teams-published Foundry agent. Workspace access is constrained by an
allow-list configured in environment variables.
"""

from __future__ import annotations

import base64
from functools import lru_cache
from typing import Any

from fastapi import APIRouter, Header, HTTPException, status

from config.settings import settings
from src.api.schemas.powerbi_tool_schemas import (
    CloneReportRequest,
    CloneReportResponse,
    ExportReportPageRequest,
    ExportReportPageResponse,
    PowerBIDatasetsResponse,
    PowerBIReportsResponse,
    PowerBIWorkspacesResponse,
)
from src.teams.graph_client import MicrosoftGraphClient

router = APIRouter(prefix='/api/tools/powerbi', tags=['Power BI Tool'])


def _configured_workspace_ids() -> list[str]:
    ids = [
        str(item).strip()
        for item in settings.powerbi_static_workspace_ids_list
        if str(item).strip()
    ]
    default_workspace = str(settings.powerbi_static_default_workspace_id or '').strip()
    if default_workspace and default_workspace not in ids:
        ids.insert(0, default_workspace)

    deduped: list[str] = []
    for workspace_id in ids:
        if workspace_id not in deduped:
            deduped.append(workspace_id)
    return deduped


def _ensure_enabled() -> None:
    if not settings.powerbi_tool_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail='Power BI tool API is disabled. Set POWERBI_TOOL_ENABLED=true.',
        )


def _check_tool_auth(x_powerbi_tool_secret: str | None) -> None:
    expected = settings.powerbi_tool_shared_secret or settings.teams_bridge_shared_secret
    if expected and x_powerbi_tool_secret != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail='Invalid Power BI tool secret.',
        )


def _resolve_workspace_id(workspace_id: str) -> str:
    value = str(workspace_id or '').strip()
    if value.lower() == 'default':
        default_workspace = str(settings.powerbi_static_default_workspace_id or '').strip()
        if default_workspace:
            return default_workspace
        configured = _configured_workspace_ids()
        if configured:
            return configured[0]
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='No default workspace is configured.',
        )
    return value


def _require_allowed_workspace(workspace_id: str) -> str:
    resolved_workspace_id = _resolve_workspace_id(workspace_id)
    if resolved_workspace_id.lower() == 'me':
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Workspace id 'me' (My Workspace) is not supported in static app-identity mode. "
                'Use a dedicated Fabric workspace GUID and add the service principal to that workspace.'
            ),
        )
    configured_ids = _configured_workspace_ids()
    if not configured_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='No static workspace IDs configured. Set POWERBI_STATIC_WORKSPACE_IDS.',
        )
    if resolved_workspace_id not in configured_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='Workspace is not in the configured static allow-list.',
        )
    return resolved_workspace_id


@lru_cache(maxsize=1)
def _get_graph_client() -> MicrosoftGraphClient:
    return MicrosoftGraphClient(
        client_id=settings.teams_app_client_id or '',
        client_secret=settings.teams_app_client_secret or '',
        tenant_id=settings.teams_app_tenant_id or '',
    )


@router.get('/workspaces', response_model=PowerBIWorkspacesResponse)
async def list_static_workspaces(
    x_powerbi_tool_secret: str | None = Header(default=None),
):
    _ensure_enabled()
    _check_tool_auth(x_powerbi_tool_secret)
    configured_ids = _configured_workspace_ids()
    if not configured_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='No static workspace IDs configured. Set POWERBI_STATIC_WORKSPACE_IDS.',
        )

    graph_client = _get_graph_client()
    discovered, error = graph_client.list_fabric_workspaces(limit=max(50, len(configured_ids) + 10))
    by_id = {
        str(item.get('id') or '').strip(): item
        for item in discovered
        if isinstance(item, dict)
    }

    accessible_workspaces: list[dict[str, str]] = []
    missing_workspace_ids: list[str] = []
    for workspace_id in configured_ids:
        entry = by_id.get(workspace_id)
        if entry:
            accessible_workspaces.append(
                {
                    'id': workspace_id,
                    'name': str(entry.get('name') or workspace_id),
                }
            )
        else:
            missing_workspace_ids.append(workspace_id)

    return PowerBIWorkspacesResponse(
        configured_workspace_ids=configured_ids,
        accessible_workspaces=accessible_workspaces,
        missing_workspace_ids=missing_workspace_ids,
        error=error,
    )


@router.get('/workspaces/{workspace_id}/reports', response_model=PowerBIReportsResponse)
async def list_workspace_reports(
    workspace_id: str,
    x_powerbi_tool_secret: str | None = Header(default=None),
):
    _ensure_enabled()
    _check_tool_auth(x_powerbi_tool_secret)
    resolved_workspace_id = _require_allowed_workspace(workspace_id)

    reports, error = _get_graph_client().list_powerbi_reports(resolved_workspace_id)
    if error:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error,
        )
    return PowerBIReportsResponse(workspace_id=resolved_workspace_id, reports=reports)


@router.get('/workspaces/{workspace_id}/datasets', response_model=PowerBIDatasetsResponse)
async def list_workspace_datasets(
    workspace_id: str,
    x_powerbi_tool_secret: str | None = Header(default=None),
):
    _ensure_enabled()
    _check_tool_auth(x_powerbi_tool_secret)
    resolved_workspace_id = _require_allowed_workspace(workspace_id)

    datasets, error = _get_graph_client().list_powerbi_datasets(resolved_workspace_id)
    if error:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error,
        )
    return PowerBIDatasetsResponse(workspace_id=resolved_workspace_id, datasets=datasets)


@router.post(
    '/workspaces/{workspace_id}/reports/{report_id}/clone',
    response_model=CloneReportResponse,
)
async def clone_workspace_report(
    workspace_id: str,
    report_id: str,
    request: CloneReportRequest,
    x_powerbi_tool_secret: str | None = Header(default=None),
):
    _ensure_enabled()
    _check_tool_auth(x_powerbi_tool_secret)
    source_workspace_id = _require_allowed_workspace(workspace_id)
    target_workspace_id = str(request.target_workspace_id or '').strip()
    resolved_target_workspace_id = ''
    if target_workspace_id:
        resolved_target_workspace_id = _require_allowed_workspace(target_workspace_id)

    cloned, error = _get_graph_client().clone_powerbi_report(
        workspace_id=source_workspace_id,
        report_id=report_id,
        target_name=request.target_name,
        target_workspace_id=resolved_target_workspace_id,
        target_model_id=request.target_model_id,
    )
    if error:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error,
        )

    return CloneReportResponse(
        source_workspace_id=source_workspace_id,
        source_report_id=report_id,
        cloned_report=cloned,
    )


@router.post(
    '/workspaces/{workspace_id}/reports/{report_id}/export-page',
    response_model=ExportReportPageResponse,
)
async def export_report_page_png(
    workspace_id: str,
    report_id: str,
    request: ExportReportPageRequest,
    x_powerbi_tool_secret: str | None = Header(default=None),
):
    _ensure_enabled()
    _check_tool_auth(x_powerbi_tool_secret)
    resolved_workspace_id = _require_allowed_workspace(workspace_id)

    image_bytes = _get_graph_client().export_report_page(
        workspace_id=resolved_workspace_id,
        report_id=report_id,
        page_name=request.page_name,
    )
    if not image_bytes:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail='Power BI export did not return image content.',
        )

    image_base64 = base64.b64encode(image_bytes).decode('ascii')
    return ExportReportPageResponse(
        workspace_id=resolved_workspace_id,
        report_id=report_id,
        page_name=request.page_name,
        image_base64=image_base64,
    )


@router.get('/health')
async def powerbi_tool_health(
    x_powerbi_tool_secret: str | None = Header(default=None),
) -> dict[str, Any]:
    _ensure_enabled()
    _check_tool_auth(x_powerbi_tool_secret)
    configured_ids = _configured_workspace_ids()
    return {
        'enabled': True,
        'static_workspace_mode': True,
        'configured_workspace_count': len(configured_ids),
        'default_workspace_id': str(settings.powerbi_static_default_workspace_id or '').strip(),
    }
