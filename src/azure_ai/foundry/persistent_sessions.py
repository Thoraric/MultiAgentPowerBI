from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any

from config.settings import settings


class FoundryPersistentSessionStore:
    def __init__(self, storage_path: str | None = None) -> None:
        self._path = Path(storage_path or settings.foundry_session_store_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = Lock()
        self._data: dict[str, Any] = {'sessions': {}}
        self._load()

    def list_sessions(self) -> list[dict[str, Any]]:
        with self._lock:
            sessions = list(self._data.get('sessions', {}).values())
        sessions.sort(key=lambda item: item.get('last_used_utc', ''), reverse=True)
        return sessions

    def get_session(self, project_id: str, session_scope: str | None = None) -> dict[str, Any] | None:
        session_key = self._compose_session_key(project_id, session_scope)
        with self._lock:
            session = self._data.get('sessions', {}).get(session_key)
            if not isinstance(session, dict) and session_scope:
                # Backward-compatibility: allow lookup of legacy project-only keys.
                session = self._data.get('sessions', {}).get(project_id)
            return dict(session) if isinstance(session, dict) else None

    def upsert_session(
        self,
        project_id: str,
        session_scope: str | None = None,
        **fields: Any,
    ) -> dict[str, Any]:
        session_key = self._compose_session_key(project_id, session_scope)
        normalized_scope = (session_scope or '').strip() or None
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            sessions = self._data.setdefault('sessions', {})
            current = sessions.get(session_key)
            if not isinstance(current, dict):
                current = {
                    'session_key': session_key,
                    'project_id': project_id,
                    'session_scope': normalized_scope,
                    'created_utc': now,
                    'run_count': 0,
                }
            current.update(fields)
            current['session_key'] = session_key
            current['project_id'] = project_id
            current['session_scope'] = normalized_scope
            current['last_used_utc'] = now
            sessions[session_key] = current
            self._flush()
            return dict(current)

    def increment_run_count(self, project_id: str, session_scope: str | None = None) -> dict[str, Any]:
        session_key = self._compose_session_key(project_id, session_scope)
        normalized_scope = (session_scope or '').strip() or None
        with self._lock:
            sessions = self._data.setdefault('sessions', {})
            current = sessions.get(session_key)
            now = datetime.now(timezone.utc).isoformat()
            if not isinstance(current, dict):
                current = {
                    'session_key': session_key,
                    'project_id': project_id,
                    'session_scope': normalized_scope,
                    'created_utc': now,
                    'run_count': 0,
                }
            current['session_key'] = session_key
            current['session_scope'] = normalized_scope
            current['run_count'] = int(current.get('run_count', 0)) + 1
            current['last_used_utc'] = now
            sessions[session_key] = current
            self._flush()
            return dict(current)

    def clear_session(self, project_id: str, session_scope: str | None = None) -> dict[str, Any] | None:
        session_key = self._compose_session_key(project_id, session_scope)
        with self._lock:
            sessions = self._data.setdefault('sessions', {})
            existing = sessions.pop(session_key, None)
            if existing is None and session_scope:
                existing = sessions.pop(project_id, None)
            self._flush()
            return dict(existing) if isinstance(existing, dict) else None

    def clear_project_sessions(self, project_id: str) -> list[dict[str, Any]]:
        removed: list[dict[str, Any]] = []
        prefix = f'{project_id}::'
        with self._lock:
            sessions = self._data.setdefault('sessions', {})
            keys = [key for key in sessions.keys() if key == project_id or key.startswith(prefix)]
            for key in keys:
                value = sessions.pop(key, None)
                if isinstance(value, dict):
                    removed.append(dict(value))
            if keys:
                self._flush()
        return removed

    def _load(self) -> None:
        if not self._path.exists():
            return

        payload = json.loads(self._path.read_text(encoding='utf-8'))
        if isinstance(payload, dict):
            self._data = payload
        if 'sessions' not in self._data or not isinstance(self._data['sessions'], dict):
            self._data['sessions'] = {}

    def _flush(self) -> None:
        self._path.write_text(json.dumps(self._data, indent=2), encoding='utf-8')

    @staticmethod
    def _compose_session_key(project_id: str, session_scope: str | None = None) -> str:
        normalized_project = str(project_id or '').strip() or 'project'
        normalized_scope = str(session_scope or '').strip()
        if not normalized_scope:
            return normalized_project
        return f'{normalized_project}::{normalized_scope}'


_store: FoundryPersistentSessionStore | None = None


def get_foundry_persistent_session_store() -> FoundryPersistentSessionStore:
    global _store
    if _store is None:
        _store = FoundryPersistentSessionStore()
    return _store
