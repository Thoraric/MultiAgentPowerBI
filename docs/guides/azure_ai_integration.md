# Azure AI Foundry Integration Guide

> **Scope:** This guide covers the low-level `FoundryClient` in `src/azure_ai/foundry/foundry_client.py`, used directly from the REST API routes for PBIP analysis and DAX measure generation.
>
> **For the current Teams → Foundry agent flow** (which is how end users actually hit Foundry in production), see:
> - **[docs/ARCHITECTURE.md § MessageRouter + ChatAgent](../ARCHITECTURE.md)** — how Teams messages reach Foundry
> - **[docs/BIBLE.md § 2 Teams Integration](../BIBLE.md)** — ChatAgent backends (`TEAMS_CHAT_BACKEND=foundry` vs `azure_openai`)
> - **[src/skills/](../../src/skills/)** — new Microsoft Agent Framework skills layer that wraps Foundry agents

## Overview

The Azure AI Foundry integration enables intelligent analysis and generation of Power BI PBIP projects using Azure's AI services. In the current production setup, Foundry is reached through `ChatAgent` with `TEAMS_CHAT_BACKEND=foundry`; this guide's direct `FoundryClient` usage is retained for the REST API and scripts.

## Setup

### Prerequisites

1. Azure subscription with AI Foundry enabled
2. Azure resource group
3. AI Project configured
4. Storage account for backups

### Configuration

Set environment variables in `.env`:

```
AZURE_SUBSCRIPTION_ID=<your-subscription-id>
AZURE_RESOURCE_GROUP=<your-resource-group>
AZURE_AI_PROJECT_NAME=<your-project-name>
AZURE_STORAGE_ACCOUNT=<your-storage-account>
AZURE_STORAGE_KEY=<your-storage-key>
```

## Features

### 1. Project Analysis

Analyze PBIP projects to understand structure and identify issues:

```python
from src.azure_ai.foundry import FoundryClient

client = FoundryClient()
analysis = client.analyze_pbip(project)

print(analysis['insights'])
print(analysis['recommendations'])
```

Response includes:
- Project structure analysis
- Insights about design patterns
- Recommendations for improvement

### 2. Measure Generation

Generate DAX measures from natural language requirements:

```python
requirement = "Calculate the total revenue for each product"
measure_expression = client.generate_measure(
    project,
    'Sales',
    requirement
)

print(measure_expression)
# Output: SUM([Amount])
```

### 3. Quality Evaluation

Evaluate project quality across multiple dimensions:

```python
quality_report = client.evaluate_pbip_quality(project)

print(f"Quality Score: {quality_report['quality_score']}/1.0")
print(f"Naming: {quality_report['dimensions']['naming_convention']}")
print(f"Documentation: {quality_report['dimensions']['documentation']}")
```

Dimensions:
- Naming Conventions
- Documentation
- Structure Quality
- Performance

### 4. Optimization Suggestions

Get recommendations for optimizing project performance:

```python
optimizations = client.optimize_pbip(project)

for suggestion in optimizations['optimization_suggestions']:
    print(f"{suggestion['type']}: {suggestion['description']}")
```

## Workflow Examples

### Complete Analysis Workflow

```python
from src.pbip_editor.parsers import PBIPParser
from src.pbip_editor.validators import PBIPValidator
from src.azure_ai.foundry import FoundryClient

# 1. Parse project
parser = PBIPParser()
project = parser.parse('./powerbi/project')

# 2. Local validation
validator = PBIPValidator(project)
validator.validate()
print(f"Local validation: {validator.get_report()}")

# 3. AI analysis
client = FoundryClient()
analysis = client.analyze_pbip(project)
print(f"AI insights: {analysis['insights']}")

# 4. Quality evaluation
quality = client.evaluate_pbip_quality(project)
print(f"Quality score: {quality['quality_score']}")
```

### Generate and Add Measures

```python
from src.pbip_editor.editors import ReportEditor

editor = ReportEditor(project)

requirements = [
    'Calculate monthly revenue',
    'Compute year-over-year growth',
    'Count unique customers'
]

for req in requirements:
    dax = client.generate_measure(project, 'Sales', req)
    measure_name = req.replace(' ', '_').title()
    editor.add_measure('Sales', measure_name, dax)
```

### Optimization and Refinement

```python
# Get optimization suggestions
optimizations = client.optimize_pbip(project)

# Apply key optimizations manually
for suggestion in optimizations['optimization_suggestions']:
    if suggestion['impact'] == 'improved_performance':
        print(f"Apply: {suggestion['description']}")
        # Apply changes based on suggestion
```

## Backup and Recovery

Use Azure Blob Storage for project backups:

```python
from src.azure_ai.clients import AzureBlobStorageClient

blob_client = AzureBlobStorageClient()

# Create timestamped backup
blob_name = blob_client.create_timestamped_backup(
    './powerbi/project.pbip',
    prefix='pbip-backups'
)
print(f"Backup created: {blob_name}")

# List existing backups
backups = blob_client.list_backups('pbip-backups')
for backup in backups:
    print(f"{backup['name']}: {backup['size']} bytes")

# Restore from backup
blob_client.download_backup(blob_name, './powerbi/project.pbip')
```

## API Endpoints

### Analyze Project
```
POST /api/ai/analyze
Body: {
    "project_path": "./powerbi/project",
    "analysis_type": "full"
}
```

### Generate Measure
```
POST /api/ai/generate-measure
Body: {
    "table_name": "Sales",
    "requirement": "Calculate total revenue"
}
```

### Evaluate Quality
```
POST /api/ai/evaluate-quality?project_path=./powerbi/project
```

### Get Optimizations
```
POST /api/ai/optimize?project_path=./powerbi/project
```

## Best Practices

1. **Chain Operations**
   - Analyze before making changes
   - Generate measures only for validated requirements
   - Evaluate after significant modifications

2. **Backup Strategy**
   - Create backups before major changes
   - Keep backups for at least 30 days
   - Use descriptive backup names with timestamps

3. **Iterative Refinement**
   - Use AI suggestions as starting points
   - Validate locally before applying
   - Test generated measures thoroughly

4. **Cost Optimization**
   - Batch analysis requests when possible
   - Use specific analysis types (not always 'full')
   - Cache results when appropriate

## Limitations and Considerations

- AI-generated DAX may require manual refinement
- Large projects may take longer to analyze
- Complex custom logic may need human review
- Azure API rate limits apply
- Storage quotas should be monitored

## Troubleshooting

### Azure Configuration Errors
```python
try:
    client = FoundryClient()
except ValueError as e:
    print(f"Configuration error: {e}")
    # Check environment variables
```

### Network Issues
```python
# Add retry logic for API calls
import time
for attempt in range(3):
    try:
        result = client.analyze_pbip(project)
        break
    except Exception as e:
        if attempt < 2:
            time.sleep(2 ** attempt)
        else:
            raise
```

## Next Steps

- Read [PBIP Editing Guide](pbip_editing.md) for manual editing
- Check [API Documentation](../api/endpoints.md) for REST endpoints
- Review [System Architecture](../architecture/system_design.md) for technical details
