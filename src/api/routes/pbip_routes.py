from fastapi import APIRouter, HTTPException, status
from typing import List

from config.settings import settings
from src.api.schemas.pbip_schemas import (
    AddMeasureRequest,
    AddRelationshipRequest,
    AddTableRequest,
    PBIPProjectSchema,
    ValidationResponse,
)
from src.pbip_editor.editors.pbip_editor import RelationshipEditor, ReportEditor, TableEditor
from src.pbip_editor.parsers.pbip_parser import PBIPParser
from src.pbip_editor.validators.pbip_validator import PBIPValidator

router = APIRouter(prefix='/api/pbip', tags=['PBIP Operations'])
parser = PBIPParser()


@router.get('/projects', response_model=List[str])
async def list_projects():
    try:
        return [settings.pbip_path]
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


@router.get('/projects/{project_path:path}', response_model=PBIPProjectSchema)
async def get_project(project_path: str):
    try:
        pbip_project = parser.parse(project_path)
        return PBIPProjectSchema(**parser.to_dict(pbip_project))
    except FileNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f'Project not found: {project_path}',
        )
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


@router.post('/projects/{project_path:path}/validate', response_model=ValidationResponse)
async def validate_project(project_path: str):
    try:
        pbip_project = parser.parse(project_path)
        validator = PBIPValidator(pbip_project)
        validator.validate()
        report = validator.get_report()
        return ValidationResponse(
            is_valid=report['is_valid'],
            error_count=report['error_count'],
            warning_count=report['warning_count'],
            errors=report['errors'],
            warnings=report['warnings'],
        )
    except FileNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f'Project not found: {project_path}',
        )
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


@router.post('/projects/{project_path:path}/measures')
async def add_measure(project_path: str, request: AddMeasureRequest):
    try:
        pbip_project = parser.parse(project_path)
        editor = ReportEditor(pbip_project)
        editor.add_measure(request.table_name, request.measure_name, request.dax_expression)
        return {
            'success': True,
            'message': f'Measure {request.measure_name} added to {request.table_name}',
        }
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


@router.post('/projects/{project_path:path}/tables')
async def add_table(project_path: str, request: AddTableRequest):
    try:
        pbip_project = parser.parse(project_path)
        editor = TableEditor(pbip_project)
        editor.add_table(request.name, request.source)
        return {'success': True, 'message': f'Table {request.name} added'}
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


@router.post('/projects/{project_path:path}/relationships')
async def add_relationship(project_path: str, request: AddRelationshipRequest):
    try:
        pbip_project = parser.parse(project_path)
        editor = RelationshipEditor(pbip_project)
        editor.add_relationship(
            request.name,
            request.from_table,
            request.from_column,
            request.to_table,
            request.to_column,
        )
        return {'success': True, 'message': f'Relationship {request.name} added'}
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))
