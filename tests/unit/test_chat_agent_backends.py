from src.teams import chat_agent as chat_agent_module


def test_chat_agent_prefers_azure_openai_when_available(monkeypatch):
    class DummyOpenAIClient:
        def __init__(self, **kwargs):  # noqa: ARG002
            pass

    class DummyFoundryClient:
        def __init__(self, **kwargs):  # noqa: ARG002
            raise AssertionError('Foundry client should not be used for this case.')

    monkeypatch.setattr(chat_agent_module, 'OpenAIChatClient', DummyOpenAIClient)
    monkeypatch.setattr(chat_agent_module, 'FoundryChatClient', DummyFoundryClient)

    agent = chat_agent_module.ChatAgent(
        endpoint='https://example.openai.azure.com',
        api_key='test-key',
        deployment='gpt-test',
        foundry_project_endpoint='https://example.services.ai.azure.com/api/projects/x',
        foundry_model='gpt-foundry',
        backend_preference='auto',
    )

    assert agent.backend == 'azure_openai'


def test_chat_agent_uses_foundry_when_openai_missing(monkeypatch):
    class DummyOpenAIClient:
        def __init__(self, **kwargs):  # noqa: ARG002
            raise AssertionError('OpenAI client should not be used for this case.')

    class DummyFoundryClient:
        def __init__(self, **kwargs):  # noqa: ARG002
            pass

    monkeypatch.setattr(chat_agent_module, 'OpenAIChatClient', DummyOpenAIClient)
    monkeypatch.setattr(chat_agent_module, 'FoundryChatClient', DummyFoundryClient)
    monkeypatch.setattr(chat_agent_module, 'DefaultAzureCredential', lambda: object())

    agent = chat_agent_module.ChatAgent(
        endpoint='',
        api_key='',
        deployment='',
        foundry_project_endpoint='https://example.services.ai.azure.com/api/projects/x',
        foundry_model='gpt-foundry',
        backend_preference='auto',
    )

    assert agent.backend == 'foundry'


def test_chat_agent_raises_when_no_backend_configured():
    try:
        chat_agent_module.ChatAgent(
            endpoint='',
            api_key='',
            deployment='',
            foundry_project_endpoint='',
            foundry_model='',
            backend_preference='auto',
        )
    except RuntimeError as exc:
        assert 'No compatible chat backend is configured' in str(exc)
    else:
        raise AssertionError('Expected RuntimeError when no backend is configured.')
