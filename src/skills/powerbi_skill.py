"""Power BI skill declarations for Microsoft Agent Framework."""

from __future__ import annotations

from typing import Any, Dict, List

from agent_framework import FunctionTool


class PowerBISkill:
    """Declaration-only tools for Power BI-oriented actions."""

    @staticmethod
    def tools() -> List[FunctionTool]:
        schemas: list[Dict[str, Any]] = [
            {
                "name": "start_create_power_bi",
                "description": "Start guided Power BI report creation for new uploads.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "data_source": {"type": "string", "description": "Optional data source label."}
                    },
                    "required": [],
                },
            },
            {
                "name": "run_analysis",
                "description": "Analyze project data and answer data questions.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "question": {"type": "string", "description": "The analysis question."}
                    },
                    "required": ["question"],
                },
            },
            {
                "name": "change_report",
                "description": "Apply updates to an existing Power BI report.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "request": {"type": "string", "description": "Requested report modifications."}
                    },
                    "required": ["request"],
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
