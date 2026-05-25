from fastapi import APIRouter, HTTPException, Request, status

from config.settings import settings
from src.api.schemas.pbip_schemas import (
    AIAnalysisRequest,
    GenerateMeasureRequest,
    ProjectModificationRequest,
    ProjectQueryRequest,
)
from src.azure_ai.foundry.foundry_client import FoundryClient
from src.pbip_editor.parsers.pbip_parser import PBIPParser
from src.project_store import get_managed_project_service

router = APIRouter(prefix='/api/ai', tags=['AI Operations'])
parser = PBIPParser()


@router.post('/analyze')
async def analyze_pbip(request: AIAnalysisRequest):
    try:
        if request.project_id:
            service = get_managed_project_service()
            return service.analyze_project(
                request.project_id,
                request.analysis_type,
                conversation_scope=request.conversation_scope,
            )
        if not request.project_path:
            raise ValueError('Provide either project_id or project_path.')
        pbip_project = parser.parse(request.project_path)
        foundry_client = FoundryClient()
        return foundry_client.analyze_pbip(pbip_project)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except FileNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f'Project not found: {request.project_path}')
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


@router.post('/generate-measure')
async def generate_measure(request: GenerateMeasureRequest):
    try:
        if request.project_id:
            service = get_managed_project_service()
            return service.generate_measure(
                request.project_id,
                request.table_name,
                request.requirement,
                conversation_scope=request.conversation_scope,
            )
        if not request.project_path:
            raise ValueError('Provide either project_id or project_path.')
        pbip_project = parser.parse(request.project_path)
        foundry_client = FoundryClient()
        return foundry_client.generate_measure(
            foundry_client._project_to_summary(pbip_project),
            request.table_name,
            request.requirement,
        )
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except FileNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f'Project not found: {request.project_path}')
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


@router.post('/projects/{project_id}/query')
async def query_project(project_id: str, request: ProjectQueryRequest):
    try:
        service = get_managed_project_service()
        return service.query_project(
            project_id,
            request.question,
            conversation_scope=request.conversation_scope,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post('/projects/{project_id}/modify')
async def modify_project(project_id: str, request: ProjectModificationRequest, http_request: Request):
    try:
        expected_worker_key = settings.powerbi_mcp_worker_api_key
        if expected_worker_key:
            supplied_worker_key = http_request.headers.get('x-coassist-worker-key', '')
            if supplied_worker_key != expected_worker_key:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail='Missing or invalid cloud worker API key.',
                )

        service = get_managed_project_service()
        try:
            hop_count = int(http_request.headers.get('x-coassist-mcp-hop', '0'))
        except ValueError:
            hop_count = 0
        return await service.modify_project_with_mcp(
            project_id=project_id,
            instruction=request.instruction,
            commit_message=request.commit_message,
            max_steps=request.max_steps,
            hop_count=hop_count,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post('/projects/{project_id}/evaluate-quality')
async def evaluate_quality(project_id: str, conversation_scope: str | None = None):
    try:
        service = get_managed_project_service()
        return service.evaluate_project_quality(project_id, conversation_scope=conversation_scope)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post('/projects/{project_id}/optimize')
async def optimize_project(project_id: str, conversation_scope: str | None = None):
    try:
        service = get_managed_project_service()
        return service.optimize_project(project_id, conversation_scope=conversation_scope)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
