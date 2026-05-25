# Power BI PBIP Editing Guide

## Overview

This guide explains how to use the Azure AI Foundry PBIP Editor to programmatically modify Power BI projects **on local disk** (the legacy PBIP file format used by Power BI Desktop).

> **Looking for the Fabric cloud chart flow?** This guide covers the low-level local PBIP editor API. If you want to understand how a Teams message like *"add a bar chart to the xzy report"* turns into an actual visual in a Fabric workspace, go to **[docs/guides/chart_creation.md](chart_creation.md)** — it walks through the entire cloud pipeline (pull from Fabric → `ReportEditorService.create_visual` → push → QC) with file:line references to every step in the code. This file stays focused on the local-disk primitives underneath that pipeline.
>
> **Modern vs legacy PBIR:** Fabric reports use "modern PBIR" (schema 3.2.0, each visual is its own file under `definition/pages/{pid}/visuals/{vid}/visual.json`). Power BI Desktop still emits "legacy PBIR" (`report.json` with a `sections` array). The chart_creation.md doc explains how the code branches on this.

## PBIP Project Structure

A PBIP project contains:

```
project/
├── Model/
│   ├── definition.bim         # Data model definition (JSON/BIM format)
│   └── diagramLayout.json     # Model diagram layout
└── Report/
    ├── definition.json        # Report structure
    ├── config.json           # Report configuration
    └── sections/             # Report page definitions
```

## Basic Operations

### 1. Parsing a PBIP Project

```python
from src.pbip_editor.parsers import PBIPParser

parser = PBIPParser()
project = parser.parse('./powerbi/project')

print(f"Project: {project.name}")
print(f"Tables: {len(project.tables)}")
print(f"Measures: {sum(len(t.measures) for t in project.tables)}")
```

### 2. Adding a Measure

```python
from src.pbip_editor.editors import ReportEditor

editor = ReportEditor(project)
editor.add_measure(
    table_name='Sales',
    measure_name='Total Revenue',
    dax_expression='SUM([Amount])'
)
```

### 3. Adding a Table

```python
from src.pbip_editor.editors import TableEditor

editor = TableEditor(project)
editor.add_table(
    name='NewTable',
    source='DataSourceName'
)

# Add columns to the table
editor.add_column('NewTable', 'Column1')
editor.add_column('NewTable', 'Column2')
```

### 4. Creating Relationships

```python
from src.pbip_editor.editors import RelationshipEditor

editor = RelationshipEditor(project)
editor.add_relationship(
    name='Sales_Product',
    from_table='Sales',
    from_column='ProductID',
    to_table='Product',
    to_column='ID'
)
```

### 5. Validating the Project

```python
from src.pbip_editor.validators import PBIPValidator

validator = PBIPValidator(project)
is_valid = validator.validate()

report = validator.get_report()
print(f"Valid: {report['is_valid']}")
print(f"Errors: {report['errors']}")
print(f"Warnings: {report['warnings']}")
```

## DAX Expressions

Common DAX patterns:

### Simple Aggregations
```dax
Total Sales = SUM([Amount])
Average Price = AVERAGE([Price])
Item Count = COUNT([ItemID])
```

### Conditional Calculations
```dax
Profitable = IF(SUM([Revenue]) > SUM([Cost]), 1, 0)
Revenue Range = SWITCH(
    TRUE(),
    SUM([Amount]) < 100, "Small",
    SUM([Amount]) < 1000, "Medium",
    "Large"
)
```

### Time Intelligence
```dax
YTD Sales = TOTALYTD(SUM([Amount]), 'Calendar'[Date])
Previous Year Sales = CALCULATE(
    SUM([Amount]),
    DATEADD('Calendar'[Date], -1, YEAR)
)
```

## Editing Workflow

1. **Parse** the project
2. **Edit** components using appropriate editors
3. **Validate** the project
4. **Save** changes (persisted to disk)
5. **Commit** with Git (optional)
6. **Backup** to Azure Blob Storage (optional)

## Best Practices

1. **Naming Conventions**
   - Use descriptive names for measures and tables
   - Prefix calculated columns with indicator (e.g., "calc_")
   - Use consistent capitalization

2. **Relationships**
   - Ensure referential integrity
   - Define cardinality correctly
   - Mark only necessary relationships as active

3. **Measures**
   - Add descriptions to complex measures
   - Format output appropriately ($, %, etc.)
   - Hide intermediate calculations

4. **Performance**
   - Minimize calculated columns
   - Use measures instead of calculated columns when possible
   - Optimize DAX expressions for efficiency

## Error Handling

```python
try:
    editor.add_measure('Sales', 'NewMeasure', 'SUM([Amount])')
except ValueError as e:
    print(f"Error adding measure: {e}")
```

Common errors:
- Table not found
- Measure already exists
- Invalid relationship (referenced table doesn't exist)
- DAX syntax errors (unbalanced parentheses/quotes)

## Advanced Usage

### Custom Validation

```python
class CustomValidator(PBIPValidator):
    def validate_naming_convention(self):
        # Add custom validation logic
        pass
```

### Batch Operations

```python
# Add multiple measures
measures = [
    ('Sales', 'Total', 'SUM([Amount])'),
    ('Sales', 'Average', 'AVERAGE([Amount])'),
    ('Sales', 'Count', 'COUNT([Amount])')
]

editor = ReportEditor(project)
for table, name, expr in measures:
    editor.add_measure(table, name, expr)
```

## Integration with Git

```bash
# After editing
git add powerbi/
git commit -m "Updated PBIP: Added revenue measures"
git push origin main
```

## Next Steps

- See [Azure AI Integration Guide](azure_ai_integration.md) for AI-powered editing
- Check [API Documentation](../api/endpoints.md) for REST API usage
