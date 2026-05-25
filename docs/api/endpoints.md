# API Endpoints Documentation

> **Current production base URL:** `https://coassist-work-api.<region>.azurecontainerapps.io` (Azure Container Apps). Local dev still uses `http://localhost:8000`.
>
> **Canonical endpoint list is the OpenAPI at `/docs`** — it is generated from the FastAPI routes and always current. This file documents the conceptual groups; exact schemas live in `/openapi.json`.
>
> **Route modules** (under `src/api/routes/`):
> - `teams_routes.py` — `POST /api/teams/foundry/messages` (Bot Framework entry for Teams)
> - `system_routes.py` — `/health`, `/api/system/status`, `/api/system/topology/ui`
> - `pbip_routes.py` — local PBIP file operations
> - `ai_routes.py` — AI analysis / measure generation (direct FoundryClient)
> - `project_routes.py` — managed PBIP project CRUD
> - `company_assistant_routes.py` — orchestrator request/approve/execute
> - `powerbi_tool_routes.py` — static Power BI tool (OpenAPI surface for Foundry)
> - `messages_routes.py` — raw messaging passthrough
> - `ai_foundry_routes.py` — Foundry-specific routes

## Base URL
```
http://localhost:8000              # local dev
https://coassist-work-api.<region>.azurecontainerapps.io   # production
```

## Health & Info Endpoints

### Health Check
```
GET /health
```

Returns system health status.

**Response:**
```json
{
  "status": "healthy",
  "app_name": "Azure AI Foundry PBIP Editor",
  "version": "0.1.0"
}
```

### API Info
```
GET /
```

Returns API information and documentation links.

**Response:**
```json
{
  "name": "Azure AI Foundry PBIP Editor",
  "version": "0.1.0",
  "description": "REST API for Azure AI Foundry PBIP Editor",
  "docs_url": "/docs",
  "openapi_url": "/openapi.json"
}
```

## PBIP Operations

### List Projects
```
GET /api/pbip/projects
```

List available PBIP projects.

**Response:**
```json
[
  "./powerbi",
  "./powerbi/other_project"
]
```

### Get Project Details
```
GET /api/pbip/projects/{project_path}
```

Get detailed information about a PBIP project.

**Parameters:**
- `project_path`: Project path (URL encoded)

**Response:**
```json
{
  "name": "sales_analysis",
  "path": "./powerbi/sales_analysis",
  "version": "1.0",
  "created_date": "2024-01-15T10:00:00",
  "modified_date": "2024-01-15T15:30:00",
  "data_sources": [
    {
      "name": "SalesDB",
      "type": "SQL",
      "connection_string": "..."
    }
  ],
  "tables": [
    {
      "name": "Sales",
      "source": "SalesDB",
      "columns": ["Date", "Amount", "ProductID"],
      "measures": [
        {
          "name": "Total Sales",
          "dax_expression": "SUM([Amount])",
          "format_string": "$#,##0.00"
        }
      ]
    }
  ],
  "relationships": [
    {
      "name": "Sales_Product",
      "from_table": "Sales",
      "from_column": "ProductID",
      "to_table": "Product",
      "to_column": "ID",
      "cardinality": "Many-to-One"
    }
  ]
}
```

### Validate Project
```
POST /api/pbip/projects/{project_path}/validate
```

Validate PBIP project integrity.

**Parameters:**
- `project_path`: Project path (URL encoded)

**Response:**
```json
{
  "is_valid": true,
  "error_count": 0,
  "warning_count": 2,
  "errors": [],
  "warnings": [
    "Table Sales has no description",
    "Measure Total Revenue has no format string"
  ]
}
```

### Add Measure
```
POST /api/pbip/projects/{project_path}/measures
```

Add a new measure to a table.

**Parameters:**
- `project_path`: Project path (URL encoded)

**Request Body:**
```json
{
  "table_name": "Sales",
  "measure_name": "Average Order Value",
  "dax_expression": "AVERAGE([Amount])",
  "description": "Average order value"
}
```

**Response:**
```json
{
  "success": true,
  "message": "Measure Average Order Value added to Sales"
}
```

### Add Table
```
POST /api/pbip/projects/{project_path}/tables
```

Add a new table to the project.

**Request Body:**
```json
{
  "name": "NewTable",
  "source": "DataSourceName"
}
```

**Response:**
```json
{
  "success": true,
  "message": "Table NewTable added"
}
```

### Add Relationship
```
POST /api/pbip/projects/{project_path}/relationships
```

Create a relationship between two tables.

**Request Body:**
```json
{
  "name": "Sales_Customer",
  "from_table": "Sales",
  "from_column": "CustomerID",
  "to_table": "Customer",
  "to_column": "ID",
  "cardinality": "Many-to-One"
}
```

**Response:**
```json
{
  "success": true,
  "message": "Relationship Sales_Customer added"
}
```

## AI Operations

### Analyze Project
```
POST /api/ai/analyze
```

Analyze PBIP project using Azure AI.

**Request Body:**
```json
{
  "project_path": "./powerbi/sales_analysis",
  "analysis_type": "full"
}
```

**Analysis Types:**
- `full`: Complete analysis
- `structural`: Structure only
- `quality`: Quality metrics only

**Response:**
```json
{
  "success": true,
  "analysis": {
    "project_name": "sales_analysis",
    "analysis_type": "structural_analysis",
    "tables_count": 5,
    "measures_count": 12,
    "relationships_count": 4,
    "insights": [
      "Project structure is well-organized",
      "Found 5 tables with clear naming conventions"
    ],
    "recommendations": [
      "Consider adding documentation to tables",
      "Review unused measures"
    ]
  }
}
```

### Generate Measure
```
POST /api/ai/generate-measure
```

Generate DAX measure from natural language requirement.

**Request Body:**
```json
{
  "table_name": "Sales",
  "requirement": "Calculate the total revenue for each product category"
}
```

**Response:**
```json
{
  "success": true,
  "table_name": "Sales",
  "requirement": "Calculate the total revenue for each product category",
  "generated_dax": "SUM([Amount])"
}
```

### Evaluate Quality
```
POST /api/ai/evaluate-quality
```

Evaluate project quality metrics.

**Parameters:**
- `project_path`: Project path

**Response:**
```json
{
  "success": true,
  "quality_report": {
    "project_name": "sales_analysis",
    "quality_score": 0.75,
    "dimensions": {
      "naming_convention": 0.8,
      "documentation": 0.6,
      "structure": 0.85,
      "performance": 0.7
    },
    "issues": [
      {
        "severity": "low",
        "message": "Some measures lack descriptions"
      }
    ],
    "recommendations": [
      "Add descriptions to all measures",
      "Remove unused columns"
    ]
  }
}
```

### Get Optimizations
```
POST /api/ai/optimize
```

Get optimization suggestions.

**Parameters:**
- `project_path`: Project path

**Response:**
```json
{
  "success": true,
  "optimizations": {
    "project_name": "sales_analysis",
    "optimization_suggestions": [
      {
        "type": "relationship",
        "description": "Consider using bridge tables for many-to-many relationships",
        "impact": "improved_performance"
      },
      {
        "type": "calculation",
        "description": "Move calculated columns to measures",
        "impact": "reduced_memory"
      }
    ]
  }
}
```

## Error Responses

### 400 Bad Request
```json
{
  "detail": "Invalid request parameters"
}
```

### 404 Not Found
```json
{
  "detail": "Project not found: ./powerbi/nonexistent"
}
```

### 500 Internal Server Error
```json
{
  "detail": "Internal server error"
}
```

## Authentication

Currently, the API has no authentication. To add authentication, see the middleware section in the codebase.

## Rate Limiting

No rate limiting is currently implemented. Consider adding for production use.

## CORS

CORS is enabled for all origins. Modify in `src/api/main.py` for production.

## Testing Endpoints

Use curl or Postman to test endpoints:

```bash
# Get project info
curl http://localhost:8000/api/pbip/projects

# Validate project
curl -X POST http://localhost:8000/api/pbip/projects/powerbi/validate

# Add a measure
curl -X POST http://localhost:8000/api/pbip/projects/powerbi/measures \
  -H "Content-Type: application/json" \
  -d '{
    "table_name": "Sales",
    "measure_name": "Revenue",
    "dax_expression": "SUM([Amount])"
  }'

# Analyze with AI
curl -X POST http://localhost:8000/api/ai/analyze \
  -H "Content-Type: application/json" \
  -d '{
    "project_path": "./powerbi",
    "analysis_type": "full"
  }'
```

## Swagger UI

Interactive API documentation available at:
```
http://localhost:8000/docs
```

## OpenAPI Specification

OpenAPI schema available at:
```
http://localhost:8000/openapi.json
```
