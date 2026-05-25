import json

from src.pbip_editor.parsers.pbip_parser import PBIPParser


def test_parse_modern_pbip_project(tmp_path):
    project_dir = tmp_path / 'modern_project'
    project_dir.mkdir()

    (project_dir / 'sample.pbip').write_text(
        json.dumps(
            {
                'version': '1.0',
                'artifacts': [{'report': {'path': 'sample.Report'}}],
            }
        ),
        encoding='utf-8',
    )

    report_dir = project_dir / 'sample.Report'
    (report_dir / 'definition' / 'pages' / 'page1' / 'visuals' / 'visual1').mkdir(parents=True)
    (report_dir / 'definition' / 'pages' / 'pages.json').write_text(
        json.dumps({'pageOrder': ['page1'], 'activePageName': 'page1'}),
        encoding='utf-8',
    )
    (report_dir / 'definition' / 'pages' / 'page1' / 'page.json').write_text(
        json.dumps({'displayName': 'Overview'}),
        encoding='utf-8',
    )
    (report_dir / 'definition' / 'pages' / 'page1' / 'visuals' / 'visual1' / 'visual.json').write_text(
        json.dumps({'visual': {'visualType': 'pieChart'}}),
        encoding='utf-8',
    )
    (report_dir / 'definition.pbir').write_text(
        json.dumps({'datasetReference': {'byPath': {'path': '../sample.SemanticModel'}}}),
        encoding='utf-8',
    )

    semantic_model_dir = project_dir / 'sample.SemanticModel' / 'definition' / 'tables'
    semantic_model_dir.mkdir(parents=True)
    (semantic_model_dir / 'Sales.tmdl').write_text(
        """table Sales
\tcolumn Amount
\tcolumn City
\tmeasure Total Sales = SUM([Amount])
\tpartition Sales = m
\t\tsource =
\t\t\tlet
\t\t\t    Source = Web.Contents(\"https://example.com/data.csv\")
\t\t\tin
\t\t\t    Source
""",
        encoding='utf-8',
    )
    relationships_file = project_dir / 'sample.SemanticModel' / 'definition' / 'relationships.tmdl'
    relationships_file.write_text(
        """relationship Sales_Date
\tfromColumn: Sales.Date
\ttoColumn: DateTable.Date
""",
        encoding='utf-8',
    )

    parser = PBIPParser()
    project = parser.parse(str(project_dir))

    assert project.metadata['format'] == 'pbip-modern'
    assert len(project.tables) == 1
    assert project.tables[0].name == 'Sales'
    assert project.tables[0].columns == ['Amount', 'City']
    assert project.reports[0].pages == ['Overview']
    assert project.data_sources[0].type == 'Web'
