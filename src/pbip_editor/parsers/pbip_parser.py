import glob
import json
import os
import re
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Set

from config.pbip_config import pbip_config
from src.pbip_editor.models.pbip_models import (
    DataSource,
    Measure,
    PBIPProject,
    Relationship,
    Report,
    Table,
)


class PBIPParser:
    '''Parser for both legacy and TMDL-based Power BI PBIP projects.'''

    FILE_CONTENTS_PATTERN = re.compile(r'File\.Contents\("([^"]+)"\)')
    WEB_CONTENTS_PATTERN = re.compile(r'Web\.Contents\("([^"]+)"\)')
    SQL_DATABASE_PATTERN = re.compile(r'Sql\.Database\("([^"]+)",\s*"([^"]+)"\)')

    def __init__(self):
        self.pbip_config = pbip_config

    def parse(self, project_path: str) -> PBIPProject:
        if not os.path.exists(project_path):
            raise FileNotFoundError(f'PBIP project not found: {project_path}')

        root_path = self._resolve_project_root(project_path)
        project_name = os.path.basename(os.path.abspath(root_path))
        pbip_project = PBIPProject(
            name=project_name,
            path=root_path,
            created_date=self._safe_datetime(root_path, os.path.getctime),
            modified_date=self._safe_datetime(root_path, os.path.getmtime),
        )

        manifest_path = self._find_manifest(project_path)
        if manifest_path:
            pbip_project.metadata['format'] = 'pbip-modern'
            pbip_project.metadata['manifest_path'] = manifest_path
            self._parse_modern_project(pbip_project, manifest_path)
        else:
            pbip_project.metadata['format'] = 'pbip-legacy'
            self._parse_legacy_project(pbip_project, root_path)

        return pbip_project

    def _resolve_project_root(self, project_path: str) -> str:
        if os.path.isfile(project_path):
            return os.path.dirname(os.path.abspath(project_path))
        return os.path.abspath(project_path)

    def _find_manifest(self, project_path: str) -> Optional[str]:
        if os.path.isfile(project_path) and project_path.lower().endswith('.pbip'):
            return os.path.abspath(project_path)

        root_path = self._resolve_project_root(project_path)
        manifests = sorted(glob.glob(os.path.join(root_path, '*.pbip')))
        return os.path.abspath(manifests[0]) if manifests else None

    def _parse_legacy_project(self, project: PBIPProject, root_path: str) -> None:
        model_path = os.path.join(root_path, self.pbip_config.model_folder)
        if os.path.exists(model_path):
            self._parse_legacy_model(project, model_path)

        report_path = os.path.join(root_path, self.pbip_config.report_folder)
        if os.path.exists(report_path):
            self._parse_legacy_reports(project, report_path)

    def _parse_legacy_model(self, project: PBIPProject, model_path: str) -> None:
        bim_file = os.path.join(model_path, self.pbip_config.model_bim_file)
        if not os.path.exists(bim_file):
            return

        with open(bim_file, 'r', encoding='utf-8') as handle:
            model_data = json.load(handle)

        for ds_data in model_data.get('dataSources', []):
            project.data_sources.append(self._parse_data_source(ds_data))

        for table_data in model_data.get('tables', []):
            project.tables.append(self._parse_legacy_table(table_data))

        for rel_data in model_data.get('relationships', []):
            project.relationships.append(self._parse_relationship(rel_data))

    def _parse_legacy_reports(self, project: PBIPProject, report_path: str) -> None:
        report_file = os.path.join(report_path, self.pbip_config.report_json_file)
        if not os.path.exists(report_file):
            return

        with open(report_file, 'r', encoding='utf-8') as handle:
            report_data = json.load(handle)

        project.reports.append(
            Report(
                name=project.name,
                pages=report_data.get('pages', []),
                filters=report_data.get('filters', {}),
                metadata=report_data.get('metadata', {}),
            )
        )

    def _parse_modern_project(self, project: PBIPProject, manifest_path: str) -> None:
        with open(manifest_path, 'r', encoding='utf-8') as handle:
            manifest = json.load(handle)

        project.metadata['manifest'] = manifest
        root_path = os.path.dirname(manifest_path)
        report_paths: List[str] = []
        semantic_model_paths: Set[str] = set()

        for artifact in manifest.get('artifacts', []):
            report_rel_path = artifact.get('report', {}).get('path')
            if report_rel_path:
                report_path = os.path.normpath(os.path.join(root_path, report_rel_path))
                report_paths.append(report_path)
                semantic_model_path = self._resolve_semantic_model_path(report_path)
                if semantic_model_path:
                    semantic_model_paths.add(semantic_model_path)

        if not semantic_model_paths:
            for candidate in glob.glob(os.path.join(root_path, '*.SemanticModel')):
                semantic_model_paths.add(os.path.abspath(candidate))

        for semantic_model_path in sorted(semantic_model_paths):
            self._parse_semantic_model(project, semantic_model_path)

        for report_path in report_paths:
            self._parse_modern_report(project, report_path)

    def _resolve_semantic_model_path(self, report_path: str) -> Optional[str]:
        definition_path = os.path.join(report_path, 'definition.pbir')
        if not os.path.exists(definition_path):
            return None

        with open(definition_path, 'r', encoding='utf-8') as handle:
            definition = json.load(handle)

        dataset_path = definition.get('datasetReference', {}).get('byPath', {}).get('path')
        if not dataset_path:
            return None
        return os.path.abspath(os.path.normpath(os.path.join(report_path, dataset_path)))

    def _parse_semantic_model(self, project: PBIPProject, semantic_model_path: str) -> None:
        definition_root = os.path.join(semantic_model_path, 'definition')
        tables_path = os.path.join(definition_root, 'tables')
        external_bindings = project.metadata.setdefault('external_bindings', [])

        for table_file in sorted(glob.glob(os.path.join(tables_path, '*.tmdl'))):
            table = self._parse_tmdl_table(table_file)
            project.tables.append(table)
            for binding in self._extract_external_bindings(table_file):
                if binding not in external_bindings:
                    external_bindings.append(binding)

        relationships_file = os.path.join(definition_root, 'relationships.tmdl')
        if os.path.exists(relationships_file):
            for relationship in self._parse_tmdl_relationships(relationships_file):
                project.relationships.append(relationship)

        for binding in external_bindings:
            if not any(existing.connection_string == binding['location'] for existing in project.data_sources):
                project.data_sources.append(
                    DataSource(
                        name=binding['name'],
                        type=binding['type'],
                        connection_string=binding['location'],
                        metadata={'source_file': binding['source_file']},
                    )
                )

    def _parse_tmdl_table(self, table_file: str) -> Table:
        with open(table_file, 'r', encoding='utf-8') as handle:
            lines = handle.readlines()

        table_name = self._parse_identifier(lines[0].strip().split(' ', maxsplit=1)[1])
        table = Table(name=table_name, source='external-context')

        for line in lines[1:]:
            stripped = line.strip()
            if stripped.startswith('column '):
                column_name = self._parse_identifier(stripped[len('column '):])
                table.columns.append(column_name)
            elif stripped.startswith('measure '):
                measure_name, dax_expression = self._parse_measure_line(stripped)
                table.measures.append(Measure(name=measure_name, dax_expression=dax_expression))

        return table

    def _parse_modern_report(self, project: PBIPProject, report_path: str) -> None:
        report_name = os.path.basename(report_path)
        pages_file = os.path.join(report_path, 'definition', 'pages', 'pages.json')
        page_names: List[str] = []
        report_metadata: Dict[str, Any] = {'path': report_path, 'visual_types': []}

        if os.path.exists(pages_file):
            with open(pages_file, 'r', encoding='utf-8') as handle:
                pages_data = json.load(handle)

            for page_id in pages_data.get('pageOrder', []):
                page_json = os.path.join(report_path, 'definition', 'pages', page_id, 'page.json')
                if os.path.exists(page_json):
                    with open(page_json, 'r', encoding='utf-8') as handle:
                        page_definition = json.load(handle)
                    page_names.append(page_definition.get('displayName', page_id))
                else:
                    page_names.append(page_id)

                visuals_dir = os.path.join(report_path, 'definition', 'pages', page_id, 'visuals')
                for visual_json in glob.glob(os.path.join(visuals_dir, '*', 'visual.json')):
                    with open(visual_json, 'r', encoding='utf-8') as handle:
                        visual_definition = json.load(handle)
                    visual_type = visual_definition.get('visual', {}).get('visualType')
                    if visual_type:
                        report_metadata['visual_types'].append(visual_type)

        project.reports.append(Report(name=report_name, pages=page_names, metadata=report_metadata))

    def _parse_tmdl_relationships(self, relationships_file: str) -> Iterable[Relationship]:
        with open(relationships_file, 'r', encoding='utf-8') as handle:
            lines = [line.strip() for line in handle.readlines() if line.strip()]

        current: Dict[str, str] = {}
        for line in lines:
            if line.startswith('relationship '):
                if current:
                    yield self._relationship_from_tmdl(current)
                current = {'name': self._parse_identifier(line[len('relationship '):])}
            elif ':' in line and current:
                key, value = line.split(':', maxsplit=1)
                current[key.strip()] = value.strip()

        if current:
            yield self._relationship_from_tmdl(current)

    def _relationship_from_tmdl(self, payload: Dict[str, str]) -> Relationship:
        from_table, from_column = payload.get('fromColumn', '.').split('.', maxsplit=1)
        to_table, to_column = payload.get('toColumn', '.').split('.', maxsplit=1)
        return Relationship(
            name=payload['name'],
            from_table=from_table,
            from_column=from_column,
            to_table=to_table,
            to_column=to_column,
            cardinality=payload.get('cardinality', 'Many-to-One'),
            is_active=payload.get('isActive', 'true').lower() != 'false',
        )

    def _extract_external_bindings(self, file_path: str) -> List[Dict[str, str]]:
        with open(file_path, 'r', encoding='utf-8') as handle:
            content = handle.read()

        bindings: List[Dict[str, str]] = []
        for match in self.FILE_CONTENTS_PATTERN.finditer(content):
            bindings.append(
                {
                    'name': os.path.basename(match.group(1)),
                    'type': 'File',
                    'location': match.group(1),
                    'source_file': file_path,
                }
            )
        for match in self.WEB_CONTENTS_PATTERN.finditer(content):
            bindings.append(
                {
                    'name': match.group(1),
                    'type': 'Web',
                    'location': match.group(1),
                    'source_file': file_path,
                }
            )
        for match in self.SQL_DATABASE_PATTERN.finditer(content):
            bindings.append(
                {
                    'name': f'{match.group(1)}/{match.group(2)}',
                    'type': 'SQL',
                    'location': f'{match.group(1)}/{match.group(2)}',
                    'source_file': file_path,
                }
            )
        return bindings

    def _parse_data_source(self, ds_data: Dict[str, Any]) -> DataSource:
        return DataSource(
            name=ds_data.get('name', 'Unknown'),
            type=ds_data.get('type', 'Unknown'),
            connection_string=ds_data.get('connectionString'),
            query=ds_data.get('query'),
            metadata=ds_data.get('metadata', {}),
        )

    def _parse_legacy_table(self, table_data: Dict[str, Any]) -> Table:
        table = Table(
            name=table_data.get('name', 'Unknown'),
            source=table_data.get('source', ''),
            columns=table_data.get('columns', []),
            metadata=table_data.get('metadata', {}),
        )
        for measure_data in table_data.get('measures', []):
            table.measures.append(
                Measure(
                    name=measure_data.get('name', 'Unknown'),
                    dax_expression=measure_data.get('expression', ''),
                    description=measure_data.get('description'),
                    format_string=measure_data.get('formatString'),
                    hidden=measure_data.get('hidden', False),
                )
            )
        return table

    def _parse_relationship(self, rel_data: Dict[str, Any]) -> Relationship:
        return Relationship(
            name=rel_data.get('name', 'Unknown'),
            from_table=rel_data.get('fromTable', ''),
            from_column=rel_data.get('fromColumn', ''),
            to_table=rel_data.get('toTable', ''),
            to_column=rel_data.get('toColumn', ''),
            cardinality=rel_data.get('cardinality', 'Many-to-One'),
            is_active=rel_data.get('isActive', True),
        )

    def _parse_measure_line(self, stripped_line: str) -> Any:
        measure_body = stripped_line[len('measure '):]
        if '=' not in measure_body:
            return self._parse_identifier(measure_body), ''
        measure_name, expression = measure_body.split('=', maxsplit=1)
        return self._parse_identifier(measure_name.strip()), expression.strip()

    def _parse_identifier(self, raw_value: str) -> str:
        cleaned = raw_value.strip().strip("'")
        if cleaned.startswith('"') and cleaned.endswith('"'):
            cleaned = cleaned[1:-1]
        return cleaned

    def _safe_datetime(self, path: str, accessor) -> datetime:
        try:
            return datetime.fromtimestamp(accessor(path))
        except OSError:
            return datetime.now()

    def to_dict(self, project: PBIPProject) -> Dict[str, Any]:
        return {
            'name': project.name,
            'path': project.path,
            'version': project.version,
            'created_date': project.created_date.isoformat(),
            'modified_date': project.modified_date.isoformat(),
            'data_sources': [
                {
                    'name': ds.name,
                    'type': ds.type,
                    'connection_string': ds.connection_string,
                    'metadata': ds.metadata,
                }
                for ds in project.data_sources
            ],
            'tables': [
                {
                    'name': table.name,
                    'source': table.source,
                    'columns': table.columns,
                    'measures': [
                        {
                            'name': measure.name,
                            'dax_expression': measure.dax_expression,
                        }
                        for measure in table.measures
                    ],
                    'metadata': table.metadata,
                }
                for table in project.tables
            ],
            'relationships': [
                {
                    'name': relationship.name,
                    'from_table': relationship.from_table,
                    'from_column': relationship.from_column,
                    'to_table': relationship.to_table,
                    'to_column': relationship.to_column,
                    'cardinality': relationship.cardinality,
                }
                for relationship in project.relationships
            ],
            'reports': [
                {
                    'name': report.name,
                    'pages': report.pages,
                    'metadata': report.metadata,
                }
                for report in project.reports
            ],
            'metadata': project.metadata,
        }
