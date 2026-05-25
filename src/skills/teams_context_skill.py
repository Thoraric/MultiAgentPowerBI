"""Teams context skill declarations."""

from __future__ import annotations

from typing import List

from agent_framework import FunctionTool


class TeamsContextSkill:
    """Declaration-only tool for context-aware progress checks."""

    @staticmethod
    def tools() -> List[FunctionTool]:
        return [
            FunctionTool(
                name="check_progress",
                description="Summarize what is currently happening in the Teams session.",
                input_model={"type": "object", "properties": {}, "required": []},
                func=None,
            )
        ]
