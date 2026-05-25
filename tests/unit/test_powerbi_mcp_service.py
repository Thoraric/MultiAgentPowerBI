from pathlib import Path

from src.powerbi_mcp.service import PowerBIMCPService


def test_resolve_semantic_model_path_prefers_modern_pbip(tmp_path: Path):
    definition_path = tmp_path / 'Sample.SemanticModel' / 'definition'
    definition_path.mkdir(parents=True)

    service = PowerBIMCPService(foundry_client=None)

    resolved = service._resolve_semantic_model_path(str(tmp_path))

    assert resolved == definition_path


def test_resolve_semantic_model_path_falls_back_to_legacy_model(tmp_path: Path):
    legacy_model = tmp_path / 'Model'
    legacy_model.mkdir()

    service = PowerBIMCPService(foundry_client=None)

    resolved = service._resolve_semantic_model_path(str(tmp_path))

    assert resolved == legacy_model
