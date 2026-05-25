'''
RunRecord — the central object that represents one orchestrator run end-to-end. 
Holds run_id, mode, status, risk_level, agent outputs, governance verdict, etc.

Type aliases — RunMode (analyze/propose/execute), RunStatus (accepted/approved/completed/...), 
RiskLevel (low/medium/high).
DataUploadRecord — tracks files the user uploaded for a project.

"This is the "shared vocabulary" the rest of the package agrees on."
'''

from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

RunMode = Literal['analyze', 'propose', 'execute']
RunStatus = Literal[
    'accepted',
    'in_progress',
    'blocked_for_approval',
    'approved',
    'completed',
    'failed',
]
RiskLevel = Literal['low', 'medium', 'high']


@dataclass(slots=True)
class RunRecord:
    run_id: str
    request_id: str
    project_id: str
    mode: RunMode
    request_text: str
    target_environment: Literal['dev', 'test', 'prod']
    status: RunStatus
    risk_level: RiskLevel
    requires_approval: bool
    selected_workflow: str
    summary: str
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    created_at_utc: datetime = field(default_factory=lambda: datetime.now(tz=timezone.utc))
    approved_by: str | None = None
    approval_reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            'run_id': self.run_id,
            'request_id': self.request_id,
            'project_id': self.project_id,
            'mode': self.mode,
            'status': self.status,
            'risk_level': self.risk_level,
            'requires_approval': self.requires_approval,
            'selected_workflow': self.selected_workflow,
            'summary': self.summary,
            'artifacts': self.artifacts,
            'created_at_utc': self.created_at_utc,
        }


@dataclass(slots=True)
class DataUploadRecord:
    upload_id: str
    ingestion_batch_id: str
    project_id: str
    source_file_name: str
    source_file_hash: str
    replace_strategy: Literal['incremental', 'replace']
    dataset_key: str
    status: Literal['queued', 'processing', 'completed', 'failed'] = 'queued'
    uploaded_at_utc: datetime = field(default_factory=lambda: datetime.now(tz=timezone.utc))

    def as_dict(self) -> dict[str, Any]:
        return {
            'upload_id': self.upload_id,
            'ingestion_batch_id': self.ingestion_batch_id,
            'project_id': self.project_id,
            'status': self.status,
            'source_file_name': self.source_file_name,
            'uploaded_at_utc': self.uploaded_at_utc,
            'replace_strategy': self.replace_strategy,
            'dataset_key': self.dataset_key,
            'metadata': {
                'source_file_hash': self.source_file_hash,
                'message': 'Upload accepted and staged for database ingestion.',
            },
        }
