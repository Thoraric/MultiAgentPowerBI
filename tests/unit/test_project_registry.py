import json

from src.project_store.registry import ProjectRegistry


def test_registry_upsert_and_read(tmp_path):
    registry = ProjectRegistry(str(tmp_path / 'registry.json'))
    payload = {'project_id': 'demo', 'display_name': 'Demo'}

    registry.upsert_project('demo', payload)

    assert registry.get_project('demo') == payload
    assert registry.list_projects() == [payload]
