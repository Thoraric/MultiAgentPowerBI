from pathlib import Path
import shutil
import tempfile

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status

from src.api.schemas.company_assistant_schemas import (
    DataUploadResponse,
    GuidelineQueryRequest,
    GuidelineQueryResponse,
    ProjectSkillSummaryResponse,
    RunApprovalRequest,
    RunApprovalResponse,
    RunExecuteResponse,
    RequestSubmission,
    RequestSubmissionResponse,
    RunStatusResponse,
)
from src.company_assistant import get_company_assistant_service

router = APIRouter(prefix='/api/v1', tags=['Company Assistant'])


@router.post('/requests', response_model=RequestSubmissionResponse)
async def submit_request(request: RequestSubmission):
    service = get_company_assistant_service()
    run = service.submit_request(
        project_id=request.project_id,
        mode=request.mode,
        request_text=request.request_text,
        require_approval=request.require_approval,
        target_environment=request.target_environment,
        conversation_scope=request.conversation_scope,
    )

    return RequestSubmissionResponse(
        request_id=run.request_id,
        run_id=run.run_id,
        status=run.status,
        risk_level=run.risk_level,
        selected_workflow=run.selected_workflow,
    )


@router.get('/runs/{run_id}', response_model=RunStatusResponse)
async def get_run_status(run_id: str):
    service = get_company_assistant_service()
    run = service.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Run not found.')
    return RunStatusResponse(**run.as_dict())


@router.post('/runs/{run_id}/approve', response_model=RunApprovalResponse)
async def approve_run(run_id: str, request: RunApprovalRequest):
    service = get_company_assistant_service()
    run = service.approve_run(run_id, request.approved_by, request.reason)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Run not found.')
    return RunApprovalResponse(
        run_id=run.run_id,
        status=run.status,
        approved_by=request.approved_by,
        reason=request.reason,
    )


@router.post('/runs/{run_id}/execute', response_model=RunExecuteResponse)
async def execute_run(run_id: str):
    service = get_company_assistant_service()
    run = service.execute_run(run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Run not found.')
    if run.requires_approval:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail='Run requires approval before execution.',
        )
    return RunExecuteResponse(run_id=run.run_id, status=run.status, summary=run.summary)


@router.post('/projects/{project_id}/data-uploads', response_model=DataUploadResponse)
async def upload_project_data(
    project_id: str,
    file: UploadFile = File(...),
    replace_strategy: str = Form('incremental'),
    dataset_key: str = Form('default'),
):
    if replace_strategy not in {'incremental', 'replace'}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='replace_strategy must be either incremental or replace.',
        )

    if not file.filename:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='File name is required.')

    if not file.filename.lower().endswith(('.xlsx', '.xls')):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='Only Excel files are accepted for database ingestion.',
        )

    workspace = Path(tempfile.mkdtemp(prefix='coassist-ingest-'))
    file_path = workspace / file.filename

    try:
        with file_path.open('wb') as handle:
            shutil.copyfileobj(file.file, handle)

        service = get_company_assistant_service()
        record = service.queue_data_upload(
            project_id=project_id,
            source_file_name=file.filename,
            replace_strategy=replace_strategy,
            dataset_key=dataset_key,
            file_path=file_path,
        )
        return DataUploadResponse(**record.as_dict())
    finally:
        try:
            file.file.close()
        except Exception:
            pass
        shutil.rmtree(workspace, ignore_errors=True)


@router.get('/projects/{project_id}/skills', response_model=ProjectSkillSummaryResponse)
async def list_project_skills(project_id: str):
    service = get_company_assistant_service()
    result = service.list_project_skills(project_id)
    return ProjectSkillSummaryResponse(project_id=project_id, **result)


@router.post('/projects/{project_id}/guidelines/query', response_model=GuidelineQueryResponse)
async def query_guidelines(project_id: str, request: GuidelineQueryRequest):
    service = get_company_assistant_service()
    result = service.query_guidelines(request.query, corpus_path=request.corpus_path)
    return GuidelineQueryResponse(**result)
