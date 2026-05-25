import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from config.settings import settings
from src.api.routes import (
    ai_routes,
    company_assistant_routes,
    pbip_routes,
    powerbi_tool_routes,
    project_routes,
    system_routes,
    teams_routes,
)

logging.basicConfig(level=settings.log_level)
logger = logging.getLogger(__name__)

app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description='REST API for Azure AI Foundry PBIP Editor',
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=['*'],
    allow_credentials=True,
    allow_methods=['*'],
    allow_headers=['*'],
)


app.include_router(pbip_routes.router)
app.include_router(project_routes.router)
app.include_router(ai_routes.router)
app.include_router(system_routes.router)
app.include_router(company_assistant_routes.router)
app.include_router(teams_routes.router)
app.include_router(powerbi_tool_routes.router)



@app.get('/health')
async def health_check():
    return {
        'status': 'healthy',
        'app_name': settings.app_name,
        'version': settings.app_version,
    }


@app.get('/')
async def root():
    return {
        'name': settings.app_name,
        'version': settings.app_version,
        'description': 'CoAssist Work API — Teams bot + REST API for Power BI orchestration',
        'docs_url': '/docs',
        'openapi_url': '/openapi.json',
        'company_assistant_api_base': '/api/v1',
    }


@app.get('/api/meta')
async def api_meta():
    return {
        'name': settings.app_name,
        'version': settings.app_version,
        'description': 'CoAssist Work API — Teams bot + REST API for Power BI orchestration',
        'docs_url': '/docs',
        'openapi_url': '/openapi.json',
        'company_assistant_api_base': '/api/v1',
    }


@app.exception_handler(Exception)
async def general_exception_handler(request, exc):
    logger.error('Unhandled exception: %s', exc, exc_info=True)
    return JSONResponse(status_code=500, content={'detail': 'Internal server error'})


if __name__ == '__main__':
    import uvicorn

    uvicorn.run(
        'src.api.main:app',
        host=settings.api_host,
        port=settings.api_port,
        reload=settings.api_reload,
    )
