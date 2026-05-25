"""Microsoft Agent Framework entrypoint for local interactive usage.

This script builds a CoAssist agent with declaration-only tools and lets you
run quick local prompts from the terminal.
"""

from __future__ import annotations

import argparse
import asyncio
from typing import List

from agent_framework import Message
from agent_framework.openai import OpenAIChatClient

from config.settings import settings
from src.skills.company_assistant_skill import CompanyAssistantSkill
from src.skills.powerbi_skill import PowerBISkill
from src.skills.project_skill import ProjectSkill
from src.skills.sharepoint_skill import SharePointSkill

AGENT_INSTRUCTIONS = (
    "You are CoAssist Work Agent. Help users with Power BI workflows, "
    "managed project discovery, and Teams-centric task guidance."
)


class CoAssistAgent:
    """Lightweight runtime wrapper around Microsoft Agent Framework."""

    def __init__(self) -> None:
        self._client = OpenAIChatClient(
            model=settings.azure_openai_deployment,
            api_key=settings.azure_openai_key,
            azure_endpoint=settings.azure_openai_endpoint,
            api_version="2024-10-21",
            function_invocation_configuration={"enabled": False},
        )

        self._tools = (
            PowerBISkill.tools()
            + SharePointSkill.tools()
            + CompanyAssistantSkill.tools()
            + ProjectSkill.tools()
        )

    async def ask(self, prompt: str) -> str:
        response = await self._client.get_response(
            messages=[
                Message(role="system", text=AGENT_INSTRUCTIONS),
                Message(role="user", text=prompt),
            ],
            stream=False,
            options={
                "temperature": 0.7,
                "max_tokens": 1200,
                "tools": self._tools,
                "tool_choice": "auto",
            },
        )

        text = (response.text or "").strip()
        if text:
            return text

        for message in response.messages or []:
            for item in message.contents or []:
                if getattr(item, "type", None) == "function_call":
                    return f"Tool suggested: {item.name} args={item.parse_arguments() or {}}"

        return "No response returned."


async def _run_batch(agent: CoAssistAgent, prompts: List[str]) -> None:
    for prompt in prompts:
        print(f"\nUSER: {prompt}")
        result = await agent.ask(prompt)
        print(f"AGENT: {result}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run CoAssist via Microsoft Agent Framework")
    parser.add_argument("--prompt", type=str, help="Single prompt to send")
    args = parser.parse_args()

    if not settings.azure_openai_endpoint or not settings.azure_openai_key:
        raise RuntimeError(
            "Missing Azure OpenAI config. Set AZURE_OPENAI_ENDPOINT and AZURE_OPENAI_KEY."
        )

    agent = CoAssistAgent()
    prompts = [args.prompt] if args.prompt else ["What data sources are available to me?"]
    asyncio.run(_run_batch(agent, prompts))


if __name__ == "__main__":
    main()
