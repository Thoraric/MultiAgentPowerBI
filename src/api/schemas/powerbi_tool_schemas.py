from typing import Any, List, Optional

from pydantic import BaseModel, Field


class PowerBIWorkspaceSummary(BaseModel):
    id: str
    name: str


class PowerBIWorkspacesResponse(BaseModel):
    static_mode: bool = True
    configured_workspace_ids: List[str] = Field(default_factory=list)
    accessible_workspaces: List[PowerBIWorkspaceSummary] = Field(default_factory=list)
    missing_workspace_ids: List[str] = Field(default_factory=list)
    error: Optional[str] = None


class PowerBIReportSummary(BaseModel):
    id: str
    name: str
    webUrl: str = ''
    datasetId: str = ''


class PowerBIReportsResponse(BaseModel):
    workspace_id: str
    reports: List[PowerBIReportSummary] = Field(default_factory=list)


class PowerBIDatasetSummary(BaseModel):
    id: str
    name: str
    configuredBy: str = ''
    isRefreshable: bool = False


class PowerBIDatasetsResponse(BaseModel):
    workspace_id: str
    datasets: List[PowerBIDatasetSummary] = Field(default_factory=list)


class CloneReportRequest(BaseModel):
    target_name: str = Field(..., min_length=1)
    target_workspace_id: str = ''
    target_model_id: str = ''


class CloneReportResponse(BaseModel):
    source_workspace_id: str
    source_report_id: str
    cloned_report: dict[str, Any]


class ExportReportPageRequest(BaseModel):
    page_name: str = ''


class ExportReportPageResponse(BaseModel):
    workspace_id: str
    report_id: str
    page_name: str = ''
    mime_type: str = 'image/png'
    image_base64: str
