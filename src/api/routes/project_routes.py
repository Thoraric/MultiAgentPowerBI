import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import List

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse

from src.api.schemas.pbip_schemas import (
    ManagedProjectSchema,
    ProjectAnalyzeRequest,
    ProjectContextRequest,
    ProjectModificationRequest,
    ProjectModificationResponse,
    ProjectQueryRequest,
    ProjectQueryResponse,
    ProjectRegistrationRequest,
    ProjectVersionSchema,
)
from src.project_store import get_managed_project_service

router = APIRouter(prefix='/api/projects', tags=['Managed Projects'])


@router.get('', response_model=List[ManagedProjectSchema])
async def list_projects():
    service = get_managed_project_service()
    return [ManagedProjectSchema(**project) for project in service.list_projects()]


@router.post('/register', response_model=ManagedProjectSchema)
async def register_project(request: ProjectRegistrationRequest):
    try:
        service = get_managed_project_service()
        record = service.register_project(
            project_id=request.project_id,
            source_path=request.source_path,
            display_name=request.display_name,
            context_file_path=request.context_file_path,
            commit_message=request.commit_message,
        )
        return ManagedProjectSchema(**record)
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post('/register-upload', response_model=ManagedProjectSchema)
async def register_project_upload(
    project_id: str = Form(...),
    pbip_archive: UploadFile = File(...),
    display_name: str | None = Form(default=None),
    commit_message: str | None = Form(default=None),
    context_file: UploadFile | None = File(default=None),
):
    if not pbip_archive.filename or not pbip_archive.filename.lower().endswith('.zip'):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='Upload the Power BI project as a .zip archive.',
        )

    workspace = Path(tempfile.mkdtemp(prefix='pbip-upload-'))
    try:
        archive_path = workspace / pbip_archive.filename
        with archive_path.open('wb') as handle:
            shutil.copyfileobj(pbip_archive.file, handle)

        extracted_root = workspace / 'project'
        extracted_root.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive_path, 'r') as archive:
            _extract_archive_with_normalized_paths(archive, extracted_root)

        source_path = _pick_project_root(extracted_root)
        context_path = None
        if context_file is not None and context_file.filename:
            context_path = workspace / context_file.filename
            with context_path.open('wb') as handle:
                shutil.copyfileobj(context_file.file, handle)

        service = get_managed_project_service()
        record = service.register_project(
            project_id=project_id,
            source_path=str(source_path),
            display_name=display_name,
            context_file_path=str(context_path) if context_path else None,
            commit_message=commit_message,
        )
        return ManagedProjectSchema(**record)
    except zipfile.BadZipFile as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='The uploaded PBIP archive is not a valid zip file.',
        ) from exc
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    finally:
        try:
            pbip_archive.file.close()
        except Exception:
            pass
        if context_file is not None:
            try:
                context_file.file.close()
            except Exception:
                pass
        shutil.rmtree(workspace, ignore_errors=True)


@router.get('/{project_id}', response_model=ManagedProjectSchema)
async def get_project(project_id: str):
    try:
        service = get_managed_project_service()
        return ManagedProjectSchema(**service.get_project(project_id))
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@router.post('/{project_id}/context', response_model=ManagedProjectSchema)
async def attach_context(project_id: str, request: ProjectContextRequest):
    try:
        service = get_managed_project_service()
        return ManagedProjectSchema(**service.attach_context_file(project_id, request.context_file_path))
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post('/{project_id}/context-upload', response_model=ManagedProjectSchema)
async def upload_context(project_id: str, context_file: UploadFile = File(...)):
    if not context_file.filename:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='Choose a context file to upload.',
        )

    workspace = Path(tempfile.mkdtemp(prefix='context-upload-'))
    try:
        context_path = workspace / context_file.filename
        with context_path.open('wb') as handle:
            shutil.copyfileobj(context_file.file, handle)

        service = get_managed_project_service()
        record = service.attach_context_file(project_id, str(context_path))
        return ManagedProjectSchema(**record)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    finally:
        try:
            context_file.file.close()
        except Exception:
            pass
        shutil.rmtree(workspace, ignore_errors=True)


@router.get('/{project_id}/versions', response_model=List[ProjectVersionSchema])
async def list_versions(project_id: str):
    try:
        service = get_managed_project_service()
        return [ProjectVersionSchema(**version) for version in service.list_versions(project_id)]
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@router.get('/{project_id}/download')
async def download_project(project_id: str, background_tasks: BackgroundTasks):
    try:
        service = get_managed_project_service()
        record = service.get_project(project_id)
        managed_path = Path(record['managed_path'])
        if not managed_path.exists():
            raise FileNotFoundError(f'Managed project not found for {project_id}')

        bundle_dir = Path(tempfile.mkdtemp(prefix='pbip-download-'))
        bundle_base = bundle_dir / f'{project_id}-managed'
        archive_path = shutil.make_archive(str(bundle_base), 'zip', managed_path)
        filename = Path(archive_path).name
        background_tasks.add_task(shutil.rmtree, bundle_dir, True)
        return FileResponse(
            archive_path,
            media_type='application/zip',
            filename=filename,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post('/{project_id}/query', response_model=ProjectQueryResponse)
async def query_project(project_id: str, request: ProjectQueryRequest):
    try:
        service = get_managed_project_service()
        return ProjectQueryResponse(
            **service.query_project(
                project_id,
                request.question,
                conversation_scope=request.conversation_scope,
            )
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post('/{project_id}/analyze')
async def analyze_project(project_id: str, request: ProjectAnalyzeRequest):
    try:
        service = get_managed_project_service()
        return service.analyze_project(
            project_id,
            request.focus,
            conversation_scope=request.conversation_scope,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.get('/{project_id}/mcp/capabilities')
async def get_mcp_capabilities(project_id: str):
    try:
        service = get_managed_project_service()
        return await service.get_mcp_capabilities(project_id)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


def _pick_project_root(extracted_root: Path) -> Path:
    manifests = list(extracted_root.rglob('*.pbip'))
    if manifests:
        return manifests[0].parent
    return extracted_root


def _extract_archive_with_normalized_paths(archive: zipfile.ZipFile, destination: Path) -> None:
    for info in archive.infolist():
        normalized_name = info.filename.replace('\\', '/').lstrip('/')
        if not normalized_name:
            continue

        target = (destination / normalized_name).resolve()
        if not str(target).startswith(str(destination.resolve())):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail='The uploaded archive contains an invalid path.',
            )

        if info.is_dir() or normalized_name.endswith('/'):
            target.mkdir(parents=True, exist_ok=True)
            continue

        target.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(info, 'r') as source, target.open('wb') as handle:
            shutil.copyfileobj(source, handle)


@router.post('/{project_id}/modify', response_model=ProjectModificationResponse)
async def modify_project(project_id: str, request: ProjectModificationRequest):
    try:
        service = get_managed_project_service()
        result = await service.modify_project_with_mcp(
            project_id=project_id,
            instruction=request.instruction,
            commit_message=request.commit_message,
            max_steps=request.max_steps,
        )
        return ProjectModificationResponse(**result)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        detail = str(exc).strip() or 'Modification failed. Check the local MCP configuration and try again.'
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)
