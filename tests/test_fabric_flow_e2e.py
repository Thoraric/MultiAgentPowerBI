"""End-to-end test of the Fabric PBIR → PBIP → PBIR round-trip flow.

Verifies that:
1. _ensure_report_pages() correctly converts PBIR sections to PBIP pages
2. create_visual() can add a visual to the converted pages
3. _sync_pages_to_report_json() merges pages back into report.json sections
"""

import base64
import json
import shutil
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest


# ── Sample Fabric report.json in PBIR format ────────────────────────────
SAMPLE_REPORT_JSON = {
    'config': '{}',
    'filters': '[]',
    'layoutOptimization': 0,
    'resourcePackages': [],
    'sections': [
        {
            'name': 'ReportSection1',
            'displayName': 'Overview',
            'displayOption': 1,
            'height': 720.0,
            'width': 1280.0,
            'visualContainers': [],
        }
    ],
    'theme': 'default',
}

SAMPLE_DEFINITION_PBIR = json.dumps({
    'version': '4.0',
    'datasetReference': {
        'byConnection': {
            'connectionString': None,
            'pbiServiceModelId': None,
            'pbiModelVirtualServerName': 'sobe_wowvirtualserver',
            'pbiModelDatabaseName': '00000000-0000-0000-0000-000000000000',
            'name': 'EntityDataSource',
            'connectionType': 'pbiServiceXmlaStyleLive',
        }
    },
})

SAMPLE_TMDL_TABLE = """table DimDoctor
\tlineageTag: aaa-bbb

\tcolumn doctorid
\t\tdataType: int64
\t\tlineageTag: ccc

\tcolumn doctorname
\t\tdataType: string
\t\tlineageTag: ddd

\tcolumn specialization
\t\tdataType: string
\t\tlineageTag: eee
"""

SAMPLE_TMDL_MODEL = """model Model
\tculture: en-US
"""

SAMPLE_TMDL_DB = """database 'test'
"""


def _build_fabric_parts(report_name: str):
    """Build the Fabric definition parts as they come from the API."""
    report_parts = [
        {
            'path': 'definition.pbir',
            'payload': base64.b64encode(SAMPLE_DEFINITION_PBIR.encode()).decode(),
            'payloadType': 'InlineBase64',
        },
        {
            'path': 'report.json',
            'payload': base64.b64encode(json.dumps(SAMPLE_REPORT_JSON).encode()).decode(),
            'payloadType': 'InlineBase64',
        },
    ]
    model_parts = [
        {
            'path': 'definition/tables/DimDoctor.tmdl',
            'payload': base64.b64encode(SAMPLE_TMDL_TABLE.encode()).decode(),
            'payloadType': 'InlineBase64',
        },
        {
            'path': 'definition/model.tmdl',
            'payload': base64.b64encode(SAMPLE_TMDL_MODEL.encode()).decode(),
            'payloadType': 'InlineBase64',
        },
        {
            'path': 'definition/database.tmdl',
            'payload': base64.b64encode(SAMPLE_TMDL_DB.encode()).decode(),
            'payloadType': 'InlineBase64',
        },
    ]
    return report_parts, model_parts


def _setup_temp_project(report_name: str = 'TestReport'):
    """Create a temp directory mimicking the Fabric pull output."""
    report_parts, model_parts = _build_fabric_parts(report_name)
    temp_dir = Path(tempfile.mkdtemp(prefix='test-fabric-'))
    project_dir = temp_dir / report_name
    project_dir.mkdir()

    # Write report files
    report_dir = project_dir / f'{report_name}.Report'
    for part in report_parts:
        part_path = report_dir / part['path']
        part_path.parent.mkdir(parents=True, exist_ok=True)
        part_path.write_bytes(base64.b64decode(part['payload']))

    # Write semantic model files
    model_dir = project_dir / f'{report_name}.SemanticModel'
    for part in model_parts:
        part_path = model_dir / part['path']
        part_path.parent.mkdir(parents=True, exist_ok=True)
        part_path.write_bytes(base64.b64decode(part['payload']))

    return temp_dir, project_dir, report_dir


class TestPbirToPbipConversion:
    """Test the PBIR ↔ PBIP round-trip conversion."""

    def test_ensure_report_pages_creates_pages_from_sections(self):
        """_ensure_report_pages should convert PBIR sections to PBIP pages."""
        from src.teams.services import ServiceRunner

        runner = ServiceRunner.__new__(ServiceRunner)
        temp_dir, project_dir, report_dir = _setup_temp_project()
        try:
            runner._ensure_report_pages(report_dir)

            pages_json = report_dir / 'definition' / 'pages' / 'pages.json'
            assert pages_json.exists(), 'pages.json was not created'

            payload = json.loads(pages_json.read_text(encoding='utf-8'))
            page_order = payload.get('pageOrder', [])
            assert len(page_order) == 1
            assert page_order[0] == 'ReportSection1'

            page_dir = report_dir / 'definition' / 'pages' / 'ReportSection1'
            assert page_dir.exists()

            page_meta = json.loads((page_dir / 'page.json').read_text(encoding='utf-8'))
            assert page_meta['displayName'] == 'Overview'
            assert page_meta['height'] == 720.0
            assert page_meta['width'] == 1280.0

            assert (page_dir / 'visuals').exists()
        finally:
            shutil.rmtree(temp_dir)

    def test_ensure_report_pages_preserves_existing_visuals(self):
        """Existing visuals in sections should be extracted to PBIP format."""
        from src.teams.services import ServiceRunner

        runner = ServiceRunner.__new__(ServiceRunner)

        # Add a visual to the section
        report_json = dict(SAMPLE_REPORT_JSON)
        report_json['sections'] = [
            {
                **SAMPLE_REPORT_JSON['sections'][0],
                'visualContainers': [
                    {
                        'name': 'existingVisual1',
                        'position': {'x': 0, 'y': 0, 'width': 300, 'height': 200},
                        'visual': {'visualType': 'pieChart'},
                    }
                ],
            }
        ]

        temp_dir = Path(tempfile.mkdtemp(prefix='test-fabric-'))
        try:
            report_dir = temp_dir / 'Test.Report'
            report_dir.mkdir(parents=True)
            (report_dir / 'report.json').write_text(json.dumps(report_json), encoding='utf-8')

            runner._ensure_report_pages(report_dir)

            visual_json = (
                report_dir / 'definition' / 'pages' / 'ReportSection1'
                / 'visuals' / 'existingVisual1' / 'visual.json'
            )
            assert visual_json.exists(), 'Existing visual was not extracted'
            vc = json.loads(visual_json.read_text(encoding='utf-8'))
            assert vc['visual']['visualType'] == 'pieChart'
        finally:
            shutil.rmtree(temp_dir)

    def test_create_visual_works_after_ensure_pages(self):
        """create_visual should succeed after _ensure_report_pages converts the format."""
        from src.report_editor.service import ReportEditorService
        from src.teams.services import ServiceRunner

        runner = ServiceRunner.__new__(ServiceRunner)
        temp_dir, project_dir, report_dir = _setup_temp_project()
        try:
            runner._ensure_report_pages(report_dir)

            editor = ReportEditorService()
            result = editor.create_visual(
                project_root=str(project_dir),
                visual_type='pie chart',
                fields={'category': 'doctorname'},
                table_name='DimDoctor',
            )

            assert result['status'] == 'completed'
            assert result['visual_type'] == 'pieChart'
            assert 'doctorname' in str(result.get('bound_fields', []))

            # Verify visual.json was created in pages structure
            pages_dir = report_dir / 'definition' / 'pages'
            visual_files = list(pages_dir.rglob('visual.json'))
            assert len(visual_files) == 1
        finally:
            shutil.rmtree(temp_dir)

    def test_sync_pages_to_report_json(self):
        """_sync_pages_to_report_json should merge visuals back into report.json."""
        from src.report_editor.service import ReportEditorService
        from src.teams.services import ServiceRunner

        runner = ServiceRunner.__new__(ServiceRunner)
        temp_dir, project_dir, report_dir = _setup_temp_project()
        try:
            runner._ensure_report_pages(report_dir)

            editor = ReportEditorService()
            editor.create_visual(
                project_root=str(project_dir),
                visual_type='pie chart',
                fields={'category': 'doctorname'},
                table_name='DimDoctor',
            )

            ServiceRunner._sync_pages_to_report_json(report_dir)

            # Pages directory should be removed
            pages_dir = report_dir / 'definition' / 'pages'
            assert not pages_dir.exists(), 'Pages directory should be cleaned up'

            # report.json should have the new visual
            rj = json.loads((report_dir / 'report.json').read_text(encoding='utf-8'))
            sections = rj.get('sections', [])
            assert len(sections) == 1
            assert sections[0]['name'] == 'ReportSection1'
            assert sections[0]['displayName'] == 'Overview'

            containers = sections[0].get('visualContainers', [])
            assert len(containers) == 1, f'Expected 1 visual, got {len(containers)}'
            # After PBIP→PBIR conversion, config is a JSON string
            config = json.loads(containers[0]['config'])
            assert config['singleVisual']['visualType'] == 'pieChart'

            # prototypeQuery must be at config root, not inside singleVisual
            assert 'prototypeQuery' in config, 'prototypeQuery should be at config root level'
            assert 'prototypeQuery' not in config['singleVisual'], \
                'prototypeQuery must NOT be nested inside singleVisual'
            pq = config['prototypeQuery']
            assert 'From' in pq and 'Select' in pq, 'prototypeQuery must have From and Select'

            # query field must be valid JSON (not '""')
            query_raw = containers[0].get('query', '')
            assert query_raw != '""', 'query must not be double-quoted empty string'
            if query_raw:
                query_parsed = json.loads(query_raw)
                assert 'Commands' in query_parsed

            # dataTransforms should not be present (removed as malformed)
            assert containers[0].get('dataTransforms') != '""', \
                'dataTransforms must not be double-quoted empty string'
        finally:
            shutil.rmtree(temp_dir)

    def test_full_round_trip_parts(self):
        """The full round-trip should produce valid Fabric parts for pushing."""
        from src.report_editor.service import ReportEditorService
        from src.teams.services import ServiceRunner

        runner = ServiceRunner.__new__(ServiceRunner)
        temp_dir, project_dir, report_dir = _setup_temp_project()
        try:
            # Convert PBIR → PBIP
            runner._ensure_report_pages(report_dir)

            # Add visual
            editor = ReportEditorService()
            editor.create_visual(
                project_root=str(project_dir),
                visual_type='bar chart',
                fields={'category': 'specialization'},
                table_name='DimDoctor',
            )

            # Convert PBIP → PBIR
            ServiceRunner._sync_pages_to_report_json(report_dir)

            # Collect parts
            parts = ServiceRunner._collect_fabric_parts(report_dir)
            paths = [p['path'] for p in parts]

            # Should contain report.json and definition.pbir but NOT definition/pages/*
            assert 'report.json' in paths
            assert 'definition.pbir' in paths
            assert not any('pages/' in p for p in paths), (
                f'Pages files should not be in parts: {paths}'
            )

            # Verify report.json content in parts
            rj_part = next(p for p in parts if p['path'] == 'report.json')
            rj = json.loads(base64.b64decode(rj_part['payload']))
            assert len(rj['sections'][0]['visualContainers']) == 1
        finally:
            shutil.rmtree(temp_dir)


    def test_create_visual_with_brand_style(self):
        """create_visual with style= should produce visual.json with objects."""
        from src.report_editor.service import ReportEditorService
        from src.teams.services import ServiceRunner

        runner = ServiceRunner.__new__(ServiceRunner)
        temp_dir, project_dir, report_dir = _setup_temp_project()
        try:
            runner._ensure_report_pages(report_dir)

            brand_style = {
                'colors': ['#1B3A5C', '#2AA198', '#E85D3A'],
                'title_font': 'Segoe UI Semibold',
                'title_size': 12,
                'title_color': '#0D1B2A',
                'legend_position': 'Bottom',
                'legend_font': 'Segoe UI',
                'legend_size': 9,
                'legend_color': '#555555',
                'axis_label_font': 'Segoe UI',
                'axis_label_size': 9,
                'axis_label_color': '#555555',
                'data_label_show': False,
                'data_label_color': '#0D1B2A',
                'data_label_size': 9,
            }

            editor = ReportEditorService()
            result = editor.create_visual(
                project_root=str(project_dir),
                visual_type='pie chart',
                fields={'category': 'doctorname'},
                table_name='DimDoctor',
                style=brand_style,
            )

            assert result['style_applied'] is True

            # Read the generated visual.json
            pages_dir = report_dir / 'definition' / 'pages'
            visual_files = list(pages_dir.rglob('visual.json'))
            # Find the newly created visual (not the pre-existing one)
            new_visual = None
            for vf in visual_files:
                vdata = json.loads(vf.read_text(encoding='utf-8'))
                if vdata.get('visual', {}).get('objects'):
                    new_visual = vdata
                    break
            assert new_visual is not None, 'Visual with objects not found'

            objects = new_visual['visual']['objects']
            # Verify title formatting
            assert 'title' in objects
            assert "'Segoe UI Semibold'" in json.dumps(objects['title'])
            # Verify legend formatting
            assert 'legend' in objects
            assert "'Bottom'" in json.dumps(objects['legend'])
            # Verify color palette
            assert 'dataPoint' in objects
            assert len(objects['dataPoint']) == 3
            # Verify data labels on pie chart are enabled
            assert 'labels' in objects
            labels_str = json.dumps(objects['labels'])
            assert '"true"' in labels_str  # pie charts auto-enable data labels

            # Verify objects survive PBIP→PBIR conversion
            ServiceRunner._sync_pages_to_report_json(report_dir)
            rj = json.loads((report_dir / 'report.json').read_text(encoding='utf-8'))
            container = rj['sections'][0]['visualContainers'][-1]
            config = json.loads(container['config'])
            assert 'objects' in config['singleVisual']
            assert 'title' in config['singleVisual']['objects']
        finally:
            shutil.rmtree(temp_dir)


    def test_dynamic_grid_positions_beyond_four(self):
        """Grid layout should place 6+ visuals without overlap."""
        from src.report_editor.service import ReportEditorService

        positions = [ReportEditorService._compute_grid_position(i) for i in range(8)]

        # No two visuals should share the same (x, y)
        coords = [(p['x'], p['y']) for p in positions]
        assert len(set(coords)) == len(coords), f'Overlapping positions: {coords}'

        # All visuals should stay within page bounds
        for i, p in enumerate(positions):
            assert p['x'] >= 0, f'Visual {i} x={p["x"]} out of bounds'
            assert p['y'] >= 0, f'Visual {i} y={p["y"]} out of bounds'
            assert p['x'] + p['width'] <= 1280, f'Visual {i} exceeds page width'

        # First row should be taller than subsequent rows
        assert positions[0]['height'] > positions[4]['height']

    def test_create_visual_with_title(self):
        """create_visual with title= should set the title text in objects."""
        from src.report_editor.service import ReportEditorService
        from src.teams.services import ServiceRunner

        runner = ServiceRunner.__new__(ServiceRunner)
        temp_dir, project_dir, report_dir = _setup_temp_project()
        try:
            runner._ensure_report_pages(report_dir)

            editor = ReportEditorService()
            result = editor.create_visual(
                project_root=str(project_dir),
                visual_type='bar chart',
                fields={'category': 'specialization'},
                table_name='DimDoctor',
                title='Doctors by Specialization',
            )

            # Read the generated visual.json
            pages_dir = report_dir / 'definition' / 'pages'
            visual_files = list(pages_dir.rglob('visual.json'))
            new_visual = None
            for vf in visual_files:
                vdata = json.loads(vf.read_text(encoding='utf-8'))
                if vdata.get('visual', {}).get('objects', {}).get('title'):
                    new_visual = vdata
                    break
            assert new_visual is not None, 'Visual with title not found'

            title_props = new_visual['visual']['objects']['title'][0]['properties']
            assert "'Doctors by Specialization'" in json.dumps(title_props['text'])
        finally:
            shutil.rmtree(temp_dir)

    def test_write_report_theme(self):
        """write_report_theme should create theme file and update report.json."""
        from src.report_editor.service import ReportEditorService
        from src.teams.services import ServiceRunner

        runner = ServiceRunner.__new__(ServiceRunner)
        temp_dir, project_dir, report_dir = _setup_temp_project()
        try:
            style = {
                'colors': ['#1B3A5C', '#2AA198', '#E85D3A'],
                'title_font': 'Segoe UI Semibold',
                'title_size': 12,
                'title_color': '#0D1B2A',
                'legend_position': 'Bottom',
            }
            ReportEditorService.write_report_theme(report_dir, style)

            # Theme file should exist
            theme_path = report_dir / 'StaticResources' / 'SharedResources' / 'BaseThemes' / 'CL0001.json'
            assert theme_path.exists(), 'Theme file not created'

            theme = json.loads(theme_path.read_text(encoding='utf-8'))
            assert theme['name'] == 'BrandTheme'
            assert theme['dataColors'] == ['#1B3A5C', '#2AA198', '#E85D3A']
            assert theme['foreground'] == '#0D1B2A'

            # report.json should reference the theme
            rj = json.loads((report_dir / 'report.json').read_text(encoding='utf-8'))
            assert rj.get('theme', {}).get('name') == 'CL0001'
        finally:
            shutil.rmtree(temp_dir)

    def test_rollback_snapshot_save_and_restore(self):
        """Rollback should save parts and be restorable."""
        from src.teams.services import ServiceRunner

        runner = ServiceRunner.__new__(ServiceRunner)
        runner._sessions = MagicMock()
        runner._graph = MagicMock()
        runner._messenger = None
        runner._skill_library = None
        runner._report_cache = {}

        # Mock session store
        session_data = {}

        def mock_update(key, **kwargs):
            for k, v in kwargs.items():
                session_data.setdefault(key, {})[k] = v

        def mock_get(key):
            return session_data.get(key, {})

        runner._sessions.update = mock_update
        runner._sessions.get = mock_get

        # Save snapshot
        fake_parts = [{'path': 'report.json', 'payload': 'dGVzdA==', 'payloadType': 'InlineBase64'}]
        runner._save_rollback_snapshot(
            'test-session', 'ws-123', 'rpt-456', 'MyReport', fake_parts,
        )

        # Check snapshot was saved
        snapshot_path = session_data.get('test-session', {}).get('last_artifacts', {}).get('rollback_snapshot_path', '')
        assert snapshot_path and Path(snapshot_path).exists()

        # Mock the graph push for rollback
        runner._graph.push_fabric_item_definition.return_value = None

        # Update session so rollback can find it
        session_data['test-session'] = {
            'last_artifacts': session_data['test-session']['last_artifacts'],
        }

        result = runner.rollback_last_change('test-session')
        assert 'rolled back' in result.lower()
        runner._graph.push_fabric_item_definition.assert_called_once()

        # Snapshot should be cleaned up
        assert not Path(snapshot_path).exists()

        # Clean up
        snapshot_dir = Path(snapshot_path).parent.parent
        if snapshot_dir.exists():
            shutil.rmtree(snapshot_dir, ignore_errors=True)


    def test_add_bar_chart_full_round_trip_pushed_to_fabric(self):
        """Simulate the EXACT user scenario: report has a pie chart, user asks
        for a bar chart next to it.  Verify the pushed parts contain BOTH visuals.

        This test runs the full pipeline:
        1. Start with a PBIR report.json that has one existing pie chart
        2. _ensure_report_pages  (PBIR → PBIP)
        3. create_visual  (adds bar chart)
        4. _sync_pages_to_report_json  (PBIP → PBIR)
        5. _collect_fabric_parts  (read files for push)
        6. Inspect the final report.json — must have 2 visualContainers
        """
        from src.report_editor.service import ReportEditorService
        from src.teams.services import ServiceRunner

        # Build a report that already has one pie chart (PBIR format)
        existing_pie = {
            'x': 20.0, 'y': 20.0, 'z': 0.0,
            'width': 610.0, 'height': 360.0,
            'config': json.dumps({
                'name': 'existingPie',
                'layouts': [{'id': 0, 'position': {
                    'x': 20.0, 'y': 20.0, 'z': 0.0,
                    'width': 610.0, 'height': 360.0,
                }}],
                'singleVisual': {
                    'visualType': 'pieChart',
                    'projections': {
                        'Category': [{'queryRef': 'DimDoctor.specialization'}],
                        'Y': [{'queryRef': 'Sum(DimDoctor.doctorid)'}],
                    },
                },
                'prototypeQuery': {
                    'From': [{'Name': 'a', 'Entity': 'DimDoctor', 'Type': 0}],
                    'Select': [
                        {'Column': {'Expression': {'SourceRef': {'Source': 'a'}}, 'Property': 'specialization'}, 'Name': 'DimDoctor.specialization'},
                        {'Aggregation': {'Expression': {'Column': {'Expression': {'SourceRef': {'Source': 'a'}}, 'Property': 'doctorid'}}, 'Function': 0}, 'Name': 'Sum(DimDoctor.doctorid)'},
                    ],
                },
            }),
            'filters': '[]',
            'query': json.dumps({'Commands': [{'SemanticQueryDataShapeCommand': {
                'Query': {
                    'From': [{'Name': 'a', 'Entity': 'DimDoctor', 'Type': 0}],
                    'Select': [
                        {'Column': {'Expression': {'SourceRef': {'Source': 'a'}}, 'Property': 'specialization'}, 'Name': 'DimDoctor.specialization'},
                        {'Aggregation': {'Expression': {'Column': {'Expression': {'SourceRef': {'Source': 'a'}}, 'Property': 'doctorid'}}, 'Function': 0}, 'Name': 'Sum(DimDoctor.doctorid)'},
                    ],
                },
                'Binding': {'Primary': {'Groupings': [{'Projections': [0, 1]}]}, 'DataReduction': {'DataVolume': 4, 'Primary': {'Top': {'Count': 1000}}}, 'Version': 1},
            }}]}),
        }

        report_with_pie = dict(SAMPLE_REPORT_JSON)
        report_with_pie['sections'] = [{
            'name': 'ReportSection1',
            'displayName': 'Page 1',
            'displayOption': 1,
            'height': 720.0,
            'width': 1280.0,
            'visualContainers': [existing_pie],
        }]

        # Create temp project
        temp_dir = Path(tempfile.mkdtemp(prefix='test-bar-'))
        try:
            project_dir = temp_dir / 'xzy'
            project_dir.mkdir()
            report_dir = project_dir / 'xzy.Report'
            report_dir.mkdir(parents=True)

            # Write report.json with existing pie chart
            (report_dir / 'report.json').write_text(
                json.dumps(report_with_pie, indent=2), encoding='utf-8',
            )
            (report_dir / 'definition.pbir').write_text(
                SAMPLE_DEFINITION_PBIR, encoding='utf-8',
            )

            # Write semantic model
            model_dir = project_dir / 'xzy.SemanticModel'
            tables_dir = model_dir / 'definition' / 'tables'
            tables_dir.mkdir(parents=True)
            (tables_dir / 'DimDoctor.tmdl').write_text(SAMPLE_TMDL_TABLE, encoding='utf-8')
            (model_dir / 'definition' / 'model.tmdl').write_text(SAMPLE_TMDL_MODEL, encoding='utf-8')

            # === Step 1: PBIR → PBIP ===
            runner = ServiceRunner.__new__(ServiceRunner)
            runner._ensure_report_pages(report_dir)

            # Verify existing pie chart was preserved
            pages_dir = report_dir / 'definition' / 'pages'
            page_dir = pages_dir / 'ReportSection1'
            visuals_dir = page_dir / 'visuals'
            existing_visuals = list(visuals_dir.glob('*/visual.json'))
            assert len(existing_visuals) == 1, (
                f'Expected 1 existing visual after ensure_pages, got {len(existing_visuals)}'
            )

            # Check the existing visual is the pie chart
            existing_data = json.loads(existing_visuals[0].read_text(encoding='utf-8'))
            # It should be in PBIR format (config is a string)
            assert isinstance(existing_data.get('config'), str), (
                'Existing visual should be in PBIR format (config as string)'
            )

            # === Step 2: Add bar chart ===
            editor = ReportEditorService()
            result = editor.create_visual(
                project_root=str(project_dir),
                visual_type='bar chart',
                fields={'category': 'specialization', 'y': 'doctorid'},
                table_name='DimDoctor',
            )
            assert result['status'] == 'completed'
            assert 'clusteredBarChart' in result.get('visual_type', '') or 'bar' in result.get('visual_type', '').lower()

            # Verify we now have 2 visuals in the pages directory
            visuals_after = list(visuals_dir.glob('*/visual.json'))
            assert len(visuals_after) == 2, (
                f'Expected 2 visuals after create_visual, got {len(visuals_after)}'
            )

            # === Step 3: PBIP → PBIR sync ===
            ServiceRunner._sync_pages_to_report_json(report_dir)

            # Pages directory should be cleaned up
            assert not pages_dir.exists(), 'Pages directory should be removed after sync'

            # === Step 4: Read the final report.json ===
            final_rj = json.loads(
                (report_dir / 'report.json').read_text(encoding='utf-8')
            )
            sections = final_rj.get('sections', [])
            assert len(sections) == 1, f'Expected 1 section, got {len(sections)}'

            containers = sections[0].get('visualContainers', [])
            assert len(containers) == 2, (
                f'CRITICAL: Expected 2 visualContainers after sync, got {len(containers)}. '
                f'The bar chart was lost during PBIP→PBIR conversion!'
            )

            # Identify which is pie and which is bar
            visual_types = []
            for c in containers:
                config = json.loads(c['config']) if isinstance(c.get('config'), str) else c.get('config', {})
                sv = config.get('singleVisual', {})
                vtype = sv.get('visualType', 'unknown')
                visual_types.append(vtype)

            assert 'pieChart' in visual_types, f'Pie chart missing from final output. Types: {visual_types}'
            assert any('bar' in vt.lower() or 'Bar' in vt for vt in visual_types), (
                f'Bar chart missing from final output. Types: {visual_types}'
            )

            # === Step 5: Collect parts (what would be pushed to Fabric) ===
            pushed_parts = ServiceRunner._collect_fabric_parts(report_dir)
            part_paths = [p['path'] for p in pushed_parts]
            assert 'report.json' in part_paths, f'report.json missing from pushed parts: {part_paths}'

            # Decode the pushed report.json and verify it has both visuals
            for part in pushed_parts:
                if part['path'] == 'report.json':
                    pushed_rj = json.loads(base64.b64decode(part['payload']))
                    pushed_containers = pushed_rj['sections'][0]['visualContainers']
                    assert len(pushed_containers) == 2, (
                        f'CRITICAL: Pushed report.json has {len(pushed_containers)} '
                        f'visualContainers, expected 2!'
                    )

                    # Verify bar chart has valid structure
                    for pc in pushed_containers:
                        config = json.loads(pc['config'])
                        assert 'singleVisual' in config
                        vt = config['singleVisual']['visualType']
                        if 'bar' in vt.lower() or 'Bar' in vt:
                            # This is our new bar chart — verify critical fields
                            assert 'prototypeQuery' in config, (
                                'Bar chart config missing prototypeQuery at root level'
                            )
                            assert 'prototypeQuery' not in config['singleVisual'], (
                                'prototypeQuery must not be nested inside singleVisual'
                            )
                            pq = config['prototypeQuery']
                            assert len(pq.get('From', [])) > 0, 'prototypeQuery.From is empty'
                            assert len(pq.get('Select', [])) > 0, 'prototypeQuery.Select is empty'

                            # Verify query field is valid JSON
                            query_raw = pc.get('query', '')
                            assert query_raw, 'Bar chart has empty query field'
                            query_parsed = json.loads(query_raw)
                            assert 'Commands' in query_parsed, 'query missing Commands'
                    break

            print('\n=== FULL ROUND-TRIP PASSED ===')
            print(f'Visual types in pushed report: {visual_types}')
            print(f'Parts pushed: {part_paths}')

        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)


    def test_add_visual_via_fabric_mock_full_flow(self):
        """Simulate _add_visual_via_fabric with mocked Graph client.

        This is the closest test to actual production: creates a ServiceRunner
        with mocked graph/session/messenger, calls add_visual_to_report, and
        inspects what gets pushed to Fabric.
        """
        from src.teams.services import ServiceRunner

        # Build PBIR parts as Fabric would return them (with existing pie chart)
        existing_pie = {
            'x': 20.0, 'y': 20.0, 'z': 0.0,
            'width': 610.0, 'height': 360.0,
            'config': json.dumps({
                'name': 'existingPie',
                'layouts': [{'id': 0, 'position': {
                    'x': 20.0, 'y': 20.0, 'z': 0.0,
                    'width': 610.0, 'height': 360.0,
                }}],
                'singleVisual': {
                    'visualType': 'pieChart',
                    'projections': {
                        'Category': [{'queryRef': 'DimDoctor.specialization'}],
                        'Y': [{'queryRef': 'Sum(DimDoctor.doctorid)'}],
                    },
                },
                'prototypeQuery': {
                    'From': [{'Name': 'a', 'Entity': 'DimDoctor', 'Type': 0}],
                    'Select': [],
                },
            }),
            'filters': '[]',
            'query': '',
        }

        report_json_with_pie = dict(SAMPLE_REPORT_JSON)
        report_json_with_pie['sections'] = [{
            'name': 'ReportSection1',
            'displayName': 'Page 1',
            'height': 720.0,
            'width': 1280.0,
            'visualContainers': [existing_pie],
        }]

        report_parts = [
            {
                'path': 'definition.pbir',
                'payload': base64.b64encode(SAMPLE_DEFINITION_PBIR.encode()).decode(),
                'payloadType': 'InlineBase64',
            },
            {
                'path': 'report.json',
                'payload': base64.b64encode(json.dumps(report_json_with_pie).encode()).decode(),
                'payloadType': 'InlineBase64',
            },
        ]
        model_parts = [
            {
                'path': 'definition/tables/DimDoctor.tmdl',
                'payload': base64.b64encode(SAMPLE_TMDL_TABLE.encode()).decode(),
                'payloadType': 'InlineBase64',
            },
            {
                'path': 'definition/model.tmdl',
                'payload': base64.b64encode(SAMPLE_TMDL_MODEL.encode()).decode(),
                'payloadType': 'InlineBase64',
            },
        ]

        # Build a ServiceRunner with mocked dependencies
        runner = ServiceRunner.__new__(ServiceRunner)
        runner._graph = MagicMock()
        runner._sessions = MagicMock()
        runner._messenger = MagicMock()
        runner._chat_agent = None  # No LLM — use auto field resolution
        runner._skill_library = None
        runner._report_cache = {}

        # Mock session: report already identified
        runner._sessions.get.return_value = {
            'last_artifacts': {
                'fabric_workspace_id': 'ws-123',
                'fabric_report_id': 'rpt-456',
                'fabric_report_name': 'xzy',
                'report_name': 'xzy',
                'fabric_dataset_id': 'ds-789',
            },
        }
        runner._sessions.update = MagicMock()

        # Mock Fabric API responses
        runner._graph.pull_fabric_item_definition.side_effect = [
            (report_parts, None),   # First call: pull report
            (model_parts, None),    # Second call: pull semantic model
            (report_parts, None),   # QC pull (if quality control runs)
        ]
        runner._graph.push_fabric_item_definition.return_value = None  # Push succeeds

        # Call add_visual_to_report (the entry point the router calls)
        result = runner.add_visual_to_report(
            session_key='test-session',
            visual_type='bar chart',
            fields={},  # Let auto-resolution pick fields
            report_name='xzy',
            instruction='I want a bar chart next to the pie chart with the same data',
        )

        # Verify the result indicates success
        assert 'Visual created' in result or 'visual created' in result.lower(), (
            f'Expected success message, got: {result}'
        )

        # Verify push was called
        assert runner._graph.push_fabric_item_definition.called, (
            'push_fabric_item_definition was never called!'
        )

        # Inspect what was pushed
        push_call = runner._graph.push_fabric_item_definition.call_args
        pushed_parts = push_call[0][3] if len(push_call[0]) > 3 else push_call[1].get('parts', [])

        # Find report.json in pushed parts
        pushed_report = None
        for part in pushed_parts:
            if part['path'] == 'report.json':
                pushed_report = json.loads(base64.b64decode(part['payload']))
                break

        assert pushed_report is not None, (
            f'report.json not found in pushed parts: {[p["path"] for p in pushed_parts]}'
        )

        containers = pushed_report['sections'][0]['visualContainers']

        assert len(containers) == 2, (
            f'CRITICAL: Expected 2 visualContainers in pushed report, '
            f'got {len(containers)}. The new visual was lost!'
        )


if __name__ == '__main__':
    pytest.main([__file__, '-v'])
