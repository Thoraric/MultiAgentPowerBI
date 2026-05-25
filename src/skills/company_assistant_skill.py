"""Company assistant skill declarations."""

from __future__ import annotations

from typing import List

from agent_framework import FunctionTool


class CompanyAssistantSkill:
    """Declaration-only tools for assistant run management."""

    @staticmethod
    def tools() -> List[FunctionTool]:
        return [
            FunctionTool(
                name="check_progress",
                description="Check status/progress of active orchestrator tasks.",
                input_model={"type": "object", "properties": {}, "required": []},
                func=None,
            )
        ]
