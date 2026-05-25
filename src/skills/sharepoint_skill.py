"""SharePoint/Fabric source-discovery skill declarations."""

from __future__ import annotations

from typing import List

from agent_framework import FunctionTool


class SharePointSkill:
    """Declaration-only tools for source discovery."""

    @staticmethod
    def tools() -> List[FunctionTool]:
        return [
            FunctionTool(
                name="show_data_sources",
                description=(
                    "List available data sources (Fabric workspaces, SharePoint, managed projects)."
                ),
                input_model={"type": "object", "properties": {}, "required": []},
                func=None,
            )
        ]
