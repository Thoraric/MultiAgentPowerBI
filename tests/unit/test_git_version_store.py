import json
from pathlib import Path

from src.project_store.git_version_store import GitVersionStore


def _write_minimal_pbip_project(project_root: Path, measure_expression: str) -> None:
    project_root.mkdir(parents=True, exist_ok=True)
    (project_root / 'sample.pbip').write_text(
        json.dumps(
            {
                'version': '1.0',
                'artifacts': [{'report': {'path': 'sample.Report'}}],
            }
        ),
        encoding='utf-8',
    )
    (project_root / 'sample.Report').mkdir(exist_ok=True)
    semantic_model_dir = project_root / 'sample.SemanticModel' / 'definition' / 'tables'
    semantic_model_dir.mkdir(parents=True, exist_ok=True)
    (semantic_model_dir / 'Sales.tmdl').write_text(
        f'table Sales\n\tmeasure Total Sales = {measure_expression}\n',
        encoding='utf-8',
    )


def test_store_project_commits_without_system_git(tmp_path: Path):
    repo_root = tmp_path / 'repo'
    source_root = tmp_path / 'source'
    _write_minimal_pbip_project(source_root, 'SUM([Amount])')

    store = GitVersionStore(str(repo_root))

    first = store.store_project('demo', str(source_root))

    assert Path(first['managed_path']).exists()
    assert first['commit']
    assert store.list_versions('demo')[0]['message'] == 'Update PBIP project demo'

    managed_table = repo_root / 'projects' / 'demo' / 'sample.SemanticModel' / 'definition' / 'tables' / 'Sales.tmdl'
    managed_table.write_text('table Sales\n\tmeasure Total Sales = COUNTROWS(Sales)\n', encoding='utf-8')

    second_commit = store.commit_project('demo', 'Adjust measure')

    assert second_commit
    assert second_commit != first['commit']
    assert [version['message'] for version in store.list_versions('demo')] == [
        'Adjust measure',
        'Update PBIP project demo',
    ]
