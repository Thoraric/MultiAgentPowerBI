"""Checklist-driven task execution for multi-step report workflows.

When a user asks for complex report changes (e.g. "create a dashboard with
KPIs and trend charts from the Sales Excel"), the ChecklistExecutor:

1. Breaks the request into discrete, ordered steps via the LLM
2. Sends the checklist to the user in Teams as a card
3. Executes each step, sending proactive updates as items complete
4. Optionally captures a report screenshot and asks for confirmation
"""

import json
import logging
import threading
import time
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


def plan_steps_with_llm(
    request_text: str,
    data_context: str,
    llm_call_fn: Callable[[str, str], str],
) -> List[Dict[str, str]]:
    """Use the LLM to decompose a user request into an ordered checklist.

    Returns a list of step dicts: [{"id": "1", "name": "...", "action": "...", "args": "..."}]
    """
    system_prompt = """\
You are a Power BI task planner. Break the user's request into 3-8 discrete steps.
Each step must map to one of these actions:
- query_data_source: Read and understand the data file contents
- get_design_guidelines: Retrieve company design policies
- add_visual_to_report: Add a chart/visual to the report
- create_custom_visual: Create a custom .pbiviz visual
- run_mcp_pbip_editor_agent: Edit semantic model (measures, tables, columns)
- change_report: Modify an existing report element
- sharepoint_download_and_process: Download a file from SharePoint
- capture_screenshot: Take a screenshot of the report

Return ONLY a JSON array, no other text. Each element:
{"id": "1", "name": "Human-readable step description", "action": "action_name", "args": "JSON string of arguments"}

Example:
[
  {"id": "1", "name": "Analyze the sales data structure", "action": "query_data_source", "args": "{}"},
  {"id": "2", "name": "Check company design guidelines", "action": "get_design_guidelines", "args": "{\\"query\\": \\"sales dashboard layout\\"}"},
  {"id": "3", "name": "Add Revenue KPI card", "action": "add_visual_to_report", "args": "{\\"visual_type\\": \\"card\\", \\"fields\\": {\\"y\\": \\"Revenue\\"}}"},
  {"id": "4", "name": "Add monthly trend line chart", "action": "add_visual_to_report", "args": "{\\"visual_type\\": \\"line chart\\", \\"fields\\": {\\"category\\": \\"Month\\", \\"y\\": \\"Revenue\\"}}"},
  {"id": "5", "name": "Capture report preview", "action": "capture_screenshot", "args": "{}"}
]
"""
    user_msg = f"User request: {request_text}"
    if data_context:
        user_msg += f"\n\nData context:\n{data_context}"

    raw = llm_call_fn(system_prompt, user_msg)

    # Parse JSON from the response (handle markdown fences)
    text = raw.strip()
    if text.startswith('```'):
        lines = text.split('\n')
        text = '\n'.join(lines[1:])
        if text.endswith('```'):
            text = text[:-3]
        text = text.strip()

    try:
        steps = json.loads(text)
        if isinstance(steps, list):
            # Validate structure
            validated = []
            for s in steps:
                if isinstance(s, dict) and 'name' in s:
                    validated.append({
                        'id': str(s.get('id', len(validated) + 1)),
                        'name': str(s['name']),
                        'action': str(s.get('action', '')),
                        'args': str(s.get('args', '{}')),
                        'status': 'pending',
                    })
            return validated
    except (json.JSONDecodeError, TypeError):
        logger.warning('LLM plan response was not valid JSON: %s', text[:200])

    # Fallback: single-step plan
    return [
        {'id': '1', 'name': 'Process your request', 'action': 'change_report',
         'args': json.dumps({'request': request_text}), 'status': 'pending'},
    ]


class ChecklistExecutor:
    """Executes a planned checklist with proactive Teams updates.

    Runs in a background thread so the initial response returns
    immediately with the checklist.  Failed steps are retried up to
    ``max_retries`` times with exponential back-off.  When a step
    succeeds after a retry, the fix is captured in the skill library
    for future self-healing.
    """

    MAX_RETRIES = 2
    BACKOFF_BASE = 2  # seconds

    def __init__(
        self,
        session_key: str,
        steps: List[Dict[str, str]],
        messenger: Any,
        step_executor: Callable[[str, str, Dict[str, Any]], str],
        on_complete: Optional[Callable[[str, List[Dict[str, str]]], None]] = None,
        skill_library: Any = None,
    ):
        self.session_key = session_key
        self.steps = steps
        self._messenger = messenger
        self._execute_step = step_executor
        self._on_complete = on_complete
        self._skill_library = skill_library
        self._results: Dict[str, str] = {}

    def run_in_background(self):
        """Start executing the checklist in a daemon thread."""
        thread = threading.Thread(
            target=self._execute_all,
            name=f'checklist-{self.session_key}',
            daemon=True,
        )
        thread.start()

    def _execute_all(self):
        """Execute all steps sequentially with proactive updates."""
        try:
            for step in self.steps:
                step_id = step['id']
                action = step.get('action', '')
                args_str = step.get('args', '{}')

                try:
                    args = json.loads(args_str) if args_str else {}
                except json.JSONDecodeError:
                    args = {}

                # Mark running and update user
                step['status'] = 'running'
                self._send_progress_update(step)

                # Execute with retry
                result, succeeded = self._execute_with_retry(
                    step, action, args,
                )
                self._results[step_id] = result
                step['status'] = 'done' if succeeded else 'failed'

            # All steps done — send final summary
            self._send_completion()

            if self._on_complete:
                self._on_complete(self.session_key, self.steps)

        except Exception as exc:
            logger.error('Checklist execution error: %s', exc, exc_info=True)
            self._messenger.send_text(
                self.session_key,
                'I encountered an error while processing your request. '
                'Please try again or ask me to do the steps individually.',
            )

    def _execute_with_retry(
        self, step: Dict[str, str], action: str, args: Dict[str, Any],
    ) -> tuple:
        """Try executing a step, retrying on failure with back-off.

        Returns ``(result_text, succeeded_bool)``.
        """
        last_error = ''
        for attempt in range(1 + self.MAX_RETRIES):
            try:
                result = self._execute_step(self.session_key, action, args)

                # Check if the result text itself indicates an error
                is_error = isinstance(result, str) and any(
                    sig in result.lower()
                    for sig in ('could not', 'failed', 'error:', 'not found')
                )

                if is_error and attempt < self.MAX_RETRIES:
                    last_error = result
                    wait = self.BACKOFF_BASE ** (attempt + 1)
                    logger.info(
                        'Step %s returned error on attempt %d, retrying in %ds',
                        step['id'], attempt + 1, wait,
                    )
                    self._messenger.send_text(
                        self.session_key,
                        f'\u26a0\ufe0f Step "{step["name"]}" had an issue, retrying...',
                    )
                    time.sleep(wait)
                    continue

                # Success (or final attempt with soft error)
                if attempt > 0 and last_error:
                    # Recovered after retry — capture self-healing skill
                    self._capture_retry_skill(step, action, last_error, result)
                return result, True

            except Exception as exc:
                last_error = str(exc)
                logger.error(
                    'Checklist step %s attempt %d failed: %s',
                    step['id'], attempt + 1, exc,
                )
                if attempt < self.MAX_RETRIES:
                    wait = self.BACKOFF_BASE ** (attempt + 1)
                    self._messenger.send_text(
                        self.session_key,
                        f'\u26a0\ufe0f Step "{step["name"]}" failed, retrying in {wait}s...',
                    )
                    time.sleep(wait)
                else:
                    # Final failure — capture error skill
                    self._capture_failure_skill(step, action, last_error)
                    return f'Step encountered an issue: {exc}', False

        return f'Step failed after retries: {last_error}', False

    def _capture_retry_skill(
        self, step: Dict[str, str], action: str,
        original_error: str, fix_result: str,
    ):
        """Record a self-healing skill when a retry succeeds."""
        if not self._skill_library:
            return
        try:
            self._skill_library.capture_from_retry(
                original_error=original_error[:200],
                fix_applied=f'Retried step "{step["name"]}" (action={action})',
                visual_type=step.get('args', ''),
            )
        except Exception:
            pass

    def _capture_failure_skill(
        self, step: Dict[str, str], action: str, error: str,
    ):
        """Record an error-prevention skill when all retries are exhausted."""
        if not self._skill_library:
            return
        try:
            self._skill_library.capture_from_outcome(
                visual_type=action,
                fields={},
                table_name='',
                success=False,
                error_message=f'Checklist step "{step["name"]}" failed: {error[:200]}',
            )
        except Exception:
            pass

    def _send_progress_update(self, current_step: Dict[str, str]):
        """Send a progress update showing current step status."""
        self._messenger.send_text(
            self.session_key,
            f'\u23F3 Working on: **{current_step["name"]}**...',
        )

    def _send_completion(self):
        """Send the final completion summary with all results."""
        failed = [s for s in self.steps if s['status'] == 'failed']
        header = '\u2705 **All tasks completed!**' if not failed else '\u26a0\ufe0f **Tasks finished with some issues.**'
        lines = [f'{header}\n']
        for step in self.steps:
            icon = '\u2705' if step['status'] == 'done' else '\u274c'
            lines.append(f'{icon} {step["name"]}')

        # Include key results
        for step_id, result in self._results.items():
            if result and len(result) < 300 and 'error' not in result.lower():
                # Skip verbose results
                pass

        lines.append(
            '\nWould you like me to make any changes or adjustments to the report?'
        )
        self._messenger.send_text(self.session_key, '\n'.join(lines))
