"""Tests for the SkillLibrary — save, dedup, query, and capture flows."""

import json
import shutil
import tempfile
from pathlib import Path

import pytest

from src.company_assistant.skill_library import SkillLibrary


@pytest.fixture
def lib():
    temp = tempfile.mkdtemp(prefix='skill-test-')
    library = SkillLibrary(root_dir=temp)
    yield library
    shutil.rmtree(temp, ignore_errors=True)


class TestSkillLibrary:

    def test_capture_from_failure_saves_skill(self, lib):
        skill_id = lib.capture_from_outcome(
            visual_type='pieChart',
            fields={'category': 'DoctorID'},
            table_name='DimDoctor',
            success=False,
            error_message='Table "DimDoctor" not found.',
        )
        assert skill_id is not None

        # Skill file should exist
        files = list(lib._root.glob('*.json'))
        assert len(files) == 1

        skill = json.loads(files[0].read_text(encoding='utf-8'))
        assert skill['category'] == 'error_prevention'
        assert 'DimDoctor' in skill['trigger']
        assert skill['confidence'] == 'high'

    def test_capture_from_qc_warning(self, lib):
        skill_id = lib.capture_from_outcome(
            visual_type='barChart',
            fields={'category': 'Region'},
            table_name='Sales',
            success=True,
            qc_passed=False,
        )
        assert skill_id is not None
        skill = json.loads(list(lib._root.glob('*.json'))[0].read_text(encoding='utf-8'))
        assert skill['category'] == 'quality_control'

    def test_routine_success_skipped(self, lib):
        """Routine successes should NOT create skills."""
        skill_id = lib.capture_from_outcome(
            visual_type='pieChart',
            fields={'category': 'Name'},
            table_name='DimDoctor',
            success=True,
            qc_passed=True,
        )
        assert skill_id is None
        assert len(list(lib._root.glob('*.json'))) == 0

    def test_capture_from_rollback(self, lib):
        skill_id = lib.capture_from_rollback(
            report_name='Sales Dashboard',
            visual_type='pieChart',
            last_action='added pie chart',
        )
        assert skill_id is not None
        skill = json.loads(list(lib._root.glob('*.json'))[0].read_text(encoding='utf-8'))
        assert skill['category'] == 'rollback_avoidance'
        assert 'Sales Dashboard' in skill['trigger']

    def test_capture_from_retry(self, lib):
        skill_id = lib.capture_from_retry(
            original_error='PBIR config missing projections',
            fix_applied='Added singleVisual.projections to config before push',
            visual_type='pieChart',
        )
        assert skill_id is not None
        skill = json.loads(list(lib._root.glob('*.json'))[0].read_text(encoding='utf-8'))
        assert skill['category'] == 'self_healing'

    def test_deduplication(self, lib):
        """Saving the same skill twice should not create a duplicate."""
        lib.capture_from_outcome(
            visual_type='pieChart',
            fields={'category': 'DoctorID'},
            table_name='DimDoctor',
            success=False,
            error_message='Table "DimDoctor" not found.',
        )
        lib.capture_from_outcome(
            visual_type='pieChart',
            fields={'category': 'DoctorID'},
            table_name='DimDoctor',
            success=False,
            error_message='Table "DimDoctor" not found. Available: Sales',
        )

        files = list(lib._root.glob('*.json'))
        assert len(files) == 1, f'Expected 1 skill file (deduplicated), got {len(files)}'

        # Occurrences should be incremented
        skill = json.loads(files[0].read_text(encoding='utf-8'))
        assert skill['occurrences'] == 2

    def test_query_returns_relevant_skills(self, lib):
        # Save some skills
        lib.capture_from_outcome(
            visual_type='pieChart', fields={'category': 'DoctorID'},
            table_name='DimDoctor', success=False,
            error_message='Column DoctorID has 500 unique values — bad for pie chart',
        )
        lib.capture_from_rollback(
            report_name='Sales Dashboard', visual_type='barChart',
        )
        lib.capture_from_retry(
            original_error='lineChart missing axis',
            fix_applied='Added category axis before push',
            visual_type='lineChart',
        )

        # Query for pie chart related skills
        results = lib.query('pieChart DimDoctor', max_skills=5, min_score=1)
        assert len(results) >= 1
        assert any('pieChart' in r.get('visual_type', '') for r in results)

    def test_query_empty_context(self, lib):
        results = lib.query('', max_skills=5)
        assert results == []

    def test_format_for_prompt(self, lib):
        lib.capture_from_outcome(
            visual_type='pieChart', fields={'category': 'ID'},
            table_name='DimDoctor', success=False,
            error_message='Too many categories',
        )
        skills = lib.query('pieChart DimDoctor error', min_score=1)
        text = lib.format_for_prompt(skills)
        assert 'Learned Skills' in text
        assert 'error_prevention' in text
