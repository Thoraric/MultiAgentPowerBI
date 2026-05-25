"""Teams conversational channel integration package.

Provides a modular Teams conversation runtime with:
- Persistent session and preference storage
- Guided workflow engine for Power BI report creation
- Microsoft Graph / Power BI API integration
- Data analysis and schema inference
- Screenshot / export support

Modules:
    message_router   – Central dispatcher: routes messages to flows, commands, or LLM.
    conversation     – Conversation history and user-preference persistence.
    data_sources     – Data-source discovery (Fabric, SharePoint, managed PBIP).
    services         – Backend service command execution (analyst, change-request, etc.).
    chat_agent       – LLM-powered chat with Azure OpenAI function-calling.
    flow_engine      – Guided multi-step state machine for "create power bi".
    formatters       – Message formatting utilities for Teams cards/text.
    data_utils       – Low-level attachment, schema, and file helpers.
    graph_client     – Microsoft Graph API client wrapper.
    session_store    – File-backed session persistence with TTL.
"""
