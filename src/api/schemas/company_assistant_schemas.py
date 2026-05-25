from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


RunMode = Literal['analyze', 'propose', 'execute']
RunStatus = Literal[
    'accepted',
    'in_progress',
    'blocked_for_approval',
    'approved',
    'completed',
    'failed',
]


class RequestSubmission(BaseModel):
    project_id: str = Field(..., min_length=1)
    mode: RunMode = 'analyze'
    request_text: str = Field(..., min_length=3)
    require_approval: bool = True
    target_environment: Literal['dev', 'test', 'prod'] = 'dev'
    conversation_scope: Optional[str] = None


class RequestSubmissionResponse(BaseModel):
    request_id: str
    run_id: str
    status: RunStatus
    risk_level: Literal['low', 'medium', 'high']
    selected_workflow: str


class RunStatusResponse(BaseModel):
    run_id: str
    request_id: str
    project_id: str
    mode: RunMode
    status: RunStatus
    risk_level: Literal['low', 'medium', 'high']
    requires_approval: bool
    selected_workflow: str
    summary: str
    artifacts: List[Dict[str, Any]] = Field(default_factory=list)
    created_at_utc: datetime


class DataUploadResponse(BaseModel):
    upload_id: str
    ingestion_batch_id: str
    project_id: str
    status: Literal['queued', 'processing', 'completed', 'failed']
    source_file_name: str
    uploaded_at_utc: datetime
    replace_strategy: Literal['incremental', 'replace']
    dataset_key: str
    metadata: Optional[Dict[str, Any]] = None


class RunApprovalRequest(BaseModel):
    approved_by: str = Field(..., min_length=3)
    reason: Optional[str] = None


class RunApprovalResponse(BaseModel):
    run_id: str
    status: RunStatus
    approved_by: str
    reason: Optional[str] = None


class RunExecuteResponse(BaseModel):
    run_id: str
    status: RunStatus
    summary: str


class ProjectSkillSummaryResponse(BaseModel):
    project_id: str
    skill_files: List[str]
    recent_lessons: List[str]


class GuidelineQueryRequest(BaseModel):
    query: str = Field(..., min_length=3)
    corpus_path: Optional[str] = None


class GuidelineQueryResponse(BaseModel):
    corpus_path: str
    matches: List[Dict[str, Any]] = Field(default_factory=list)
    note: str
