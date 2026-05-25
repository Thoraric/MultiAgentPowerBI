# System Architecture (Legacy PBIP Layer Only)

> **Important:** This document covers only the **local PBIP editing layer** — the original codebase before the Teams bot and Fabric cloud flow were added. For the current end-to-end architecture (Teams → Container Apps → Fabric), go to one of these instead:
>
> - **[docs/ARCHITECTURE.md](../ARCHITECTURE.md)** — full system architecture, verified against `coassist-work-api:v12`
> - **[docs/BIBLE.md](../BIBLE.md)** — layer-by-layer deep dive and build order
> - **[docs/guides/chart_creation.md](../guides/chart_creation.md)** — chart pipeline code map with file:line references
>
> This file is retained for teams working directly against PBIP files on disk via the REST API.

## Overview

The Azure AI Foundry PBIP Editor is the local-disk PBIP editing layer of the broader CoAssist system. It manages and edits Power BI PBIP (Power BI Project) files using Azure AI services, exposed via FastAPI. The Teams bot, Fabric cloud flow, specialist agents, and Microsoft Agent Framework skills are built **on top of** this layer — see the docs above.

## Architecture Layers

### 1. Presentation Layer (API)
- **FastAPI Application** (`src/api/main.py`)
- REST endpoints for PBIP operations and AI services
- Request/response validation using Pydantic schemas
- CORS support for web clients

### 2. Business Logic Layer
- **PBIP Editor** (`src/pbip_editor/`)
  - Parsers: Read and deserialize PBIP files
  - Models: Data classes representing PBIP components
  - Editors: Modify PBIP project structures
  - Validators: Validate project integrity and quality

- **Azure AI Integration** (`src/azure_ai/`)
  - Foundry Client: Interface with Azure AI Foundry
  - Blob Storage Client: Manage backups and artifacts

### 3. Data Layer
- **Power BI PBIP Project** (`./powerbi/`)
  - Project files with Model and Report folders
  - Version controlled with Git

- **Excel Data** (`./excel/`)
  - Source data files

- **Azure Blob Storage**
  - Backups and artifacts only

## Component Interaction

```
Client/Browser
    |
    v
FastAPI Application
    |
    +--> PBIP Routes (pbip_routes.py)
    |       |
    |       +--> PBIPParser
    |       +--> ReportEditor/TableEditor/etc.
    |       +--> PBIPValidator
    |
    +--> AI Routes (ai_routes.py)
            |
            +--> FoundryClient
            +--> BlobStorageClient
```

## Data Models

### PBIPProject
Main container for a Power BI project

- **DataSource**: Represents data connections (Excel, SQL, etc.)
- **Table**: Data tables with columns and measures
- **Measure**: Calculated fields using DAX expressions
- **Relationship**: Links between tables
- **Report**: Report definitions with pages and filters

## Configuration

Configuration is managed through:
- `config/settings.py` - General application settings
- `config/azure_config.py` - Azure service configuration
- `config/pbip_config.py` - PBIP-specific settings
- `.env` file - Environment variables

## Data Flow

### Reading a PBIP Project
1. FastAPI receives request with project path
2. PBIPParser reads project files from disk
3. Files are deserialized into Python objects
4. Data is returned via API endpoint

### Editing a PBIP Project
1. API receives edit request
2. Parser loads current project state
3. Editor applies changes to in-memory objects
4. Changes are persisted to disk
5. Git integration tracks modifications

### AI Analysis
1. API receives analysis request
2. Parser loads PBIP project
3. FoundryClient sends project data to Azure AI
4. AI results are processed and returned
5. BlobStorageClient may store artifacts

## Backup and Recovery

Power BI PBIP projects are version controlled with Git. Backups are stored in Azure Blob Storage for disaster recovery:

```
PBIP Project (Git)
    |
    +--> Local commits/branches
    +--> Remote repository
    |
    +--> Azure Blob Storage (timestamped backups)
```

## Security Considerations

- Azure credentials managed via environment variables
- API endpoints support CORS
- Authentication can be added via middleware
- Project paths validated before access
- Input validation using Pydantic schemas

## Performance Considerations

- PBIP files are parsed on-demand
- Large projects may benefit from caching
- Blob Storage operations are asynchronous-ready
- DAX expression validation is performed locally
