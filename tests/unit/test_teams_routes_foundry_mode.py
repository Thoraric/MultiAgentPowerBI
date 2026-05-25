import asyncio

from src.api.routes import teams_routes


def test_foundry_messages_route_builds_conversation_scoped_session(monkeypatch):
    class DummyRouter:
        def __init__(self):
            self.last_call = None

        def process(self, **kwargs):
            self.last_call = kwargs
            return 'ok'

    dummy = DummyRouter()
    monkeypatch.setattr(teams_routes, '_get_router', lambda: dummy)
    monkeypatch.setattr(teams_routes.settings, 'teams_bridge_enabled', True)
    monkeypatch.setattr(teams_routes.settings, 'teams_bridge_shared_secret', 'secret')

    payload = {
        'type': 'message',
        'text': 'hello',
        'conversation_id': 'conv-123',
        'user_id': 'user-abc',
    }

    result = asyncio.run(
        teams_routes.handle_foundry_channel_message(
            payload,
            x_teams_bridge_secret='secret',
        )
    )

    assert result['text'] == 'ok'
    assert result['session_key'] == 'conv-123:user-abc'
    assert dummy.last_call is not None
    assert dummy.last_call['session_key'] == 'conv-123:user-abc'
