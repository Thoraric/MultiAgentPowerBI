from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class DataSourceSchema(BaseModel):
    name: str
    type: str
    connection_string: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class MeasureSchema(BaseModel):
    name: str
    dax_expression: str
    description: Optional[str] = None
    format_string: Optional[str] = None


class TableSchema(BaseModel):
    name: str
    source: str
    columns: List[str] = Field(default_factory=list)
    measures: List[MeasureSchema] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class RelationshipSchema(BaseModel):
    name: str
    from_table: str
    from_column: str
    to_table: str
    to_column: str
    cardinality: str = 'Many-to-One'


class ReportSchema(BaseModel):
    name: str
    pages: List[str] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class PBIPProjectSchema(BaseModel):
    name: str
    path: str
    version: str = '1.0'
    created_date: datetime
    modified_date: datetime
    data_sources: List[DataSourceSchema] = Field(default_factory=list)
    tables: List[TableSchema] = Field(default_factory=list)
    relationships: List[RelationshipSchema] = Field(default_factory=list)
    reports: List[ReportSchema] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class AddMeasureRequest(BaseModel):
    table_name: str
    measure_name: str
    dax_expression: str
    description: Optional[str] = None


class AddTableRequest(BaseModel):
    name: str
    source: str


class AddRelationshipRequest(BaseModel):
    name: str
    from_table: str
    from_column: str
    to_table: str
    to_column: str
    cardinality: str = 'Many-to-One'


class AIAnalysisRequest(BaseModel):
    project_id: Optional[str] = None
    project_path: Optional[str] = None
    analysis_type: str = 'architecture'
    conversation_scope: Optional[str] = None


class GenerateMeasureRequest(BaseModel):
    project_id: Optional[str] = None
    project_path: Optional[str] = None
    table_name: str
    requirement: str = Field(description='Natural language requirement for the measure')
    conversation_scope: Optional[str] = None


class ValidationResponse(BaseModel):
    is_valid: bool
    error_count: int
    warning_count: int
    errors: List[str]
    warnings: List[str]


class ProjectRegistrationRequest(BaseModel):
    project_id: str
    source_path: str
    display_name: Optional[str] = None
    context_file_path: Optional[str] = None
    commit_message: Optional[str] = None


class ProjectContextRequest(BaseModel):
    context_file_path: str


class ManagedProjectSchema(BaseModel):
    project_id: str
    display_name: str
    source_path: str
    managed_path: str
    pbip_manifest_path: Optional[str] = None
    latest_commit: Optional[str] = None
    created_at: str
    updated_at: str
    summary: Dict[str, Any] = Field(default_factory=dict)
    context: Optional[Dict[str, Any]] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class ProjectVersionSchema(BaseModel):
    commit: str
    committed_at: str
    message: str


class ProjectQueryRequest(BaseModel):
    question: str
    conversation_scope: Optional[str] = None


class ProjectAnalyzeRequest(BaseModel):
    focus: str = 'architecture'
    conversation_scope: Optional[str] = None


class ProjectModificationRequest(BaseModel):
    instruction: str
    commit_message: Optional[str] = None
    max_steps: int = 8


class ProjectQueryResponse(BaseModel):
    answer: str
    citations: List[Dict[str, Any]] = Field(default_factory=list)
    applied_lessons: List[str] = Field(default_factory=list)
    applied_lessons_count: int = 0
    foundry_session: Optional[Dict[str, Any]] = None
    commit: Optional[str] = None


class ProjectModificationResponse(BaseModel):
    project_id: str
    status: str
    changed: bool
    commit: Optional[str] = None
    summary: str
    tool_trace: List[Dict[str, Any]] = Field(default_factory=list)
    remaining_risks: List[str] = Field(default_factory=list)
    updated_project: Dict[str, Any] = Field(default_factory=dict)


class BackupResponse(BaseModel):
    success: bool
    message: str
    blob_name: Optional[str] = None
    backup_url: Optional[str] = None
