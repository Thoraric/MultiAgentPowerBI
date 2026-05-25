import json
import re
import secrets
import shutil
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, List, Optional, Set


class ReportEditorService:
    '''Edits PBIR/PBIP report visuals directly for supported report-level changes.'''

    IDENTIFIER_PATTERN = re.compile(r"^'(?P<quoted>.+)'$|^(?P<bare>.+)$")

    VISUAL_TYPE_ALIASES = {
        'piechart': 'pieChart',
        'pie chart': 'pieChart',
        'pie': 'pieChart',
        'donutchart': 'donutChart',
        'donut chart': 'donutChart',
        'donut': 'donutChart',
        'doughnut chart': 'donutChart',
        'doughnut': 'donutChart',
        'bar chart': 'clusteredBarChart',
        'barchart': 'clusteredBarChart',
        'bar': 'clusteredBarChart',
        'clustered bar chart': 'clusteredBarChart',
        'stacked bar chart': 'stackedBarChart',
        'stacked barchart': 'stackedBarChart',
        'stacked bar': 'stackedBarChart',
        '100 stacked bar chart': 'hundredPercentStackedBarChart',
        '100% stacked bar chart': 'hundredPercentStackedBarChart',
        'column chart': 'clusteredColumnChart',
        'columnchart': 'clusteredColumnChart',
        'column': 'clusteredColumnChart',
        'clustered column chart': 'clusteredColumnChart',
        'stacked column chart': 'stackedColumnChart',
        'stacked columnchart': 'stackedColumnChart',
        'stacked column': 'stackedColumnChart',
        '100 stacked column chart': 'hundredPercentStackedColumnChart',
        '100% stacked column chart': 'hundredPercentStackedColumnChart',
        'line chart': 'lineChart',
        'linechart': 'lineChart',
        'line': 'lineChart',
        'area chart': 'areaChart',
        'areachart': 'areaChart',
        'area': 'areaChart',
        'waterfall chart': 'waterfallChart',
        'waterfallchart': 'waterfallChart',
        'waterfall': 'waterfallChart',
        'ribbon chart': 'ribbonChart',
        'ribbonchart': 'ribbonChart',
        'ribbon': 'ribbonChart',
    }
    REPORT_TERMS = (
        'chart',
        'chart type',
        'visual',
        'report',
        'page',
        'dashboard',
        'piechart',
        'pie chart',
        'barchart',
        'bar chart',
        'column chart',
        'line chart',
        'donut chart',
        'waterfall chart',
    )
    VISUAL_TYPE_LABELS = {
        'pieChart': 'pie chart',
        'donutChart': 'donut chart',
        'clusteredBarChart': 'bar chart',
        'stackedBarChart': 'stacked bar chart',
        'hundredPercentStackedBarChart': '100% stacked bar chart',
        'clusteredColumnChart': 'column chart',
        'stackedColumnChart': 'stacked column chart',
        'hundredPercentStackedColumnChart': '100% stacked column chart',
        'lineChart': 'line chart',
        'areaChart': 'area chart',
        'waterfallChart': 'waterfall chart',
        'ribbonChart': 'ribbon chart',
    }
    REQUIRED_ROLES = {
        'pieChart': ('Category', 'Y'),
        'donutChart': ('Category', 'Y'),
        'clusteredBarChart': ('Category', 'X'),
        'stackedBarChart': ('Category', 'X'),
        'hundredPercentStackedBarChart': ('Category', 'X'),
        'clusteredColumnChart': ('Category', 'Y'),
        'stackedColumnChart': ('Category', 'Y'),
        'hundredPercentStackedColumnChart': ('Category', 'Y'),
        'lineChart': ('Category', 'Y'),
        'areaChart': ('Category', 'Y'),
        'waterfallChart': ('Category', 'Y'),
        'ribbonChart': ('Category', 'Y'),
    }

    def is_report_instruction(self, instruction: str) -> bool:
        normalized = self._normalize_text(instruction)
        return any(term in normalized for term in self.REPORT_TERMS)

    def apply_instruction(self, project_root: str, instruction: str) -> Dict[str, Any]:
        report_root = self._resolve_report_root(project_root)
        visuals = self._collect_visuals(report_root)
        if not visuals:
            raise ValueError('No report visuals were found in this managed PBIP project.')

        plan = self._parse_chart_change_instruction(instruction, visuals)
        target_visuals = self._select_target_visuals(plan, visuals)
        model_index = self._load_model_index(project_root) if plan['axis_bindings'] else {}

        changed_visuals: List[Dict[str, Any]] = []
        warnings: List[str] = []
        resolved_axis_bindings: Dict[str, str] = {}
        for visual in target_visuals:
            changed, visual_warnings, visual_bindings, applied_visual = self._apply_visual_change(
                visual=visual,
                plan=plan,
                model_index=model_index,
            )
            if changed:
                changed_visuals.append(
                    {
                        'page_name': applied_visual['page_name'],
                        'visual_name': applied_visual['visual_name'],
                        'from_visual_type': visual['visual_type'],
                        'to_visual_type': plan['target_visual_type'],
                        'created': plan['create_new_visual'],
                    }
                )
                warnings.extend(visual_warnings)
                resolved_axis_bindings.update(visual_bindings)

        if not changed_visuals:
            raise ValueError(
                f'No visual changes were applied. The targeted visual is already a '
                f'{self._visual_type_label(plan["target_visual_type"])}.'
            )

        summary_targets = ', '.join(
            f'{item["page_name"]}/{item["visual_name"]}' for item in changed_visuals[:3]
        )
        binding_summary = self._binding_summary(resolved_axis_bindings or plan['axis_bindings'])
        action_word = 'Created' if plan['create_new_visual'] else 'Updated'
        return {
            'status': 'completed',
            'changed': True,
            'summary': (
                f'{action_word} {len(changed_visuals)} visual(s) as {plan["target_visual_type"]} '
                f'for {summary_targets}{binding_summary}.'
            ),
            'tool_trace': [
                {
                    'tool_name': 'report_visual_editor',
                    'arguments': {
                        'instruction': instruction,
                        'page_name': plan.get('page_name'),
                        'from_visual_type': plan.get('source_visual_type'),
                        'to_visual_type': plan['target_visual_type'],
                        'axis_bindings': plan['axis_bindings'],
                    },
                    'reason': 'Apply a direct PBIR report visual change in the managed PBIP report files.',
                    'result': {
                        'is_error': False,
                        'content': [
                            f'Changed {item["visual_name"]} on {item["page_name"]} '
                            f'from {item["from_visual_type"]} to {item["to_visual_type"]}.'
                            for item in changed_visuals[:5]
                        ],
                        'structured_content': {'changed_visuals': changed_visuals},
                    },
                }
            ],
            'remaining_risks': [
                'This pass only applies supported safe chart-type conversions. It preserves field assignments and rolls back automatically if the target visual would lose required field wells.',
                'It still does not redesign layout, titles, formatting, or add new visuals.',
                *warnings,
            ],
        }

    def _resolve_report_root(self, project_root: str) -> Path:
        root = Path(project_root).resolve()
        report_candidates = sorted(root.glob('*.Report'))
        if report_candidates:
            return report_candidates[0]
        raise FileNotFoundError('No PBIP report folder was found inside the managed project.')

    def _collect_visuals(self, report_root: Path) -> List[Dict[str, Any]]:
        pages_metadata_path = report_root / 'definition' / 'pages' / 'pages.json'
        page_order: List[str] = []
        if pages_metadata_path.exists():
            payload = json.loads(pages_metadata_path.read_text(encoding='utf-8'))
            page_order = list(payload.get('pageOrder') or [])

        visuals: List[Dict[str, Any]] = []
        for page_id in page_order:
            page_json_path = report_root / 'definition' / 'pages' / page_id / 'page.json'
            if not page_json_path.exists():
                continue

            page_payload = json.loads(page_json_path.read_text(encoding='utf-8'))
            page_name = page_payload.get('displayName') or page_payload.get('name') or page_id
            visuals_dir = page_json_path.parent / 'visuals'
            for visual_json in sorted(visuals_dir.glob('*/visual.json')):
                payload = json.loads(visual_json.read_text(encoding='utf-8'))
                visual = payload.get('visual') or {}
                visual_type = visual.get('visualType')
                if not visual_type:
                    continue
                visuals.append(
                    {
                        'page_id': page_id,
                        'page_name': page_name,
                        'visual_name': payload.get('name') or visual_json.parent.name,
                        'visual_type': visual_type,
                        'path': visual_json,
                    }
                )
        return visuals

    def _parse_chart_change_instruction(
        self,
        instruction: str,
        visuals: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        normalized = self._normalize_text(instruction)
        source_alias, target_alias = self._extract_chart_alias_pair(normalized)
        if not target_alias:
            raise ValueError(
                'I could not identify the target chart type from that request. Try mentioning the chart you want, '
                'like "waterfall chart", "stacked column chart", or "line chart".'
            )
        target_visual_type = self.VISUAL_TYPE_ALIASES[target_alias]
        source_visual_type = self.VISUAL_TYPE_ALIASES[source_alias] if source_alias else None
        page_name = self._extract_page_name(normalized, visuals)
        axis_bindings = self._extract_axis_bindings(instruction)
        wants_date_hierarchy = 'hierarchy' in normalized
        create_new_visual = self._is_create_instruction(normalized)

        if source_visual_type is None and len(visuals) != 1 and page_name is None:
            raise ValueError(
                'This project has multiple visuals. Please specify the current chart type or the page name so I know '
                'which visual to use as the template.'
            )

        return {
            'source_visual_type': source_visual_type,
            'target_visual_type': target_visual_type,
            'page_name': page_name,
            'axis_bindings': axis_bindings,
            'wants_date_hierarchy': wants_date_hierarchy,
            'create_new_visual': create_new_visual,
        }

    def _extract_chart_alias_pair(self, normalized_instruction: str) -> tuple[Optional[str], Optional[str]]:
        aliases = sorted(self.VISUAL_TYPE_ALIASES.keys(), key=len, reverse=True)
        alias_pattern = '|'.join(re.escape(alias) for alias in aliases)
        match = re.search(
            rf'(?P<source>{alias_pattern}).*?\b(?:to|into|as)\b.*?(?P<target>{alias_pattern})',
            normalized_instruction,
        )
        if match:
            return match.group('source'), match.group('target')

        from_match = re.search(
            rf'\bfrom\b.*?(?P<source>{alias_pattern}).*?\b(?:to|into|as)\b.*?(?P<target>{alias_pattern})',
            normalized_instruction,
        )
        if from_match:
            return from_match.group('source'), from_match.group('target')

        target_match = re.search(rf'\b(?:to|into|as)\b.*?(?P<target>{alias_pattern})', normalized_instruction)
        if target_match:
            return None, target_match.group('target')

        mentions = self._extract_chart_mentions(normalized_instruction)
        if not mentions:
            return None, None
        if len(mentions) == 1:
            return None, mentions[0]

        return mentions[0], mentions[-1]

    def _extract_chart_mentions(self, normalized_instruction: str) -> List[str]:
        aliases = sorted(self.VISUAL_TYPE_ALIASES.keys(), key=len, reverse=True)
        occupied: List[tuple[int, int]] = []
        mentions: List[tuple[int, str]] = []
        for alias in aliases:
            for match in re.finditer(rf'(?<!\w){re.escape(alias)}(?!\w)', normalized_instruction):
                span = match.span()
                if any(not (span[1] <= start or span[0] >= end) for start, end in occupied):
                    continue
                occupied.append(span)
                mentions.append((span[0], alias))

        mentions.sort(key=lambda item: item[0])
        return [alias for _, alias in mentions]

    def _extract_page_name(self, normalized_instruction: str, visuals: List[Dict[str, Any]]) -> Optional[str]:
        page_names = sorted({visual['page_name'] for visual in visuals}, key=len, reverse=True)
        for page_name in page_names:
            if self._normalize_text(page_name) in normalized_instruction:
                return page_name
        return None

    def _is_create_instruction(self, normalized_instruction: str) -> bool:
        return any(
            phrase in normalized_instruction
            for phrase in ('create ', 'add ', 'new ', 'another ', 'insert ')
        )

    def _select_target_visuals(
        self,
        plan: Dict[str, Any],
        visuals: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        source_visual_type = plan['source_visual_type']
        page_name = plan.get('page_name')

        if source_visual_type:
            candidates = [visual for visual in visuals if visual['visual_type'] == source_visual_type]
        else:
            candidates = list(visuals)
        if page_name:
            candidates = [visual for visual in candidates if visual['page_name'] == page_name]

        if not candidates:
            target_visual_type = plan['target_visual_type']
            already_targeted = [visual for visual in visuals if visual['visual_type'] == target_visual_type]
            if page_name:
                already_targeted = [
                    visual for visual in already_targeted if visual['page_name'] == page_name
                ]
            if len(already_targeted) == 1:
                location = f' on page "{page_name}"' if page_name else ''
                raise ValueError(
                    f'No {self._visual_type_label(source_visual_type)} visual was found'
                    f'{location}. '
                    f'The matching visual is already a {self._visual_type_label(target_visual_type)}.'
                )

            location = f' on page "{page_name}"' if page_name else ''
            raise ValueError(
                f'No {self._visual_type_label(source_visual_type)} visual was found{location} '
                'in the managed PBIP report.'
            )

        if len(candidates) > 1:
            if source_visual_type is None:
                candidate_pages = ', '.join(sorted({candidate['page_name'] for candidate in candidates}))
                raise ValueError(
                    'This project has multiple visuals, so I need either the current chart type or the page name. '
                    f'Available pages: {candidate_pages}.'
                )
            candidate_pages = ', '.join(sorted({candidate['page_name'] for candidate in candidates}))
            raise ValueError(
                f'This project has multiple {source_visual_type} visuals. Please specify the page name. '
                f'Available pages: {candidate_pages}.'
            )

        return candidates

    def _apply_visual_change(
        self,
        visual: Dict[str, Any],
        plan: Dict[str, Any],
        model_index: Dict[str, Any],
    ) -> tuple[bool, List[str], Dict[str, str], Dict[str, Any]]:
        visual_path = visual['path']
        target_visual_reference = visual
        if plan['create_new_visual']:
            target_visual_reference, visual_path = self._clone_visual(visual)

        payload = json.loads(visual_path.read_text(encoding='utf-8'))
        original_payload = deepcopy(payload)
        visual_payload = payload.setdefault('visual', {})
        current_visual_type = visual_payload.get('visualType')
        target_visual_type = plan['target_visual_type']
        axis_bindings = plan['axis_bindings']
        warnings: List[str] = []

        if current_visual_type == target_visual_type and not axis_bindings:
            if not plan['create_new_visual']:
                return False, warnings, {}, target_visual_reference

        if current_visual_type != target_visual_type:
            self._ensure_safe_conversion(current_visual_type, target_visual_type)

        query_state = ((visual_payload.get('query') or {}).setdefault('queryState', {}))
        field_snapshot = self._capture_field_snapshot(query_state)
        if current_visual_type != target_visual_type:
            visual_payload['visualType'] = target_visual_type
            self._remap_query_state(query_state, current_visual_type, target_visual_type)

        requested_bindings: Dict[str, Dict[str, str]] = {}
        resolved_bindings: Dict[str, str] = {}
        if axis_bindings:
            requested_bindings, resolved_bindings, warnings = self._apply_axis_bindings(
                query_state=query_state,
                target_visual_type=target_visual_type,
                axis_bindings=axis_bindings,
                model_index=model_index,
                wants_date_hierarchy=plan['wants_date_hierarchy'],
            )

        try:
            self._validate_visual_conversion(
                original_payload=original_payload,
                updated_payload=payload,
                source_visual_type=current_visual_type,
                target_visual_type=target_visual_type,
                field_snapshot=field_snapshot,
                requested_bindings=requested_bindings,
            )
        except ValueError:
            if plan['create_new_visual']:
                visual_path.unlink(missing_ok=True)
                visual_path.parent.rmdir()
            else:
                visual_path.write_text(json.dumps(original_payload, indent=2), encoding='utf-8')
            raise

        visual_path.write_text(json.dumps(payload, indent=2), encoding='utf-8')
        return True, warnings, resolved_bindings, target_visual_reference

    def _clone_visual(self, visual: Dict[str, Any]) -> tuple[Dict[str, Any], Path]:
        source_path: Path = visual['path']
        payload = json.loads(source_path.read_text(encoding='utf-8'))
        new_visual_id = secrets.token_hex(10)
        new_dir = source_path.parent.parent / new_visual_id
        new_dir.mkdir(parents=True, exist_ok=False)

        payload['name'] = new_visual_id
        position = payload.get('position') or {}
        width = float(position.get('width') or 320)
        height = float(position.get('height') or 240)
        position['x'] = float(position.get('x') or 0) + min(width + 24, 120)
        position['y'] = float(position.get('y') or 0) + min(height + 24, 80)
        payload['position'] = position

        new_visual_path = new_dir / 'visual.json'
        new_visual_path.write_text(json.dumps(payload, indent=2), encoding='utf-8')
        cloned_visual = dict(visual)
        cloned_visual['visual_name'] = new_visual_id
        cloned_visual['path'] = new_visual_path
        return cloned_visual, new_visual_path

    def _ensure_safe_conversion(
        self,
        source_visual_type: Optional[str],
        target_visual_type: str,
    ) -> None:
        if not source_visual_type:
            raise ValueError('The selected visual has no current visual type, so it cannot be safely converted.')
        if source_visual_type in self.REQUIRED_ROLES and target_visual_type in self.REQUIRED_ROLES:
            return

        raise ValueError(
            f'Changing a {self._visual_type_label(source_visual_type)} directly to a '
            f'{self._visual_type_label(target_visual_type)} is not enabled yet because this editor does not know '
            'that chart family well enough to preserve its field wells safely.'
        )

    def _remap_query_state(
        self,
        query_state: Dict[str, Any],
        source_visual_type: Optional[str],
        target_visual_type: str,
    ) -> None:
        source_value_role = self._value_role_for_visual_type(source_visual_type)
        target_value_role = self._value_role_for_visual_type(target_visual_type)
        if not source_value_role or not target_value_role or source_value_role == target_value_role:
            return

        source_bucket = query_state.get(source_value_role)
        target_bucket = query_state.get(target_value_role)

        if source_bucket and not self._role_has_projections(target_bucket):
            query_state[target_value_role] = deepcopy(source_bucket)
            target_bucket = query_state[target_value_role]
        elif source_bucket and target_bucket:
            target_bucket.setdefault('projections', [])
            if not target_bucket['projections']:
                target_bucket['projections'] = deepcopy(source_bucket.get('projections', []))

        if source_bucket:
            query_state.pop(source_value_role, None)

    def _validate_visual_conversion(
        self,
        original_payload: Dict[str, Any],
        updated_payload: Dict[str, Any],
        source_visual_type: Optional[str],
        target_visual_type: str,
        field_snapshot: Dict[str, Any],
        requested_bindings: Optional[Dict[str, Dict[str, str]]] = None,
    ) -> None:
        original_query_state = self._query_state(original_payload)
        updated_query_state = self._query_state(updated_payload)
        original_required_roles = self._required_roles_for_visual_type(source_visual_type)
        target_required_roles = self._required_roles_for_visual_type(target_visual_type)
        requested_bindings = requested_bindings or {}

        for role in target_required_roles:
            if not self._role_has_projections(updated_query_state.get(role)):
                raise ValueError(
                    f'The converted {self._visual_type_label(target_visual_type)} would be missing the required '
                    f'"{role}" field well, so the visual change was rolled back.'
                )

        if source_visual_type and not requested_bindings:
            source_value_role = self._value_role_for_visual_type(source_visual_type)
            target_value_role = self._value_role_for_visual_type(target_visual_type)
            if source_value_role and target_value_role:
                before_count = self._projection_count(original_query_state.get(source_value_role))
                after_count = self._projection_count(updated_query_state.get(target_value_role))
                if before_count and before_count != after_count:
                    raise ValueError(
                        'The conversion would change the number of value fields assigned to the visual, '
                        'so it was rolled back to avoid breaking the chart.'
                    )

        if not requested_bindings:
            category_before = self._projection_count(
                original_query_state.get(self._category_role_for_visual_type(source_visual_type))
            )
            category_after = self._projection_count(
                updated_query_state.get(self._category_role_for_visual_type(target_visual_type))
            )
            if category_before and category_before != category_after:
                raise ValueError(
                    'The conversion would change the number of category fields assigned to the visual, '
                    'so it was rolled back to avoid dropping fields.'
                )

            before_fields = field_snapshot['fields']
            after_fields = self._collect_field_refs(updated_query_state)
            if before_fields != after_fields:
                raise ValueError(
                    'The conversion would alter the set of fields referenced by the visual, '
                    'so it was rolled back to keep the chart reliable.'
                )

            before_total = field_snapshot['total_projection_count']
            after_total = self._total_projection_count(updated_query_state)
            if before_total != after_total:
                raise ValueError(
                    'The conversion would change the total number of field projections in the visual, '
                    'so it was rolled back.'
                )
        else:
            self._validate_requested_bindings(updated_query_state, requested_bindings)

        extra_roles = set(updated_query_state) - set(original_query_state)
        if extra_roles - set(target_required_roles):
            raise ValueError(
                'The conversion would introduce unexpected field wells, so it was rolled back.'
            )

        if not requested_bindings:
            missing_original_required = {
                role for role in original_required_roles if self._role_has_projections(original_query_state.get(role))
            } - {
                role for role in updated_query_state if self._role_has_projections(updated_query_state.get(role))
            }
            if missing_original_required and not self._value_role_transition_only(
                missing_original_required, source_visual_type, target_visual_type
            ):
                raise ValueError(
                    'The conversion would remove a required field assignment from the original visual, '
                    'so it was rolled back.'
                )

    def _capture_field_snapshot(self, query_state: Dict[str, Any]) -> Dict[str, Any]:
        return {
            'fields': self._collect_field_refs(query_state),
            'total_projection_count': self._total_projection_count(query_state),
        }

    def _load_model_index(self, project_root: str) -> Dict[str, Any]:
        root = Path(project_root).resolve()
        model_candidates = sorted(root.glob('*.SemanticModel'))
        if not model_candidates:
            raise FileNotFoundError('No PBIP semantic model folder was found inside the managed project.')

        tables_dir = model_candidates[0] / 'definition' / 'tables'
        model_index: Dict[str, Any] = {}
        for table_file in sorted(tables_dir.glob('*.tmdl')):
            table_name, columns = self._parse_table_tmdl(table_file)
            if not table_name or not columns:
                continue
            model_index[table_name] = {
                'table_name': table_name,
                'columns': columns,
            }
        return model_index

    def _parse_table_tmdl(self, table_file: Path) -> tuple[Optional[str], Dict[str, Dict[str, Any]]]:
        table_name: Optional[str] = None
        columns: Dict[str, Dict[str, Any]] = {}
        current_column: Optional[Dict[str, Any]] = None

        for line in table_file.read_text(encoding='utf-8').splitlines():
            stripped = line.strip()
            if stripped.startswith('table '):
                table_name = self._parse_identifier(stripped[len('table '):])
                current_column = None
                continue
            if stripped.startswith('column '):
                column_name = self._parse_identifier(stripped[len('column '):].split('=', 1)[0].strip())
                current_column = {
                    'name': column_name,
                    'data_type': None,
                    'summarize_by': None,
                    'has_variation': False,
                    'is_measure': False,
                }
                columns[self._normalize_field_name(column_name)] = current_column
                continue
            if stripped.startswith('measure '):
                measure_name = self._parse_identifier(stripped[len('measure '):].split('=', 1)[0].strip())
                current_column = {
                    'name': measure_name,
                    'data_type': None,
                    'summarize_by': None,
                    'has_variation': False,
                    'is_measure': True,
                }
                columns[self._normalize_field_name(measure_name)] = current_column
                continue
            if current_column is None:
                continue
            if stripped.startswith('dataType:'):
                current_column['data_type'] = stripped.split(':', 1)[1].strip()
            elif stripped.startswith('summarizeBy:'):
                current_column['summarize_by'] = stripped.split(':', 1)[1].strip()
            elif stripped.startswith('variation '):
                current_column['has_variation'] = True

        return table_name, columns

    def _parse_identifier(self, raw_value: str) -> str:
        value = raw_value.strip()
        match = self.IDENTIFIER_PATTERN.match(value)
        if not match:
            return value
        return (match.group('quoted') or match.group('bare') or '').strip()

    def _extract_axis_bindings(self, instruction: str) -> Dict[str, str]:
        bindings: Dict[str, str] = {}
        clauses = [
            clause.strip()
            for clause in re.split(r'(?i)\band\b|[.;\n]', instruction)
            if clause.strip()
        ]
        patterns = [
            re.compile(
                r'(?P<field>[\w\-_()]+(?:\s+[\w\-_()]+){0,5})\s+(?:for|to|on|is|as|=)\s+(?:the\s+)?(?P<axis>x|y|category|breakdown)\s*(?:axis)?\b',
                flags=re.IGNORECASE,
            ),
            re.compile(
                r'(?P<axis>x|y|category|breakdown)\s*(?:axis)?\s+(?:should\s+be|as|to|=)\s*(?P<field>[\w\s\-_()]+?)$',
                flags=re.IGNORECASE,
            ),
        ]
        for clause in clauses:
            for pattern in patterns:
                matches = list(pattern.finditer(clause))
                if not matches:
                    continue
                match = matches[-1]
                field_name = self._clean_field_phrase(match.group('field'))
                axis_name = match.group('axis').lower()
                if field_name:
                    bindings[axis_name] = field_name
                    break
        return bindings

    def _clean_field_phrase(self, field_phrase: str) -> str:
        cleaned = re.sub(
            r'^(please|can you|could you|would you|create|change|make|set|use|put|add|show|where|with|the|a|an)\s+',
            '',
            field_phrase.strip(' .,:;'),
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(
            r'\b(chart|visual|type|waterfall|bar|column|line|area|pie|donut|ribbon|stacked|clustered)\b',
            '',
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(
            r'^(please|can you|could you|would you|create|change|make|set|use|put|add|show|where|with|the|a|an)\s+',
            '',
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = ' '.join(cleaned.split())
        return cleaned

    def _apply_axis_bindings(
        self,
        query_state: Dict[str, Any],
        target_visual_type: str,
        axis_bindings: Dict[str, str],
        model_index: Dict[str, Any],
        wants_date_hierarchy: bool,
    ) -> tuple[Dict[str, Dict[str, str]], Dict[str, str], List[str]]:
        entity_name = self._infer_entity_name(query_state)
        if not entity_name:
            raise ValueError('I could not identify the table behind this visual, so I could not safely rebind fields.')
        table_info = model_index.get(entity_name)
        if not table_info:
            raise ValueError(
                f'I found the visual table "{entity_name}", but I could not resolve it in the semantic model.'
            )

        requested_bindings: Dict[str, Dict[str, str]] = {}
        resolved_bindings: Dict[str, str] = {}
        warnings: List[str] = []
        for axis_name, field_name in axis_bindings.items():
            role_name = self._role_for_axis(target_visual_type, axis_name)
            if not role_name:
                raise ValueError(
                    f'The {self._visual_type_label(target_visual_type)} does not have a supported "{axis_name}" axis '
                    'in this editor yet.'
                )

            column_info = self._resolve_column(table_info, field_name)
            query_state[role_name] = {
                'projections': [
                    self._build_projection(
                        entity_name=entity_name,
                        column_info=column_info,
                        role_name=role_name,
                    )
                ]
            }
            requested_bindings[role_name] = {
                'column_name': column_info['name'],
                'entity_name': entity_name,
            }
            resolved_bindings[axis_name] = column_info['name']

            if wants_date_hierarchy and role_name == 'Category' and column_info.get('has_variation'):
                warnings.append(
                    'The Date field was rebound successfully, but the full Year/Month hierarchy is not expanded '
                    'automatically yet. The visual uses the Date field and its model variation metadata.'
                )

        return requested_bindings, resolved_bindings, warnings

    def _infer_entity_name(self, query_state: Dict[str, Any]) -> Optional[str]:
        for bucket in query_state.values():
            if not isinstance(bucket, dict):
                continue
            for projection in bucket.get('projections') or []:
                entity_name = self._extract_entity_name_from_projection(projection)
                if entity_name:
                    return entity_name
        return None

    def _extract_entity_name_from_projection(self, projection: Dict[str, Any]) -> Optional[str]:
        field = projection.get('field') or {}
        column = field.get('Column')
        if column:
            return (((column.get('Expression') or {}).get('SourceRef') or {}).get('Entity'))
        aggregation = field.get('Aggregation') or {}
        inner_column = (((aggregation.get('Expression') or {}).get('Column')) or {})
        return ((((inner_column.get('Expression') or {}).get('SourceRef')) or {}).get('Entity'))

    def _resolve_column(self, table_info: Dict[str, Any], requested_name: str) -> Dict[str, Any]:
        normalized = self._normalize_field_name(requested_name)
        column_info = table_info['columns'].get(normalized)
        if column_info:
            return column_info

        fuzzy_match = self._fuzzy_resolve_column(table_info, requested_name)
        if fuzzy_match:
            return fuzzy_match

        available = ', '.join(sorted(column['name'] for column in table_info['columns'].values())[:12])
        raise ValueError(
            f'I could not find a column matching "{requested_name}" in table "{table_info["table_name"]}". '
            f'Available columns include: {available}.'
        )

    def _fuzzy_resolve_column(self, table_info: Dict[str, Any], requested_name: str) -> Optional[Dict[str, Any]]:
        tokens = [
            token for token in re.findall(r'[A-Za-z0-9]+', requested_name.lower())
            if token not in {
                'please', 'can', 'you', 'could', 'would', 'create', 'change', 'make', 'set', 'use',
                'put', 'add', 'show', 'the', 'a', 'an', 'chart', 'visual', 'type', 'axis',
                'waterfall', 'bar', 'column', 'line', 'area', 'pie', 'donut', 'ribbon',
                'stacked', 'clustered',
            }
        ]
        if not tokens:
            return None

        candidate_names: List[str] = []
        for start_index in range(len(tokens)):
            candidate_names.append(self._normalize_field_name(' '.join(tokens[start_index:])))
        candidate_names.extend(self._normalize_field_name(token) for token in tokens)

        seen: Set[str] = set()
        for candidate_name in candidate_names:
            if not candidate_name or candidate_name in seen:
                continue
            seen.add(candidate_name)
            column_info = table_info['columns'].get(candidate_name)
            if column_info:
                return column_info

        partial_matches: List[Dict[str, Any]] = []
        for candidate_name in candidate_names:
            if not candidate_name:
                continue
            for normalized_column_name, column_info in table_info['columns'].items():
                if candidate_name in normalized_column_name or normalized_column_name in candidate_name:
                    partial_matches.append(column_info)
            if len({match['name'] for match in partial_matches}) == 1:
                return partial_matches[0]

        return None

    def _role_for_axis(self, visual_type: str, axis_name: str) -> Optional[str]:
        if axis_name == 'breakdown':
            return 'Breakdown' if visual_type == 'waterfallChart' else None
        if axis_name == 'category':
            return 'Category'
        if axis_name == 'x':
            return 'X' if visual_type == 'clusteredBarChart' else 'Category'
        if axis_name == 'y':
            return 'Category' if visual_type == 'clusteredBarChart' else 'Y'
        return None

    def _build_projection(
        self,
        entity_name: str,
        column_info: Dict[str, Any],
        role_name: str,
    ) -> Dict[str, Any]:
        column_name = column_info['name']
        is_measure = column_info.get('is_measure', False)

        # Measures use a Measure reference (no aggregation wrapping)
        if is_measure:
            return {
                'field': {
                    'Measure': {
                        'Expression': {'SourceRef': {'Entity': entity_name}},
                        'Property': column_name,
                    }
                },
                'queryRef': f'{entity_name}.{column_name}',
                'nativeQueryRef': column_name,
            }

        if role_name in {'X', 'Y'}:
            return {
                'field': {
                    'Aggregation': {
                        'Expression': {
                            'Column': {
                                'Expression': {'SourceRef': {'Entity': entity_name}},
                                'Property': column_name,
                            }
                        },
                        'Function': 0,
                    }
                },
                'queryRef': f'Sum({entity_name}.{column_name})',
                'nativeQueryRef': f'Sum of {column_name}',
            }

        return {
            'field': {
                'Column': {
                    'Expression': {'SourceRef': {'Entity': entity_name}},
                    'Property': column_name,
                }
            },
            'queryRef': f'{entity_name}.{column_name}',
            'nativeQueryRef': column_name,
            'active': True,
        }

    def _validate_requested_bindings(
        self,
        query_state: Dict[str, Any],
        requested_bindings: Dict[str, Dict[str, str]],
    ) -> None:
        for role_name, binding in requested_bindings.items():
            bucket = query_state.get(role_name) or {}
            projections = bucket.get('projections') or []
            if not projections:
                raise ValueError(
                    f'The requested "{role_name}" assignment was not written to the visual, so the edit was rolled back.'
                )
            projection = projections[0]
            query_ref = projection.get('queryRef') or ''
            native_query_ref = projection.get('nativeQueryRef') or ''
            column_name = binding['column_name']
            if column_name not in query_ref and column_name not in native_query_ref:
                raise ValueError(
                    f'The requested field "{column_name}" was not bound to the "{role_name}" role, '
                    'so the edit was rolled back.'
                )

    def _binding_summary(self, axis_bindings: Dict[str, str]) -> str:
        if not axis_bindings:
            return ''
        binding_parts = [
            f'{axis.upper()}={field_name}'
            for axis, field_name in sorted(axis_bindings.items())
        ]
        return f' and rebound {", ".join(binding_parts)}'

    def _normalize_field_name(self, value: str) -> str:
        return re.sub(r'[^a-z0-9]+', '', (value or '').lower())

    def _query_state(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        visual = payload.get('visual') or {}
        query = visual.get('query') or {}
        return query.get('queryState') or {}

    def _required_roles_for_visual_type(self, visual_type: Optional[str]) -> Set[str]:
        if not visual_type:
            return set()
        return set(self.REQUIRED_ROLES.get(visual_type, ()))

    def _value_role_for_visual_type(self, visual_type: Optional[str]) -> Optional[str]:
        required_roles = self.REQUIRED_ROLES.get(visual_type or '', ())
        for role in required_roles:
            if role in {'X', 'Y'}:
                return role
        return None

    def _category_role_for_visual_type(self, visual_type: Optional[str]) -> Optional[str]:
        required_roles = self.REQUIRED_ROLES.get(visual_type or '', ())
        for role in required_roles:
            if role == 'Category':
                return role
        return None

    def _projection_count(self, bucket: Optional[Dict[str, Any]]) -> int:
        if not bucket:
            return 0
        projections = bucket.get('projections') or []
        return len(projections)

    def _role_has_projections(self, bucket: Optional[Dict[str, Any]]) -> bool:
        return self._projection_count(bucket) > 0

    def _total_projection_count(self, query_state: Dict[str, Any]) -> int:
        return sum(self._projection_count(bucket) for bucket in query_state.values() if isinstance(bucket, dict))

    def _collect_field_refs(self, query_state: Dict[str, Any]) -> Set[str]:
        refs: Set[str] = set()
        for bucket in query_state.values():
            if not isinstance(bucket, dict):
                continue
            for projection in bucket.get('projections') or []:
                query_ref = projection.get('queryRef')
                native_query_ref = projection.get('nativeQueryRef')
                if query_ref:
                    refs.add(f'query:{query_ref}')
                if native_query_ref:
                    refs.add(f'native:{native_query_ref}')
        return refs

    def _value_role_transition_only(
        self,
        missing_original_required: Set[str],
        source_visual_type: Optional[str],
        target_visual_type: str,
    ) -> bool:
        source_value_role = self._value_role_for_visual_type(source_visual_type)
        target_value_role = self._value_role_for_visual_type(target_visual_type)
        return bool(
            source_value_role
            and target_value_role
            and missing_original_required == {source_value_role}
            and source_value_role != target_value_role
        )

    # -- Create new visual from scratch -------------------------------------

    # Extended visual types that include non-chart visuals
    EXTENDED_VISUAL_TYPES = {
        **VISUAL_TYPE_ALIASES,
        'card': 'card',
        'kpi': 'kpiVisual',
        'multirow card': 'multiRowCard',
        'table': 'tableEx',
        'matrix': 'pivotTable',
        'slicer': 'slicer',
        'treemap': 'treemap',
        'funnel': 'funnel',
        'gauge': 'gauge',
        'scatter': 'scatterChart',
        'scatter chart': 'scatterChart',
        'map': 'map',
        'filled map': 'filledMap',
        'shape map': 'shapeMap',
    }

    # Default field roles for extended visual types
    EXTENDED_REQUIRED_ROLES = {
        **REQUIRED_ROLES,
        'card': ('Values',),
        'kpiVisual': ('Values',),
        'multiRowCard': ('Values',),
        'tableEx': ('Values',),
        'pivotTable': ('Rows', 'Values'),
        'slicer': ('Values',),
        'treemap': ('Category', 'Values'),
        'funnel': ('Category', 'Values'),
        'gauge': ('Values',),
        'scatterChart': ('Category', 'X', 'Y'),
        'map': ('Category',),
        'filledMap': ('Category',),
        'shapeMap': ('Category',),
    }

    # Default layout constants for dynamic grid positioning
    _PAGE_WIDTH = 1280
    _PAGE_HEIGHT = 720
    _MARGIN = 20
    _GAP = 20

    def remove_visual(
        self,
        project_root: str,
        visual_type: str = '',
        page_name: str = '',
    ) -> Dict[str, Any]:
        """Remove a visual from a report page.

        Args:
            project_root: Path to the managed PBIP project root.
            visual_type: Type of visual to remove (e.g. 'pieChart'). If empty
                and only one visual exists, removes that one.
            page_name: Optional page name to narrow which visual to remove.
        """
        report_root = self._resolve_report_root(project_root)
        visuals = self._collect_visuals(report_root)
        if not visuals:
            raise ValueError('No visuals found in this report.')

        # Filter candidates
        candidates = visuals
        if visual_type:
            normalized = self._normalize_text(visual_type)
            canonical = self.EXTENDED_VISUAL_TYPES.get(normalized)
            if canonical:
                candidates = [v for v in candidates if v['visual_type'] == canonical]
            else:
                candidates = [v for v in candidates if normalized in v['visual_type'].lower()]
        if page_name:
            candidates = [v for v in candidates if page_name.lower() in v['page_name'].lower()]

        if not candidates:
            available = ', '.join(sorted({v['visual_type'] for v in visuals}))
            raise ValueError(
                f'No matching visual found to remove. '
                f'Available visual types: {available}'
            )

        if len(candidates) > 1:
            desc = ', '.join(f'{v["visual_type"]} on "{v["page_name"]}"' for v in candidates[:5])
            raise ValueError(
                f'Multiple visuals match. Please be more specific. '
                f'Found: {desc}'
            )

        target = candidates[0]
        visual_path: Path = target['path']
        visual_dir = visual_path.parent

        # Delete the visual directory
        shutil.rmtree(str(visual_dir), ignore_errors=True)

        label = self.VISUAL_TYPE_LABELS.get(target['visual_type'], target['visual_type'])
        return {
            'status': 'completed',
            'changed': True,
            'summary': f'Removed {label} from page "{target["page_name"]}".',
            'visual_type': target['visual_type'],
            'page_name': target['page_name'],
        }

    def create_visual(
        self,
        project_root: str,
        visual_type: str,
        fields: Dict[str, str],
        *,
        page_name: str = '',
        table_name: str = '',
        style: Optional[Dict[str, Any]] = None,
        title: str = '',
    ) -> Dict[str, Any]:
        """Create a new visual on a report page with field bindings.

        Args:
            project_root: Path to the managed PBIP project root.
            visual_type: Chart type (e.g. 'pie chart', 'bar chart', 'card').
            fields: Mapping of role name to column name (e.g. {'category': 'City', 'y': 'Revenue'}).
            page_name: Optional target page name. Uses first page if empty.
            table_name: Optional table name. Auto-detected if empty.
            style: Optional brand design style dict (colors, fonts, etc.).
            title: Optional visual title text (e.g. 'Doctors by Specialization').
        """
        # Resolve visual type
        normalized_type = self._normalize_text(visual_type)
        canonical = self.EXTENDED_VISUAL_TYPES.get(normalized_type)
        if not canonical:
            # Try partial matching
            for alias, canon in self.EXTENDED_VISUAL_TYPES.items():
                if alias in normalized_type or normalized_type in alias:
                    canonical = canon
                    break
        if not canonical:
            available = ', '.join(sorted(set(self.EXTENDED_VISUAL_TYPES.values())))
            raise ValueError(
                f'Unknown visual type "{visual_type}". '
                f'Supported types: {available}'
            )

        report_root = self._resolve_report_root(project_root)
        model_index = self._load_model_index(project_root)

        if not model_index:
            raise ValueError('No semantic model tables found in this project.')

        # Resolve the target table
        entity_name = table_name
        if not entity_name:
            # Pick the first non-internal table
            for tname in model_index:
                if not tname.startswith('DateTableTemplate_') and not tname.startswith('LocalDateTable_'):
                    entity_name = tname
                    break
        if not entity_name or entity_name not in model_index:
            available = ', '.join(t for t in model_index if not t.startswith('Date'))
            raise ValueError(f'Table "{table_name}" not found. Available: {available}')

        table_info = model_index[entity_name]

        # Resolve the target page
        pages_meta_path = report_root / 'definition' / 'pages' / 'pages.json'
        if not pages_meta_path.exists():
            raise ValueError('No pages found in this report.')

        pages_payload = json.loads(pages_meta_path.read_text(encoding='utf-8'))
        page_order = pages_payload.get('pageOrder') or []
        if not page_order:
            raise ValueError('Report has no pages.')

        target_page_id = page_order[0]  # default to first page
        if page_name:
            for pid in page_order:
                pj = report_root / 'definition' / 'pages' / pid / 'page.json'
                if pj.exists():
                    pp = json.loads(pj.read_text(encoding='utf-8'))
                    dn = (pp.get('displayName') or '').lower()
                    if page_name.lower() in dn or dn in page_name.lower():
                        target_page_id = pid
                        break

        # Count existing visuals for auto-positioning
        visuals_dir = report_root / 'definition' / 'pages' / target_page_id / 'visuals'
        visuals_dir.mkdir(parents=True, exist_ok=True)
        existing_count = len(list(visuals_dir.glob('*/visual.json')))

        # Generate visual ID and directory
        visual_id = secrets.token_hex(10)
        visual_dir = visuals_dir / visual_id
        visual_dir.mkdir(parents=True, exist_ok=True)

        # Build position using dynamic grid layout
        pos = self._compute_grid_position(existing_count)
        pos['z'] = existing_count
        pos['tabOrder'] = existing_count

        # Build query state with field bindings
        query_state: Dict[str, Any] = {}
        bound_fields: List[str] = []

        # Map user-provided fields to roles
        required_roles = self.EXTENDED_REQUIRED_ROLES.get(canonical, ('Category', 'Y'))
        for user_role, col_name in fields.items():
            role = self._resolve_role_name(canonical, user_role)
            if not role:
                continue
            col_info = self._resolve_column(table_info, col_name)
            projection = self._build_projection(entity_name, col_info, role)
            query_state[role] = {'projections': [projection]}
            bound_fields.append(f'{role}={col_info["name"]}')

        # Auto-fill missing required roles if fields not explicitly provided
        if not fields:
            columns = list(table_info['columns'].values())
            text_cols = [c for c in columns if (c.get('data_type') or '').lower() == 'string']
            num_cols = [c for c in columns
                        if (c.get('data_type') or '').lower() in {'int64', 'double', 'decimal', 'currency'}]

            for role in required_roles:
                if role in query_state:
                    continue
                if role == 'Category' and text_cols:
                    col = text_cols.pop(0)
                    projection = self._build_projection(entity_name, col, role)
                    query_state[role] = {'projections': [projection]}
                    bound_fields.append(f'{role}={col["name"]}')
                elif role in {'Y', 'X', 'Values'} and num_cols:
                    col = num_cols.pop(0)
                    agg_role = role if role in {'X', 'Y'} else 'Y'
                    projection = self._build_projection(entity_name, col, agg_role)
                    query_state[role] = {'projections': [projection]}
                    bound_fields.append(f'{role}={col["name"]}')
                elif role in {'Rows'} and text_cols:
                    col = text_cols.pop(0)
                    projection = self._build_projection(entity_name, col, 'Category')
                    query_state[role] = {'projections': [projection]}
                    bound_fields.append(f'{role}={col["name"]}')

        # Build the visual.json payload
        visual_payload = {
            '$schema': 'https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.8.0/schema.json',
            'name': visual_id,
            'position': pos,
            'visual': {
                'visualType': canonical,
                'query': {
                    'queryState': query_state,
                },
                'drillFilterOtherVisuals': True,
            },
        }

        # Apply brand styling from design guidelines
        if style:
            objects = self._build_visual_objects(canonical, style)
            if objects:
                visual_payload['visual']['objects'] = objects

        # Apply visual title
        if title:
            vis_objects = visual_payload['visual'].setdefault('objects', {})
            title_entry = vis_objects.setdefault('title', [{'properties': {}}])
            title_entry[0]['properties']['text'] = {
                'expr': {'Literal': {'Value': f"'{title}'"}}
            }
            title_entry[0]['properties']['show'] = {
                'expr': {'Literal': {'Value': 'true'}}
            }

        # Write the visual.json
        visual_path = visual_dir / 'visual.json'
        visual_path.write_text(json.dumps(visual_payload, indent=2), encoding='utf-8')

        # Get page display name
        page_json_path = report_root / 'definition' / 'pages' / target_page_id / 'page.json'
        page_display = target_page_id
        if page_json_path.exists():
            pj = json.loads(page_json_path.read_text(encoding='utf-8'))
            page_display = pj.get('displayName') or target_page_id

        style_applied = bool(style and visual_payload['visual'].get('objects'))
        label = self.VISUAL_TYPE_LABELS.get(canonical, canonical)
        return {
            'status': 'completed',
            'changed': True,
            'summary': (
                f'Created a new {label} on page "{page_display}" '
                f'with fields: {", ".join(bound_fields)}.'
            ),
            'style_applied': style_applied,
            'visual_id': visual_id,
            'page_name': page_display,
            'visual_type': canonical,
            'bound_fields': bound_fields,
        }

    def _resolve_role_name(self, visual_type: str, user_role: str) -> Optional[str]:
        """Map a user-provided role name to the canonical Power BI role name."""
        low = user_role.lower().strip()
        direct_map = {
            'category': 'Category',
            'x': 'X',
            'y': 'Y',
            'values': 'Values',
            'value': 'Values',
            'rows': 'Rows',
            'columns': 'Columns',
            'breakdown': 'Breakdown',
            'legend': 'Legend',
            'details': 'Details',
            'size': 'Size',
            'color': 'Color',
            'tooltips': 'Tooltips',
        }
        role = direct_map.get(low)
        if role:
            return role
        # Fall back to axis-based resolution
        return self._role_for_axis(visual_type, low)

    @classmethod
    def _compute_grid_position(cls, index: int) -> Dict[str, Any]:
        """Compute a grid position for the *index*-th visual on a page.

        Arranges visuals in a responsive 2-column grid.  The first row is
        taller (suitable for primary charts); subsequent rows are shorter.
        Handles any number of visuals without stacking them on the same spot.
        """
        cols = 2
        col = index % cols
        row = index // cols

        usable_w = cls._PAGE_WIDTH - 2 * cls._MARGIN - (cols - 1) * cls._GAP
        cell_w = usable_w // cols

        first_row_h = 360
        other_row_h = 260
        cell_h = first_row_h if row == 0 else other_row_h

        x = cls._MARGIN + col * (cell_w + cls._GAP)
        y = cls._MARGIN + (first_row_h + cls._GAP) * min(row, 1)
        if row > 1:
            y += (row - 1) * (other_row_h + cls._GAP)

        return {
            'x': x,
            'y': y,
            'width': cell_w,
            'height': cell_h,
        }

    @staticmethod
    def write_report_theme(report_root: Path, style: Dict[str, Any]) -> None:
        """Write a Power BI report-level theme.json from a brand style dict.

        The theme sets global defaults for colors, fonts, title formatting,
        and data labels so that all visuals (including those not created by
        the bot) inherit consistent branding.

        The theme file is written into the report definition directory
        at ``StaticResources/SharedResources/BaseThemes/theme.json``
        and referenced by ``report.json`` via ``theme.name``.
        """
        colors = style.get('colors', [])
        theme: Dict[str, Any] = {
            'name': 'BrandTheme',
            'dataColors': colors[:8] if colors else [
                '#1B3A5C', '#2AA198', '#E85D3A', '#F2A735', '#6C5B7B', '#45B29D',
            ],
            'background': '#FFFFFF',
            'foreground': style.get('title_color', '#0D1B2A'),
            'tableAccent': colors[0] if colors else '#1B3A5C',
            'visualStyles': {
                '*': {
                    '*': {
                        'title': [{
                            'show': True,
                            'fontFamily': style.get('title_font', 'Segoe UI Semibold'),
                            'fontSize': style.get('title_size', 12),
                            'fontColor': style.get('title_color', '#0D1B2A'),
                        }],
                        'legend': [{
                            'show': True,
                            'position': style.get('legend_position', 'Bottom'),
                            'fontFamily': style.get('legend_font', 'Segoe UI'),
                            'fontSize': style.get('legend_size', 9),
                            'labelColor': style.get('legend_color', '#555555'),
                        }],
                        'categoryAxis': [{
                            'fontFamily': style.get('axis_label_font', 'Segoe UI'),
                            'fontSize': style.get('axis_label_size', 9),
                            'labelColor': style.get('axis_label_color', '#555555'),
                        }],
                        'valueAxis': [{
                            'fontFamily': style.get('axis_label_font', 'Segoe UI'),
                            'fontSize': style.get('axis_label_size', 9),
                            'labelColor': style.get('axis_label_color', '#555555'),
                        }],
                    },
                },
            },
        }

        # Detect modern PBIR (definition/report.json schema 3.x with
        # themeCollection/resourcePackages instead of legacy ``theme``).
        # Modern PBIR's report.json schema does NOT allow a top-level
        # ``theme`` property and rejects the update with a schema error.
        # The existing themeCollection is already valid; skip writing a
        # legacy-style theme to avoid breaking modern reports.  Per-visual
        # brand styling via ``visual.objects`` still applies.
        modern_report_json = report_root / 'definition' / 'report.json'
        legacy_report_json = report_root / 'report.json'
        if modern_report_json.exists():
            try:
                rj_existing = json.loads(modern_report_json.read_text(encoding='utf-8'))
                if 'sections' not in rj_existing:
                    return  # Modern PBIR — nothing to do
            except (OSError, json.JSONDecodeError):
                pass

        # Legacy PBIR path: write the theme file and reference it from report.json.
        theme_dir = report_root / 'StaticResources' / 'SharedResources' / 'BaseThemes'
        theme_dir.mkdir(parents=True, exist_ok=True)
        theme_path = theme_dir / 'CL0001.json'
        theme_path.write_text(json.dumps(theme, indent=2), encoding='utf-8')

        # Reference the theme in report.json (legacy schema only)
        report_json_path = legacy_report_json if legacy_report_json.exists() else modern_report_json
        if report_json_path.exists():
            rj = json.loads(report_json_path.read_text(encoding='utf-8'))
            rj['theme'] = {'name': 'CL0001', 'type': 2}
            report_json_path.write_text(json.dumps(rj, indent=2), encoding='utf-8')

    @staticmethod
    def _build_visual_objects(
        visual_type: str, style: Dict[str, Any],
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Build Power BI visual 'objects' dict from a parsed design style.

        The ``style`` dict is expected to contain keys such as:
        - ``colors``: list of hex strings (chart series palette)
        - ``title_font``, ``title_size``, ``title_color``
        - ``legend_position``, ``legend_font``, ``legend_size``, ``legend_color``
        - ``axis_label_font``, ``axis_label_size``, ``axis_label_color``
        - ``data_label_show``, ``data_label_color``, ``data_label_size``
        - ``kpi_value_color``, ``kpi_value_size``, ``kpi_label_color``, ``kpi_label_size``

        Returns a dict ready to be placed in ``visual_payload['visual']['objects']``.
        """
        objects: Dict[str, List[Dict[str, Any]]] = {}

        def _solid(hex_color: str) -> dict:
            return {'solid': {'color': hex_color}}

        # --- Title formatting ---
        title_props: Dict[str, Any] = {}
        if style.get('title_font'):
            title_props['fontFamily'] = {'expr': {'Literal': {'Value': f"'{style['title_font']}'"}}}
        if style.get('title_size'):
            title_props['fontSize'] = {'expr': {'Literal': {'Value': f"{style['title_size']}D"}}}
        if style.get('title_color'):
            title_props['fontColor'] = {'expr': {'Literal': {'Value': f"'{style['title_color']}'"}}}
        title_props['show'] = {'expr': {'Literal': {'Value': 'true'}}}
        title_props['titleWrap'] = {'expr': {'Literal': {'Value': 'true'}}}
        if title_props:
            objects['title'] = [{'properties': title_props}]

        # --- Legend formatting ---
        legend_props: Dict[str, Any] = {}
        if style.get('legend_position'):
            pos_map = {
                'bottom': 'Bottom', 'top': 'Top', 'left': 'Left',
                'right': 'Right', 'topleft': 'TopLeft', 'topright': 'TopRight',
                'bottomleft': 'BottomLeft', 'bottomright': 'BottomRight',
            }
            mapped = pos_map.get(style['legend_position'].lower().replace(' ', ''), 'Bottom')
            legend_props['position'] = {'expr': {'Literal': {'Value': f"'{mapped}'"}}}
        if style.get('legend_font'):
            legend_props['fontFamily'] = {'expr': {'Literal': {'Value': f"'{style['legend_font']}'"}}}
        if style.get('legend_size'):
            legend_props['fontSize'] = {'expr': {'Literal': {'Value': f"{style['legend_size']}D"}}}
        if style.get('legend_color'):
            legend_props['labelColor'] = {'expr': {'Literal': {'Value': f"'{style['legend_color']}'"}}}
        legend_props['show'] = {'expr': {'Literal': {'Value': 'true'}}}
        if legend_props:
            objects['legend'] = [{'properties': legend_props}]

        # --- Data colors (series palette) ---
        colors = style.get('colors', [])
        if colors:
            color_entries = []
            for hex_c in colors[:8]:  # Power BI supports up to 8 in dataPoint
                color_entries.append({
                    'properties': {
                        'fill': {'solid': {'color': {'expr': {'Literal': {'Value': f"'{hex_c}'"}}}}},
                    }
                })
            objects['dataPoint'] = color_entries

        # --- Category axis (X) formatting ---
        cat_axis_props: Dict[str, Any] = {}
        if style.get('axis_label_font'):
            cat_axis_props['fontFamily'] = {'expr': {'Literal': {'Value': f"'{style['axis_label_font']}'"}}}
        if style.get('axis_label_size'):
            cat_axis_props['fontSize'] = {'expr': {'Literal': {'Value': f"{style['axis_label_size']}D"}}}
        if style.get('axis_label_color'):
            cat_axis_props['labelColor'] = {'expr': {'Literal': {'Value': f"'{style['axis_label_color']}'"}}}
        if cat_axis_props:
            objects['categoryAxis'] = [{'properties': cat_axis_props}]

        # --- Value axis (Y) formatting ---
        val_axis_props = dict(cat_axis_props)  # same styling
        if val_axis_props:
            objects['valueAxis'] = [{'properties': val_axis_props}]

        # --- Data labels ---
        show_labels = style.get('data_label_show', False)
        # Auto-show labels on pie/donut even if not explicitly set
        if visual_type in ('pieChart', 'donutChart'):
            show_labels = True
        dl_props: Dict[str, Any] = {
            'show': {'expr': {'Literal': {'Value': 'true' if show_labels else 'false'}}},
        }
        if style.get('data_label_color'):
            dl_props['color'] = {'expr': {'Literal': {'Value': f"'{style['data_label_color']}'"}}}
        if style.get('data_label_size'):
            dl_props['fontSize'] = {'expr': {'Literal': {'Value': f"{style['data_label_size']}D"}}}
        objects['labels'] = [{'properties': dl_props}]

        # --- Card / KPI overrides ---
        if visual_type in ('card', 'kpiVisual', 'multiRowCard'):
            card_props: Dict[str, Any] = {}
            if style.get('kpi_value_color'):
                card_props['color'] = {'expr': {'Literal': {'Value': f"'{style['kpi_value_color']}'"}}}
            if style.get('kpi_value_size'):
                card_props['textSize'] = {'expr': {'Literal': {'Value': f"{style['kpi_value_size']}D"}}}
            if card_props:
                objects['dataLabels'] = [{'properties': card_props}]

            label_props: Dict[str, Any] = {}
            if style.get('kpi_label_color'):
                label_props['color'] = {'expr': {'Literal': {'Value': f"'{style['kpi_label_color']}'"}}}
            if style.get('kpi_label_size'):
                label_props['fontSize'] = {'expr': {'Literal': {'Value': f"{style['kpi_label_size']}D"}}}
            if label_props:
                objects['categoryLabels'] = [{'properties': label_props}]

        return objects

    def _normalize_text(self, value: str) -> str:
        return ' '.join((value or '').lower().replace('_', ' ').split())

    def _visual_type_label(self, visual_type: Optional[str]) -> str:
        if not visual_type:
            return 'visual'
        return self.VISUAL_TYPE_LABELS.get(visual_type, visual_type)
