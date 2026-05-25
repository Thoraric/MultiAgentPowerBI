from src.teams.session_store import SessionStore, UserPreferenceStore


def test_session_store_persists_to_file(tmp_path, monkeypatch):
    monkeypatch.setattr('src.teams.session_store.settings.teams_state_backend', 'file')

    storage_path = tmp_path / 'sessions.json'
    store = SessionStore(storage_path)
    store.set('conversation-a', {'conversation_history': [{'role': 'user', 'content': 'hello'}]})

    reloaded = SessionStore(storage_path)
    session = reloaded.get('conversation-a')
    assert session is not None
    assert session.get('conversation_history')


def test_user_preference_store_persists_to_file(tmp_path, monkeypatch):
    monkeypatch.setattr('src.teams.session_store.settings.teams_state_backend', 'file')

    storage_path = tmp_path / 'prefs.json'
    prefs = UserPreferenceStore(storage_path)
    prefs.set('user-1', 'show_ids', True)

    reloaded = UserPreferenceStore(storage_path)
    assert reloaded.get('user-1', 'show_ids') is True
