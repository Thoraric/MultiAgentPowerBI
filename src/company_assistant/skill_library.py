"""Skill Library — persistent learned-skill store with relevance retrieval.

Skills are structured action rules learned from successes, failures, rollbacks,
and user corrections.  Each skill has a trigger pattern, an action to take
(or avoid), and an expected outcome.

Skills are stored as individual JSON files under
``data/orchestrator-skills/library/``.  Retrieval uses lightweight
token-overlap scoring (same approach as the Guidelines RAG agent) so
only relevant skills are injected into LLM prompts.

The library is fully automatic:
- ``capture_from_outcome()`` is called after every Fabric visual operation
- ``capture_from_rollback()`` is called when a user triggers a rollback
- Skills are deduplicated before saving (cosine-ish token overlap check)
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from config.settings import settings

logger = logging.getLogger(__name__)


class SkillLibrary:
    """Persistent skill store with relevance-based retrieval."""

    def __init__(self, root_dir: str | None = None) -> None:
        base = root_dir or settings.company_assistant_skill_dir
        self._root = Path(base) / 'library'
        self._root.mkdir(parents=True, exist_ok=True)

    # ── Retrieval ─────────────────────────────────────────────────────────

    def query(
        self,
        context: str,
        max_skills: int = 5,
        min_score: int = 2,
    ) -> List[Dict[str, Any]]:
        """Return the most relevant skills for the given context string.

        Scores each skill by token overlap between the context and the
        skill's trigger + tags.  Only skills meeting ``min_score`` are
        returned, sorted by descending relevance.
        """
        tokens = self._tokenize(context)
        if not tokens:
            return []

        scored: List[tuple] = []
        for skill_path in self._root.glob('*.json'):
            try:
                skill = json.loads(skill_path.read_text(encoding='utf-8'))
            except (json.JSONDecodeError, OSError):
                continue

            # Build searchable text from trigger + tags + category
            searchable = ' '.join([
                skill.get('trigger', ''),
                ' '.join(skill.get('tags', [])),
                skill.get('category', ''),
                skill.get('visual_type', ''),
            ])
            skill_tokens = self._tokenize(searchable)
            score = len(tokens & skill_tokens)
            if score >= min_score:
                scored.append((score, skill))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [s[1] for s in scored[:max_skills]]

    def format_for_prompt(self, skills: List[Dict[str, Any]]) -> str:
        """Format retrieved skills as concise text for an LLM prompt."""
        if not skills:
            return ''

        lines = ['--- Learned Skills (apply these) ---']
        for i, skill in enumerate(skills, 1):
            lines.append(
                f'{i}. [{skill.get("category", "general")}] '
                f'WHEN: {skill.get("trigger", "?")} → '
                f'DO: {skill.get("action", "?")} '
                f'(confidence: {skill.get("confidence", "medium")})'
            )
        return '\n'.join(lines)

    # ── Automatic Capture ─────────────────────────────────────────────────

    def capture_from_outcome(
        self,
        *,
        visual_type: str,
        fields: Dict[str, str],
        table_name: str,
        title: str = '',
        success: bool,
        error_message: str = '',
        qc_passed: bool = True,
        user_request: str = '',
    ) -> Optional[str]:
        """Capture a skill from a visual creation outcome.

        Called after every ``add_visual_to_report`` or Fabric push.
        Only writes a skill if something noteworthy happened (failure,
        QC warning, or a notably successful pattern worth remembering).

        Returns the skill ID if saved, None if skipped.
        """
        # Don't learn from routine successes — only from failures or QC issues
        if success and qc_passed and not error_message:
            return None

        if not success:
            trigger = f'Creating {visual_type} with fields {fields} on table {table_name}'
            action = f'AVOID: {error_message[:200]}' if error_message else 'Check field compatibility before creating'
            category = 'error_prevention'
            confidence = 'high'
            tags = [visual_type, table_name, 'error', 'field_binding']
        elif not qc_passed:
            trigger = f'{visual_type} on {table_name} passed push but failed QC'
            action = (
                f'After creating {visual_type} on {table_name}, verify that '
                f'projections are non-empty.  Fields used: {fields}.'
            )
            category = 'quality_control'
            confidence = 'medium'
            tags = [visual_type, table_name, 'qc_warning', 'projections']
        else:
            return None

        return self._save_skill(
            trigger=trigger,
            action=action,
            category=category,
            confidence=confidence,
            tags=tags,
            visual_type=visual_type,
            source='auto_outcome',
            context={'fields': fields, 'table': table_name, 'title': title,
                     'user_request': user_request},
        )

    def capture_from_rollback(
        self,
        *,
        report_name: str,
        visual_type: str = '',
        last_action: str = '',
        user_request: str = '',
    ) -> Optional[str]:
        """Capture a skill when the user triggers a rollback.

        A rollback is a strong signal that the last action was wrong.
        The skill records what was attempted so the system avoids
        repeating the mistake.
        """
        trigger = f'User rolled back changes to "{report_name}"'
        if last_action:
            trigger += f' after: {last_action}'

        action = (
            f'The previous action on "{report_name}" was reverted by the user. '
            f'If a similar request comes in, ask for confirmation before applying. '
        )
        if visual_type:
            action += f'Visual type was {visual_type}. '
        if user_request:
            action += f'Original request: "{user_request[:150]}"'

        return self._save_skill(
            trigger=trigger,
            action=action,
            category='rollback_avoidance',
            confidence='high',
            tags=[report_name, visual_type, 'rollback', 'user_correction'].copy(),
            visual_type=visual_type,
            source='auto_rollback',
            context={'report_name': report_name, 'user_request': user_request},
        )

    def capture_from_retry(
        self,
        *,
        original_error: str,
        fix_applied: str,
        visual_type: str = '',
        table_name: str = '',
    ) -> Optional[str]:
        """Capture a skill when the system successfully self-heals.

        Records the error pattern and the fix that resolved it, so the
        system can apply the fix proactively next time.
        """
        trigger = f'Error: {original_error[:200]}'
        action = f'Apply fix: {fix_applied[:300]}'

        return self._save_skill(
            trigger=trigger,
            action=action,
            category='self_healing',
            confidence='high',
            tags=[visual_type, table_name, 'retry', 'auto_fix'],
            visual_type=visual_type,
            source='auto_retry',
            context={'original_error': original_error, 'fix_applied': fix_applied},
        )

    # ── Internal ──────────────────────────────────────────────────────────

    def _save_skill(
        self,
        *,
        trigger: str,
        action: str,
        category: str,
        confidence: str,
        tags: List[str],
        visual_type: str = '',
        source: str = '',
        context: Optional[Dict[str, Any]] = None,
    ) -> Optional[str]:
        """Save a skill if no near-duplicate already exists."""
        # Deduplicate: check if a similar skill already exists
        new_tokens = self._tokenize(f'{trigger} {action}')
        for existing_path in self._root.glob('*.json'):
            try:
                existing = json.loads(existing_path.read_text(encoding='utf-8'))
                existing_text = f'{existing.get("trigger", "")} {existing.get("action", "")}'
                existing_tokens = self._tokenize(existing_text)
                # If >60% token overlap, consider it a duplicate
                if existing_tokens and new_tokens:
                    overlap = len(new_tokens & existing_tokens)
                    similarity = overlap / max(len(new_tokens), len(existing_tokens))
                    if similarity > 0.6:
                        # Update confidence if the same pattern recurs
                        if existing.get('occurrences', 1) < 10:
                            existing['occurrences'] = existing.get('occurrences', 1) + 1
                            existing['confidence'] = 'high'
                            existing['last_seen'] = time.time()
                            existing_path.write_text(
                                json.dumps(existing, indent=2), encoding='utf-8',
                            )
                        logger.debug('Skill deduplicated (%.0f%% overlap): %s', similarity * 100, trigger[:80])
                        return None
            except (json.JSONDecodeError, OSError):
                continue

        # Remove empty/falsy tags
        tags = [t for t in tags if t]

        skill_id = f'skill_{int(time.time())}_{hash(trigger) & 0xFFFF:04x}'
        skill = {
            'id': skill_id,
            'trigger': trigger,
            'action': action,
            'category': category,
            'confidence': confidence,
            'tags': tags,
            'visual_type': visual_type,
            'source': source,
            'context': context or {},
            'occurrences': 1,
            'created': time.time(),
            'last_seen': time.time(),
        }

        skill_path = self._root / f'{skill_id}.json'
        skill_path.write_text(json.dumps(skill, indent=2), encoding='utf-8')
        logger.info('Saved new skill: %s — %s', skill_id, trigger[:80])
        return skill_id

    @staticmethod
    def _tokenize(text: str) -> set:
        """Extract meaningful tokens from text for similarity scoring."""
        words = re.findall(r'[a-zA-Z]{3,}', text.lower())
        # Remove stop words
        stop = {
            'the', 'and', 'for', 'with', 'from', 'that', 'this', 'was',
            'are', 'were', 'been', 'have', 'has', 'had', 'not', 'but',
            'can', 'will', 'should', 'would', 'could', 'may', 'might',
        }
        return {w for w in words if w not in stop}
