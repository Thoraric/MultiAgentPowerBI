from src.azure_ai.foundry.persistent_sessions import FoundryPersistentSessionStore


def test_foundry_sessions_are_isolated_by_scope(tmp_path):
    store = FoundryPersistentSessionStore(str(tmp_path / 'foundry-sessions.json'))

    store.upsert_session(
        'project-a',
        session_scope='conv-1:user-1',
        agent_id='agent-1',
        thread_id='thread-1',
    )
    store.upsert_session(
        'project-a',
        session_scope='conv-2:user-2',
        agent_id='agent-2',
        thread_id='thread-2',
    )

    session_one = store.get_session('project-a', session_scope='conv-1:user-1')
    session_two = store.get_session('project-a', session_scope='conv-2:user-2')

    assert session_one is not None
    assert session_two is not None
    assert session_one.get('thread_id') == 'thread-1'
    assert session_two.get('thread_id') == 'thread-2'
    assert session_one.get('session_key') != session_two.get('session_key')


def test_foundry_run_count_tracks_per_scope(tmp_path):
    store = FoundryPersistentSessionStore(str(tmp_path / 'foundry-sessions.json'))

    first = store.increment_run_count('project-a', session_scope='conv-1:user-1')
    second = store.increment_run_count('project-a', session_scope='conv-1:user-1')
    third = store.increment_run_count('project-a', session_scope='conv-2:user-2')

    assert first.get('run_count') == 1
    assert second.get('run_count') == 2
    assert third.get('run_count') == 1


def test_clear_project_sessions_removes_all_scopes(tmp_path):
    store = FoundryPersistentSessionStore(str(tmp_path / 'foundry-sessions.json'))

    store.upsert_session('project-a', session_scope='conv-1:user-1', thread_id='thread-1')
    store.upsert_session('project-a', session_scope='conv-2:user-2', thread_id='thread-2')
    store.upsert_session('project-b', session_scope='conv-1:user-1', thread_id='thread-3')

    removed = store.clear_project_sessions('project-a')

    assert len(removed) == 2
    assert store.get_session('project-a', session_scope='conv-1:user-1') is None
    assert store.get_session('project-a', session_scope='conv-2:user-2') is None
    assert store.get_session('project-b', session_scope='conv-1:user-1') is not None
