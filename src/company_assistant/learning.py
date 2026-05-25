'''
Stores lessons learned for a specific project under data/orchestrator-skills/<project-id>/. 
When something works well or fails badly, the orchestrator can write a note here 
("for this project, prefer table X for sales metrics"). 
Future runs against the same project read these notes back into the LLM prompt. 
Simple file-based memory — predates the formal skill_library.py system below.
'''

from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config.settings import settings


@dataclass(slots=True)
class LearningSaveResult:
    file_path: str
    lessons_count: int


class OrchestratorLearningStore:
    def __init__(self, root_dir: str | None = None) -> None:
        base_dir = root_dir or settings.company_assistant_skill_dir
        self._root = Path(base_dir)
        self._root.mkdir(parents=True, exist_ok=True)

    def load_recent_lessons(self, project_id: str, max_items: int | None = None) -> list[str]:
        items_limit = max_items or settings.company_assistant_skill_context_items
        project_dir = self._project_dir(project_id)
        if not project_dir.exists():
            return []

        lessons: list[str] = []
        files = sorted(project_dir.glob('*.md'), key=lambda path: path.stat().st_mtime, reverse=True)
        for file_path in files:
            in_reusable_section = False
            for line in file_path.read_text(encoding='utf-8').splitlines():
                stripped = line.strip()
                if stripped == '## Reusable Lessons':
                    in_reusable_section = True
                    continue
                if in_reusable_section and stripped.startswith('## '):
                    in_reusable_section = False
                if in_reusable_section and stripped.startswith('- '):
                    lessons.append(stripped[2:])
                    if len(lessons) >= items_limit:
                        return lessons
        return lessons

    def save_run_learning(
        self,
        *,
        project_id: str,
        run_id: str,
        mode: str,
        summary: str,
        artifacts: list[dict[str, Any]],
    ) -> LearningSaveResult:
        project_dir = self._project_dir(project_id)
        project_dir.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.now(tz=timezone.utc)
        lessons = self._extract_lessons(summary, artifacts)
        file_name = f'{timestamp.strftime("%Y%m%d-%H%M%S")}-{run_id}.md'
        file_path = project_dir / file_name

        lines = [
            '# Orchestrator Learning Note',
            '',
            f'- timestamp_utc: {timestamp.isoformat()}',
            f'- project_id: {project_id}',
            f'- run_id: {run_id}',
            f'- mode: {mode}',
            '',
            '## Outcome Summary',
            summary,
            '',
            '## Reusable Lessons',
        ]

        if lessons:
            lines.extend([f'- {lesson}' for lesson in lessons])
        else:
            lines.append('- No reusable lesson extracted from this run.')

        lines.extend(['', '## Agent Reports'])
        for artifact in artifacts:
            artifact_type = str(artifact.get('type', 'unknown'))
            payload = artifact.get('payload')
            lines.append(f'### {artifact_type}')
            lines.append(self._stringify_payload(payload))
            lines.append('')

        file_path.write_text('\n'.join(lines), encoding='utf-8')
        return LearningSaveResult(file_path=str(file_path), lessons_count=len(lessons))

    def list_skill_files(self, project_id: str, max_files: int = 20) -> list[str]:
        project_dir = self._project_dir(project_id)
        if not project_dir.exists():
            return []
        files = sorted(project_dir.glob('*.md'), key=lambda path: path.stat().st_mtime, reverse=True)
        return [str(path) for path in files[:max_files]]

    def _project_dir(self, project_id: str) -> Path:
        safe_project = ''.join(ch if ch.isalnum() or ch in {'-', '_'} else '_' for ch in project_id)
        return self._root / safe_project

    def _extract_lessons(self, summary: str, artifacts: list[dict[str, Any]]) -> list[str]:
        lessons: list[str] = []

        if summary.strip():
            lessons.append(summary.strip())

        for artifact in artifacts:
            payload = artifact.get('payload')
            if isinstance(payload, dict):
                candidate_keys = ('policy_reason', 'proposal_summary', 'note', 'result', 'summary')
                for key in candidate_keys:
                    value = payload.get(key)
                    if isinstance(value, str) and value.strip():
                        lessons.append(value.strip())

                embedded_lessons = payload.get('lessons')
                if isinstance(embedded_lessons, list):
                    for item in embedded_lessons:
                        if isinstance(item, str) and item.strip():
                            lessons.append(item.strip())

        deduped: list[str] = []
        seen = set()
        for lesson in lessons:
            normalized = lesson.lower()
            if normalized in seen:
                continue
            seen.add(normalized)
            deduped.append(lesson)
        return deduped[: settings.company_assistant_learning_max_lessons]

    def _stringify_payload(self, payload: Any) -> str:
        if payload is None:
            return 'none'
        if isinstance(payload, str):
            return payload
        return str(payload)
