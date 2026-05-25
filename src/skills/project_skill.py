"""Project-management skill declarations."""

from __future__ import annotations

from typing import Any, Dict, List

from agent_framework import FunctionTool


class ProjectSkill:
    """Declaration-only tools for project metadata and dashboard creation."""

    @staticmethod
    def tools() -> List[FunctionTool]:
        schemas: list[Dict[str, Any]] = [
            {
                "name": "get_project_details",
                "description": "Look up managed project metadata, tables, and source details.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_name": {
                            "type": "string",
                            "description": "Managed project display name or ID.",
                        }
                    },
                    "required": ["project_name"],
                },
            },
            {
                "name": "create_dashboard_from_project",
                "description": "Create a dashboard from an existing managed project.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_name": {
                            "type": "string",
                            "description": "Managed project display name or ID.",
                        },
                        "report_name": {
                            "type": "string",
                            "description": "Optional report name.",
                        },
                    },
                    "required": ["project_name"],
                },
            },
        ]

        return [
            FunctionTool(
                name=schema["name"],
                description=schema["description"],
                input_model=schema["parameters"],
                func=None,
            )
            for schema in schemas
        ]
