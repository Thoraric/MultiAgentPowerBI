import json
from pathlib import Path
from typing import Any, Dict, List, Optional


class ProjectRegistry:
    '''Simple JSON-backed registry for managed PBIP projects.'''

    def __init__(self, registry_path: str):
        self.registry_path = Path(registry_path).resolve()
        self.registry_path.parent.mkdir(parents=True, exist_ok=True)

    def list_projects(self) -> List[Dict[str, Any]]:
        return list(self._read().values())

    def get_project(self, project_id: str) -> Optional[Dict[str, Any]]:
        return self._read().get(project_id)

    def upsert_project(self, project_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        data = self._read()
        data[project_id] = payload
        self._write(data)
        return payload

    def delete_project(self, project_id: str) -> None:
        data = self._read()
        if project_id in data:
            del data[project_id]
            self._write(data)

    def _read(self) -> Dict[str, Dict[str, Any]]:
        if not self.registry_path.exists():
            return {}
        with open(self.registry_path, 'r', encoding='utf-8') as handle:
            return json.load(handle)

    def _write(self, payload: Dict[str, Dict[str, Any]]) -> None:
        with open(self.registry_path, 'w', encoding='utf-8') as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
