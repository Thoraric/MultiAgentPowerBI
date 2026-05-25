'''
This is not used anymore as foundry has persistent memory. This is Legacy
'''

from __future__ import annotations
import json
from datetime import datetime
from pathlib import Path
from threading import Lock

from config.settings import settings
from src.company_assistant.models import DataUploadRecord, RunRecord


class PersistentAssistantStateStore:
    def __init__(self, storage_path: str | None = None) -> None:
        self._run_lock = Lock()
        self._upload_lock = Lock()
        self._runs: dict[str, RunRecord] = {}
        self._uploads: dict[str, DataUploadRecord] = {}
        self._storage_path = Path(storage_path or settings.company_assistant_state_store_path)
        self._storage_path.parent.mkdir(parents=True, exist_ok=True)
        self._load()

    def save_run(self, run: RunRecord) -> None:
        with self._run_lock:
            self._runs[run.run_id] = run
            self._flush()

    def get_run(self, run_id: str) -> RunRecord | None:
        with self._run_lock:
            return self._runs.get(run_id)

    def save_upload(self, upload: DataUploadRecord) -> None:
        with self._upload_lock:
            self._uploads[upload.upload_id] = upload
            self._flush()

    def _load(self) -> None:
        if not self._storage_path.exists():
            return

        payload = json.loads(self._storage_path.read_text(encoding='utf-8'))
        runs_payload = payload.get('runs', {})
        uploads_payload = payload.get('uploads', {})

        for run_id, run_data in runs_payload.items():
            self._runs[run_id] = self._run_from_dict(run_data)
        for upload_id, upload_data in uploads_payload.items():
            self._uploads[upload_id] = self._upload_from_dict(upload_data)

    def _flush(self) -> None:
        payload = {
            'runs': {run_id: self._run_to_dict(run) for run_id, run in self._runs.items()},
            'uploads': {
                upload_id: self._upload_to_dict(upload)
                for upload_id, upload in self._uploads.items()
            },
        }
        self._storage_path.write_text(json.dumps(payload, indent=2), encoding='utf-8')

    def _run_to_dict(self, run: RunRecord) -> dict:
        return {
            'run_id': run.run_id,
            'request_id': run.request_id,
            'project_id': run.project_id,
            'mode': run.mode,
            'request_text': run.request_text,
            'target_environment': run.target_environment,
            'status': run.status,
            'risk_level': run.risk_level,
            'requires_approval': run.requires_approval,
            'selected_workflow': run.selected_workflow,
            'summary': run.summary,
            'artifacts': run.artifacts,
            'created_at_utc': run.created_at_utc.isoformat(),
            'approved_by': run.approved_by,
            'approval_reason': run.approval_reason,
        }

    def _upload_to_dict(self, upload: DataUploadRecord) -> dict:
        return {
            'upload_id': upload.upload_id,
            'ingestion_batch_id': upload.ingestion_batch_id,
            'project_id': upload.project_id,
            'source_file_name': upload.source_file_name,
            'source_file_hash': upload.source_file_hash,
            'replace_strategy': upload.replace_strategy,
            'dataset_key': upload.dataset_key,
            'status': upload.status,
            'uploaded_at_utc': upload.uploaded_at_utc.isoformat(),
        }

    def _run_from_dict(self, payload: dict) -> RunRecord:
        return RunRecord(
            run_id=payload['run_id'],
            request_id=payload['request_id'],
            project_id=payload['project_id'],
            mode=payload['mode'],
            request_text=payload['request_text'],
            target_environment=payload['target_environment'],
            status=payload['status'],
            risk_level=payload['risk_level'],
            requires_approval=bool(payload['requires_approval']),
            selected_workflow=payload['selected_workflow'],
            summary=payload.get('summary', ''),
            artifacts=list(payload.get('artifacts', [])),
            created_at_utc=self._parse_datetime(payload.get('created_at_utc')),
            approved_by=payload.get('approved_by'),
            approval_reason=payload.get('approval_reason'),
        )

    def _upload_from_dict(self, payload: dict) -> DataUploadRecord:
        return DataUploadRecord(
            upload_id=payload['upload_id'],
            ingestion_batch_id=payload['ingestion_batch_id'],
            project_id=payload['project_id'],
            source_file_name=payload['source_file_name'],
            source_file_hash=payload['source_file_hash'],
            replace_strategy=payload['replace_strategy'],
            dataset_key=payload['dataset_key'],
            status=payload.get('status', 'queued'),
            uploaded_at_utc=self._parse_datetime(payload.get('uploaded_at_utc')),
        )

    def _parse_datetime(self, value: str | None) -> datetime:
        if not value:
            return datetime.utcnow()
        return datetime.fromisoformat(value)


_state_store: PersistentAssistantStateStore | None = None


def get_assistant_state_store() -> PersistentAssistantStateStore:
    global _state_store
    if _state_store is None:
        _state_store = PersistentAssistantStateStore()
    return _state_store
