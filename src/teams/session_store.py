"""Thread-safe, durable session and preference stores for Teams conversations.

Storage backend is configurable:
- file (default): JSON files under TEAMS_STATE_PATH
- azure_blob: JSON blobs in AZURE_STORAGE_ACCOUNT / AZURE_STORAGE_CONNECTION_STRING

This keeps Teams conversation context across restarts and allows containerized
deployments to retain history when the host filesystem is ephemeral.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

from config.settings import settings

try:
    from azure.core.exceptions import ResourceNotFoundError
    from azure.storage.blob import BlobServiceClient
except ImportError:  # pragma: no cover
    ResourceNotFoundError = Exception  # type: ignore[assignment]
    BlobServiceClient = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

# Sessions older than this are pruned on load to keep the store bounded.
_SESSION_TTL_SECONDS = 7 * 24 * 3600  # 7 days


class _JsonBackend:
    def load(self) -> Dict[str, Any]:
        raise NotImplementedError

    def save(self, payload: Dict[str, Any]) -> None:
        raise NotImplementedError


class _FileJsonBackend(_JsonBackend):
    def __init__(self, path: Path):
        self._path = path

    def load(self) -> Dict[str, Any]:
        if not self._path.exists():
            return {}
        raw = self._path.read_text(encoding='utf-8')
        payload = json.loads(raw) if raw.strip() else {}
        return payload if isinstance(payload, dict) else {}

    def save(self, payload: Dict[str, Any]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix('.tmp')
        tmp.write_text(
            json.dumps(payload, default=str, indent=2),
            encoding='utf-8',
        )
        tmp.replace(self._path)


class _AzureBlobJsonBackend(_JsonBackend):
    def __init__(self, *, container: str, blob_name: str):
        if BlobServiceClient is None:
            raise RuntimeError('azure-storage-blob is not installed.')

        connection_string = settings.azure_storage_connection_string
        if connection_string:
            service = BlobServiceClient.from_connection_string(connection_string)
        else:
            if not settings.azure_storage_account or not settings.azure_storage_key:
                raise RuntimeError(
                    'AZURE_STORAGE_CONNECTION_STRING or AZURE_STORAGE_ACCOUNT + AZURE_STORAGE_KEY '
                    'must be set for TEAMS_STATE_BACKEND=azure_blob.'
                )
            account_url = f'https://{settings.azure_storage_account}.blob.core.windows.net'
            service = BlobServiceClient(account_url=account_url, credential=settings.azure_storage_key)

        self._container = service.get_container_client(container)
        try:
            self._container.create_container()
        except Exception:
            pass
        self._blob = self._container.get_blob_client(blob_name)

    def load(self) -> Dict[str, Any]:
        try:
            raw = self._blob.download_blob().readall().decode('utf-8')
        except ResourceNotFoundError:
            return {}
        payload = json.loads(raw) if raw.strip() else {}
        return payload if isinstance(payload, dict) else {}

    def save(self, payload: Dict[str, Any]) -> None:
        self._blob.upload_blob(
            json.dumps(payload, default=str, indent=2).encode('utf-8'),
            overwrite=True,
        )


def _build_backend(storage_path: Path, blob_name: str) -> _JsonBackend:
    backend = settings.teams_state_backend
    if backend == 'azure_blob':
        try:
            return _AzureBlobJsonBackend(
                container=settings.teams_state_container,
                blob_name=blob_name,
            )
        except Exception as exc:
            logger.warning('Falling back to file-backed Teams state store: %s', exc)
    return _FileJsonBackend(storage_path)


class SessionStore:
    """Thread-safe session store with pluggable persistence backend."""

    def __init__(self, storage_path: Path):
        self._lock = threading.Lock()
        self._sessions: Dict[str, Dict[str, Any]] = {}
        self._backend = _build_backend(storage_path, settings.teams_session_blob_name)
        self._load()

    # -- public API ----------------------------------------------------------

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            session = self._sessions.get(key)
            if session is not None:
                session['_last_access'] = time.time()
                self._persist()
            return session

    def set(self, key: str, session: Dict[str, Any]) -> None:
        with self._lock:
            self._refresh_for_durable_backend()
            session['_last_access'] = time.time()
            self._sessions[key] = session
            self._persist()

    def update(self, key: str, **kwargs: Any) -> Dict[str, Any]:
        with self._lock:
            self._refresh_for_durable_backend()
            session = self._sessions.setdefault(key, {})
            session.update(kwargs)
            session['_last_access'] = time.time()
            self._persist()
            return session

    def pop(self, key: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            self._refresh_for_durable_backend()
            removed = self._sessions.pop(key, None)
            if removed is not None:
                self._persist()
            return removed

    def setdefault(self, key: str, default: Dict[str, Any] | None = None) -> Dict[str, Any]:
        with self._lock:
            self._refresh_for_durable_backend()
            if key not in self._sessions:
                self._sessions[key] = default or {}
                self._persist()
            return self._sessions[key]

    # -- internal persistence ------------------------------------------------

    def _refresh_for_durable_backend(self) -> None:
        if settings.teams_state_backend == 'azure_blob':
            self._load()

    def _load(self) -> None:
        try:
            data = self._backend.load()
            if not isinstance(data, dict):
                data = {}
            cutoff = time.time() - _SESSION_TTL_SECONDS
            self._sessions = {
                k: v for k, v in data.items()
                if isinstance(v, dict) and float(v.get('_last_access', time.time())) > cutoff
            }
        except (json.JSONDecodeError, OSError, ValueError) as exc:
            logger.warning('Failed to load sessions: %s', exc)
            self._sessions = {}

    def _persist(self) -> None:
        try:
            self._backend.save(self._sessions)
        except Exception as exc:
            logger.warning('Failed to persist sessions: %s', exc)


class UserPreferenceStore:
    """Thread-safe, durable per-user preference store."""

    def __init__(self, storage_path: Path):
        self._lock = threading.Lock()
        self._prefs: Dict[str, Dict[str, Any]] = {}
        self._backend = _build_backend(storage_path, settings.teams_preference_blob_name)
        self._load()

    def get(self, user_id: str, name: str, default: Any = None) -> Any:
        with self._lock:
            return self._prefs.get(user_id, {}).get(name, default)

    def set(self, user_id: str, name: str, value: Any) -> None:
        with self._lock:
            self._refresh_for_durable_backend()
            user_prefs = self._prefs.setdefault(user_id, {})
            user_prefs[name] = value
            self._persist()

    def get_all(self, user_id: str) -> Dict[str, Any]:
        with self._lock:
            return dict(self._prefs.get(user_id, {}))

    def _refresh_for_durable_backend(self) -> None:
        if settings.teams_state_backend == 'azure_blob':
            self._load()

    def _load(self) -> None:
        try:
            data = self._backend.load()
            self._prefs = data if isinstance(data, dict) else {}
        except (json.JSONDecodeError, OSError, ValueError) as exc:
            logger.warning('Failed to load preferences: %s', exc)
            self._prefs = {}

    def _persist(self) -> None:
        try:
            self._backend.save(self._prefs)
        except Exception as exc:
            logger.warning('Failed to persist preferences: %s', exc)
