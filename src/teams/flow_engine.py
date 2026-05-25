"""Guided workflow engine for multi-step Teams conversations.

Manages the state machine for the "create power bi" guided flow,
including destination discovery, auto-selection, and build submission.

Flow steps (in order):
  0. choose_data_source   – user picks a data source type
  1. upload_excel         – user uploads or pastes a file/URL
  2. cloud_ingestion      – choose Azure Blob / SharePoint / Fabric
  3. report_name          – give the report a name
  4. publish_target_type  – pick SharePoint / Fabric / both
  5. select_fabric_workspace / select_sharepoint_site / select_sharepoint_library
  6. _submit_build        – send the final request to company assistant
"""

import logging
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from config.settings import settings
from src.company_assistant import get_company_assistant_service
from src.teams import formatters
from src.teams.data_utils import (
    download_excel_to_temp,
    extract_attachments,
    infer_schema_and_staging_sql,
    looks_like_excel_url,
)

logger = logging.getLogger(__name__)

# Recognised file extensions for attachment detection
EXCEL_EXTENSIONS = {'.xlsx', '.xls', '.csv'}
IMAGE_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp'}


class FlowEngine:
    """Manages guided conversation workflows.

    Each flow is a state machine stored in the session store.
    The engine handles step transitions, destination discovery,
    auto-selection, and final build submission.
    """

    def __init__(self, session_store, graph_client):
        self._sessions = session_store
        self._graph = graph_client

    # ── flow lifecycle ──────────────────────────────────────────────────────

    def start_create_power_bi(self, session_key: str, data_source: str | None = None) -> str:
        """Start the guided Power BI report creation flow.

        If *data_source* is provided (e.g. from prior conversation context),
        pre-populate the data source step and skip straight to file upload.
        """
        previous = self._sessions.get(session_key) or {}

        if data_source:
            # Pre-populate and skip the choose step
            self._sessions.set(session_key, {
                'flow': 'create_power_bi',
                'step': 'upload_excel',
                'data': {'data_source': data_source},
                'last_artifacts': previous.get('last_artifacts', {}),
            })
            return (
                f'Great — using **{data_source}** as the data source.\n\n'
                f'{formatters.flow_progress(1)}\n\n'
                'Now upload an Excel/CSV file in this chat, or paste a file URL.'
            )

        self._sessions.set(session_key, {
            'flow': 'create_power_bi',
            'step': 'choose_data_source',
            'data': {},
            'last_artifacts': previous.get('last_artifacts', {}),
        })
        sources = self._available_data_sources()
        source_lines = '\n'.join(f'{i + 1}) {s}' for i, s in enumerate(sources))
        return (
            "Let's create a new Power BI report.\n\n"
            f'{formatters.flow_progress(0)}\n\n'
            'Which data source should we use?\n'
            f'{source_lines}\n\n'
            'Reply with a number or type a custom source name.'
        )

    def start_proactive_attachment(self, session_key: str, attachment: Dict[str, str]) -> str:
        """Start guided flow when a datasource attachment is detected before the user
        explicitly starts a flow.  Skips directly to cloud ingestion step."""
        previous = self._sessions.get(session_key) or {}
        self._sessions.set(session_key, {
            'flow': 'create_power_bi',
            'step': 'cloud_ingestion',
            'data': {
                'data_source': 'Excel upload in Teams chat',
                'excel_file_name': attachment.get('name') or 'uploaded.xlsx',
                'excel_file_url': attachment.get('contentUrl') or '',
                'excel_download_url': attachment.get('downloadUrl') or '',
            },
            'last_artifacts': previous.get('last_artifacts', {}),
        })
        return (
            'I detected your datasource attachment and captured it automatically.\n\n'
            f'{formatters.flow_progress(2)}\n\n'
            'How should we store/publish this so users can access it later?\n'
            '1) SharePoint / OneDrive\n'
            '2) Fabric workspace (Lakehouse + semantic model)\n'
            '3) Azure Blob staging + publish to Fabric\n\n'
            'Reply with 1–3.'
        )

    def cancel(self, session_key: str) -> str:
        """Cancel the current guided flow."""
        self._sessions.pop(session_key)
        return 'Flow canceled. Send `create power bi` to start again.'

    # ── step dispatcher ─────────────────────────────────────────────────────

    def handle_step(
        self, session_key: str, text: str, lowered: str,
        attachments: List[Dict[str, Any]], show_ids: bool = False,
    ) -> Optional[str]:
        """Process user input for the current flow step.

        Returns the response message, or None if no flow is active.
        """
        session = self._sessions.get(session_key)
        if not session:
            return None

        if lowered in {'cancel', 'stop', 'exit'}:
            return self.cancel(session_key)

        if session.get('flow') != 'create_power_bi':
            return None

        step = str(session.get('step') or '')
        data = session.setdefault('data', {})
        data['show_ids'] = show_ids

        handler = getattr(self, f'_step_{step}', None)
        if handler is None:
            return None

        result = handler(session_key, session, data, text, lowered, attachments)
        return result

    # ── individual step handlers ────────────────────────────────────────────

    def _step_choose_data_source(
        self, session_key, session, data, text, lowered, attachments,
    ) -> str:
        """Step 0: resolve user's data-source pick (by number or free text)."""
        sources = self._available_data_sources()
        chosen = self._resolve_choice(text, sources)
        data['data_source'] = chosen
        session['step'] = 'upload_excel'
        self._sessions.set(session_key, session)
        return (
            f'Selected source: **{chosen}**\n\n'
            f'{formatters.flow_progress(1)}\n\n'
            'Now upload an Excel/CSV file in this chat, or paste a file URL.'
        )

    def _step_upload_excel(
        self, session_key, session, data, text, lowered, attachments,
    ) -> str:
        """Step 1: capture an Excel/CSV file — either from a Teams attachment
        or a pasted download URL.  Transitions to cloud_ingestion."""
        excel_items = extract_attachments(attachments, EXCEL_EXTENSIONS)
        if excel_items:
            data['excel_file_name'] = excel_items[0]['name']
            data['excel_file_url'] = excel_items[0].get('contentUrl') or ''
            data['excel_download_url'] = excel_items[0].get('downloadUrl') or ''
        elif text:
            val = text.strip()
            if val.lower().startswith(('http://', 'https://')):
                data['excel_file_url'] = val
                data['excel_file_name'] = val.rsplit('/', 1)[-1] or 'uploaded.xlsx'
            else:
                data['excel_file_name'] = val
        else:
            return 'Please upload an Excel/CSV file or type the file name to continue.'

        session['step'] = 'cloud_ingestion'
        self._sessions.set(session_key, session)
        return (
            f'File captured: **{data.get("excel_file_name")}**\n\n'
            f'{formatters.flow_progress(2)}\n\n'
            'How should we ingest this file to cloud?\n'
            '1) Azure Blob Storage\n'
            '2) SharePoint / OneDrive\n'
            '3) Fabric Lakehouse\n\n'
            'Reply with 1–3.'
        )

    def _step_cloud_ingestion(
        self, session_key, session, data, text, lowered, attachments,
    ) -> str:
        """Step 2: choose how the file is ingested into the cloud.
        Triggers actual ingestion and schema inference."""
        options = ['Azure Blob Storage', 'SharePoint / OneDrive', 'Fabric Lakehouse']
        data['cloud_ingestion_plan'] = self._resolve_choice(text, options)

        ingestion_msg = self._queue_excel_ingestion(data)
        session['step'] = 'report_name'
        self._sessions.set(session_key, session)
        return (
            f'Cloud ingestion: **{data["cloud_ingestion_plan"]}**\n\n'
            f'{formatters.flow_progress(3)}\n\n'
            f'{ingestion_msg}\n\n'
            'What should the Power BI report be named?'
        )

    def _step_report_name(
        self, session_key, session, data, text, lowered, attachments,
    ) -> str:
        """Step 3: capture the desired report name and run a destination scan
        (Fabric workspaces + SharePoint sites) via the Graph client."""
        report_name = text.strip()
        if not report_name:
            return 'Please provide a report name.'

        data['report_name'] = report_name
        data.setdefault('destination_scan', self._graph.scan_publish_destinations())
        session['step'] = 'publish_target_type'
        self._sessions.set(session_key, session)
        scan_summary = formatters.format_destination_scan_summary(data.get('destination_scan') or {})
        return (
            f'Report name: **{report_name}**\n\n'
            f'{formatters.flow_progress(4)}\n\n'
            f'{scan_summary}\n\n'
            'Where should I publish so users can access the result?\n'
            '1) SharePoint document library\n'
            '2) Fabric workspace\n'
            '3) Both SharePoint and Fabric\n\n'
            'Reply with 1–3 or type a custom destination.'
        )

    def _step_publish_target_type(
        self, session_key, session, data, text, lowered, attachments,
    ) -> str:
        """Step 4: choose publish destination type.  When only one workspace or
        site exists, auto-select it to reduce friction.  May skip straight
        to _submit_build if all destinations resolve automatically."""
        options = ['SharePoint document library', 'Fabric workspace', 'Both SharePoint and Fabric']
        chosen = self._resolve_choice(text, options)
        data['publish_target'] = chosen
        show_ids = bool(data.get('show_ids'))
        auto_msgs: List[str] = []

        needs_fabric = 'fabric' in chosen.lower() or 'both' in chosen.lower()
        needs_sp = 'sharepoint' in chosen.lower() or 'both' in chosen.lower()

        if needs_fabric:
            fabric_items = (data.get('destination_scan') or {}).get('fabric_workspaces') or []
            if len(fabric_items) == 1:
                ws = fabric_items[0]
                data['fabric_workspace_id'] = ws.get('id')
                data['fabric_workspace_name'] = ws.get('name')
                auto_msgs.append(
                    'Auto-selected Fabric workspace: '
                    + formatters.format_name_with_optional_id(
                        data['fabric_workspace_name'], data['fabric_workspace_id'], show_ids,
                    )
                )

        if needs_fabric and not data.get('fabric_workspace_id'):
            session['step'] = 'select_fabric_workspace'
            self._sessions.set(session_key, session)
            prompt = self._prompt_fabric_workspace(data, show_ids)
            return self._join_messages(auto_msgs, prompt)

        if needs_sp:
            selection = self._auto_select_sharepoint(data, show_ids)
            auto_msgs.extend(selection.get('messages') or [])

            if not selection.get('site_selected'):
                session['step'] = 'select_sharepoint_site'
                self._sessions.set(session_key, session)
                return self._join_messages(auto_msgs, self._prompt_sharepoint_site(data, show_ids))

            if not selection.get('library_selected'):
                session['step'] = 'select_sharepoint_library'
                self._sessions.set(session_key, session)
                return self._join_messages(auto_msgs, self._prompt_sharepoint_library(data, show_ids))

        return self._join_messages(auto_msgs, self._submit_build(session_key, data))

    def _step_select_fabric_workspace(
        self, session_key, session, data, text, lowered, attachments,
    ) -> str:
        """Step 5a: user picks a specific Fabric workspace from the list."""
        resolution = self._resolve_fabric_workspace(text, data)
        if not resolution.get('ok'):
            return str(resolution.get('message'))
        data['fabric_workspace_id'] = resolution['id']
        data['fabric_workspace_name'] = resolution['name']
        show_ids = bool(data.get('show_ids'))

        if 'both' in str(data.get('publish_target') or '').lower():
            selection = self._auto_select_sharepoint(data, show_ids)
            msgs = [
                'Fabric workspace: **'
                + formatters.format_name_with_optional_id(
                    data['fabric_workspace_name'], data['fabric_workspace_id'], show_ids,
                ) + '**',
            ]
            msgs.extend(selection.get('messages') or [])

            if not selection.get('site_selected'):
                session['step'] = 'select_sharepoint_site'
                self._sessions.set(session_key, session)
                return self._join_messages(msgs, self._prompt_sharepoint_site(data, show_ids))

            if not selection.get('library_selected'):
                session['step'] = 'select_sharepoint_library'
                self._sessions.set(session_key, session)
                return self._join_messages(msgs, self._prompt_sharepoint_library(data, show_ids))

            return self._join_messages(msgs, self._submit_build(session_key, data))

        return self._submit_build(session_key, data)

    def _step_select_sharepoint_site(
        self, session_key, session, data, text, lowered, attachments,
    ) -> str:
        """Step 5b: user picks a SharePoint site.  On success, fetches the
        site's document libraries and transitions to library selection."""
        resolution = self._resolve_sharepoint_site(text, data)
        if not resolution.get('ok'):
            return str(resolution.get('message'))
        data['sharepoint_site_id'] = resolution['id']
        data['sharepoint_site_name'] = resolution['name']
        data['sharepoint_site_url'] = resolution.get('url', '')
        data['sharepoint_libraries'] = self._graph.list_sharepoint_libraries(data['sharepoint_site_id'])
        session['step'] = 'select_sharepoint_library'
        self._sessions.set(session_key, session)
        return self._prompt_sharepoint_library(data, bool(data.get('show_ids')))

    def _step_select_sharepoint_library(
        self, session_key, session, data, text, lowered, attachments,
    ) -> str:
        """Step 5c: user picks a document library within the chosen site.
        This is the final selection step before build submission."""
        resolution = self._resolve_sharepoint_library(text, data)
        if not resolution.get('ok'):
            return str(resolution.get('message'))
        data['sharepoint_library_id'] = resolution['id']
        data['sharepoint_library_name'] = resolution['name']
        return self._submit_build(session_key, data)

    # ── build submission ─────────────────────────────────────────────────────

    def _submit_build(self, session_key: str, flow_data: Dict[str, Any]) -> str:
        """Submit the final build request to the company assistant."""
        service = get_company_assistant_service()
        auth_mode = flow_data.get('auth_mode') or self._infer_auth_mode(flow_data)
        flow_data['auth_mode'] = auth_mode

        request_text = (
            'Create a new Power BI report with guided setup details.\n'
            f"Data source: {flow_data.get('data_source', 'not provided')}\n"
            f"Excel file: {flow_data.get('excel_file_name', 'not provided')}\n"
            f"Cloud ingestion plan: {flow_data.get('cloud_ingestion_plan', 'not provided')}\n"
            f"Ingestion batch id: {flow_data.get('ingestion_batch_id', 'not available')}\n"
            f"Report name: {flow_data.get('report_name', 'not provided')}\n"
            f"Publish target: {flow_data.get('publish_target', 'not provided')}\n"
            f"Auth mode: {auth_mode}\n"
            f"Fabric workspace: {flow_data.get('fabric_workspace_name', '')} ({flow_data.get('fabric_workspace_id', '')})\n"
            f"SharePoint site: {flow_data.get('sharepoint_site_name', '')} ({flow_data.get('sharepoint_site_url', '')})\n"
            f"SharePoint library: {flow_data.get('sharepoint_library_name', '')} ({flow_data.get('sharepoint_library_id', '')})\n"
            f"Suggested staging table SQL:\n{flow_data.get('staging_table_sql', 'not available')}\n"
            'Return an implementation checklist and required approvals.'
        )
        run = service.submit_request(
            project_id=settings.teams_bridge_default_project_id,
            mode='analyze',
            request_text=request_text,
            require_approval=settings.teams_bridge_default_require_approval,
            target_environment=settings.teams_bridge_default_target_environment,
        )

        # Save artifacts for subsequent commands
        self._sessions.set(session_key, {
            'flow': None,
            'step': None,
            'data': {},
            'last_artifacts': {
                'run_id': run.run_id,
                'report_name': flow_data.get('report_name', ''),
                'publish_target': flow_data.get('publish_target', ''),
                'auth_mode': auth_mode,
                'fabric_workspace_name': flow_data.get('fabric_workspace_name', ''),
                'fabric_workspace_id': flow_data.get('fabric_workspace_id', ''),
                'sharepoint_site_name': flow_data.get('sharepoint_site_name', ''),
                'sharepoint_site_url': flow_data.get('sharepoint_site_url', ''),
                'sharepoint_library_name': flow_data.get('sharepoint_library_name', ''),
                'staging_table_sql': flow_data.get('staging_table_sql', ''),
                'schema_summary': flow_data.get('schema_summary', ''),
                'data_source': flow_data.get('data_source', ''),
                'ingestion_batch_id': flow_data.get('ingestion_batch_id', ''),
            },
        })

        show_ids = bool(flow_data.get('show_ids'))

        all_done = formatters.flow_progress(6)

        # Build reference links
        ref_lines: list[str] = []
        fabric_ws_id = flow_data.get('fabric_workspace_id') or ''
        fabric_ws_name = flow_data.get('fabric_workspace_name') or ''
        sp_site_url = flow_data.get('sharepoint_site_url') or ''
        sp_site_name = flow_data.get('sharepoint_site_name') or ''
        sp_lib_name = flow_data.get('sharepoint_library_name') or ''

        if fabric_ws_id:
            pbi_url = f'https://app.powerbi.com/groups/{fabric_ws_id}'
            ref_lines.append(f'- Fabric workspace: [{fabric_ws_name or fabric_ws_id}]({pbi_url})')
        if sp_site_url:
            lib_label = f' / {sp_lib_name}' if sp_lib_name else ''
            ref_lines.append(f'- SharePoint: [{sp_site_name or sp_site_url}{lib_label}]({sp_site_url})')
        if flow_data.get('excel_file_url'):
            ref_lines.append(f'- Source file: `{flow_data.get("excel_file_name", "uploaded file")}`')
        if flow_data.get('data_source'):
            ref_lines.append(f'- Data source: {flow_data["data_source"]}')

        refs_block = ''
        if ref_lines:
            refs_block = '\n**References:**\n' + '\n'.join(ref_lines) + '\n'

        return (
            f'**Build request submitted!**\n\n{all_done}\n\n'
            f'**Status:** {run.status}\n'
            f'**Publish target:** {flow_data.get("publish_target", "not provided")}\n'
            f'{refs_block}\n'
            'I am now working on your report. Send `what is happening` for updates.'
        )

    # ── flow recovery ────────────────────────────────────────────────────────

    def should_recover(self, session_key: str, text: str, lowered: str) -> bool:
        """Check if the user's message looks like a flow response (bare number
        or Excel URL) even though there is no active session.  This can
        happen if the container recycled mid-conversation."""
        if self._sessions.get(session_key):
            return False
        if lowered in {'1', '2', '3', '4'}:
            return True
        if looks_like_excel_url(text.strip()):
            return True
        return False

    def recover_flow(self, session_key: str, text: str, lowered: str, show_ids: bool) -> Optional[str]:
        """Attempt to restart the guided flow and replay the user's input,
        giving the impression that nothing was lost."""
        if lowered in {'1', '2', '3', '4'}:
            self.start_create_power_bi(session_key)
            result = self.handle_step(session_key, text, lowered, [], show_ids=show_ids)
            if result:
                return (
                    '_I rehydrated your guided flow and resumed from your last step._\n\n'
                    + result
                )
            return None

        if looks_like_excel_url(text.strip()):
            url = text.strip()
            previous = self._sessions.get(session_key) or {}
            self._sessions.set(session_key, {
                'flow': 'create_power_bi',
                'step': 'cloud_ingestion',
                'data': {
                    'data_source': 'Excel upload in Teams chat',
                    'excel_file_name': url.rsplit('/', 1)[-1] or 'uploaded.xlsx',
                    'excel_file_url': url,
                    'excel_download_url': '',
                },
                'last_artifacts': previous.get('last_artifacts', {}),
            })
            return (
                '_I detected an Excel URL and resumed the guided flow._\n\n'
                'How should we ingest this file to cloud?\n'
                '1) Azure Blob Storage\n'
                '2) SharePoint / OneDrive\n'
                '3) Fabric Lakehouse\n\n'
                'Reply with 1–3.'
            )
        return None

    # ── destination prompts ──────────────────────────────────────────────────

    def _prompt_fabric_workspace(self, data: Dict, show_ids: bool) -> str:
        """Build numbered list of available Fabric workspaces."""
        workspaces = (data.get('destination_scan') or {}).get('fabric_workspaces') or []
        if not workspaces:
            return (
                'I could not auto-discover Fabric workspaces with the current permissions.\n'
                'Please type the workspace name or ID you want to use.'
            )
        opts = '\n'.join(
            f"{i + 1}) {formatters.format_name_with_optional_id(w['name'], w['id'], show_ids)}"
            for i, w in enumerate(workspaces[:15])
        )
        return (
            'I found these Fabric workspaces you have access to:\n'
            f'{opts}\n\n'
            'Reply with the number, name, or ID.'
        )

    def _prompt_sharepoint_site(self, data: Dict, show_ids: bool) -> str:
        """Build numbered list of available SharePoint sites."""
        sites = (data.get('destination_scan') or {}).get('sharepoint_sites') or []
        if not sites:
            return (
                'I could not auto-discover SharePoint sites with the current permissions.\n'
                'Please type the site URL (e.g. `https://contoso.sharepoint.com/sites/finance`).'
            )
        opts = '\n'.join(
            f"{i + 1}) {formatters.format_name_with_optional_id(s['name'], s['id'], show_ids)} — {s.get('webUrl', '')}"
            for i, s in enumerate(sites[:15])
        )
        return (
            'I found these SharePoint sites:\n'
            f'{opts}\n\n'
            'Reply with the number, name, or URL.'
        )

    def _prompt_sharepoint_library(self, data: Dict, show_ids: bool) -> str:
        """Build numbered list of document libraries for the selected site."""
        libraries = data.get('sharepoint_libraries') or []
        if not libraries:
            return (
                'I could not list document libraries for that site.\n'
                'Please type the library name (e.g. `Documents` or `Shared Documents`).'
            )
        opts = '\n'.join(
            f"{i + 1}) {formatters.format_name_with_optional_id(lib['name'], lib['id'], show_ids)}"
            for i, lib in enumerate(libraries[:20])
        )
        return (
            'Which document library should I use?\n'
            f'{opts}\n\n'
            'Reply with the number or name.'
        )

    # ── auto-selection helpers ───────────────────────────────────────────────

    def _auto_select_sharepoint(self, data: Dict, show_ids: bool) -> Dict[str, Any]:
        """When only one SharePoint site / library exists, auto-select it to
        reduce friction.  Returns a dict with 'site_selected', 'library_selected'
        flags and any auto-selection messages."""
        result: Dict[str, Any] = {'site_selected': False, 'library_selected': False, 'messages': []}
        sites = (data.get('destination_scan') or {}).get('sharepoint_sites') or []

        if not data.get('sharepoint_site_id') and len(sites) == 1:
            site = sites[0]
            data['sharepoint_site_id'] = site['id']
            data['sharepoint_site_name'] = site['name']
            data['sharepoint_site_url'] = site.get('webUrl', '')
            result['messages'].append(
                'Auto-selected SharePoint site: **'
                + formatters.format_name_with_optional_id(site['name'], site['id'], show_ids)
                + f"** ({data['sharepoint_site_url']})"
            )

        if data.get('sharepoint_site_id'):
            result['site_selected'] = True
            libraries = data.get('sharepoint_libraries')
            if not isinstance(libraries, list) or not libraries:
                libraries = self._graph.list_sharepoint_libraries(data['sharepoint_site_id'])
                data['sharepoint_libraries'] = libraries

            if not data.get('sharepoint_library_id') and len(libraries) == 1:
                lib = libraries[0]
                data['sharepoint_library_id'] = lib['id']
                data['sharepoint_library_name'] = lib['name']
                result['messages'].append(
                    'Auto-selected library: **'
                    + formatters.format_name_with_optional_id(lib['name'], lib['id'], show_ids)
                    + '**'
                )

            if data.get('sharepoint_library_id'):
                result['library_selected'] = True

        return result

    # ── choice resolution ────────────────────────────────────────────────────

    def _resolve_choice(self, raw: str, options: List[str]) -> str:
        """Resolve user input to an option — by 1-based index or free text."""
        text = raw.strip()
        if text.isdigit():
            idx = int(text) - 1
            if 0 <= idx < len(options):
                return options[idx]
        return text

    def _resolve_item_choice(self, raw: str, items: List[Dict], keys: tuple) -> Dict[str, Any]:
        """Generic fuzzy resolver: matches user input against dict items by
        index, exact key match, or substring.  Returns {'ok': True, 'item': ...}
        on success, or {'ok': False, 'message': ...} on ambiguity/miss."""
        text = raw.strip()
        if not text:
            return {'ok': False, 'message': 'Please choose one of the listed options.'}

        if text.isdigit():
            idx = int(text) - 1
            if 0 <= idx < len(items):
                return {'ok': True, 'item': items[idx]}
            return {'ok': False, 'message': f'Option {text} is out of range.'}

        low = text.lower()
        exact, partial = [], []
        for item in items:
            vals = [str(item.get(k) or '').lower() for k in keys]
            if low in vals:
                exact.append(item)
            elif any(low in v for v in vals):
                partial.append(item)

        matches = exact or partial
        if len(matches) == 1:
            return {'ok': True, 'item': matches[0]}
        if len(matches) > 1:
            labels = '\n'.join(f"- {m.get('name') or m.get('id')}" for m in matches[:8])
            return {'ok': False, 'message': f'Multiple matches found. Please be more specific:\n{labels}'}
        return {'ok': False, 'message': 'No match found. Please choose by number or provide the exact name.'}

    def _resolve_fabric_workspace(self, raw: str, data: Dict) -> Dict[str, Any]:
        """Resolve user input to a Fabric workspace, falling back to free text
        if no workspaces were discovered."""
        workspaces = (data.get('destination_scan') or {}).get('fabric_workspaces') or []
        if not workspaces:
            text = raw.strip()
            if not text:
                return {'ok': False, 'message': 'Please provide a workspace name or ID.'}
            return {'ok': True, 'id': text, 'name': text}
        res = self._resolve_item_choice(raw, workspaces, ('name', 'id'))
        if res.get('ok'):
            item = res['item']
            return {'ok': True, 'id': item['id'], 'name': item['name']}
        return res

    def _resolve_sharepoint_site(self, raw: str, data: Dict) -> Dict[str, Any]:
        """Resolve user input to a SharePoint site (by number, name, or URL)."""
        sites = (data.get('destination_scan') or {}).get('sharepoint_sites') or []
        text = raw.strip()
        if not sites:
            if text.lower().startswith(('http://', 'https://')):
                return {'ok': True, 'id': text, 'name': text, 'url': text}
            return {'ok': False, 'message': 'Please provide a full SharePoint site URL.'}
        res = self._resolve_item_choice(raw, sites, ('name', 'webUrl', 'id'))
        if res.get('ok'):
            item = res['item']
            return {'ok': True, 'id': item['id'], 'name': item['name'], 'url': item.get('webUrl', '')}
        return res

    def _resolve_sharepoint_library(self, raw: str, data: Dict) -> Dict[str, Any]:
        """Resolve user input to a SharePoint document library."""
        libraries = data.get('sharepoint_libraries') or []
        if not libraries:
            text = raw.strip()
            if not text:
                return {'ok': False, 'message': 'Please provide a library name.'}
            return {'ok': True, 'id': text, 'name': text}
        res = self._resolve_item_choice(raw, libraries, ('name', 'id'))
        if res.get('ok'):
            item = res['item']
            return {'ok': True, 'id': item['id'], 'name': item['name']}
        return res

    # ── data ingestion helpers ───────────────────────────────────────────────

    def _queue_excel_ingestion(self, data: Dict) -> str:
        """Download the user's file, infer schema + staging SQL, then queue
        an upload via the company assistant service.  Cleans up temp files
        afterwards."""
        service = get_company_assistant_service()
        staged_path, cleanup, note = self._resolve_excel(data)
        if staged_path is None:
            return (
                'I could not fetch the file automatically. '
                'Please upload via API or share a reachable cloud file URL.\n'
                f'_Note: {note}_'
            )
        try:
            summary, sql = infer_schema_and_staging_sql(staged_path)
            if summary:
                data['schema_summary'] = summary
            if sql:
                data['staging_table_sql'] = sql

            record = service.queue_data_upload(
                project_id=settings.teams_bridge_default_project_id,
                source_file_name=staged_path.name,
                replace_strategy='incremental',
                dataset_key='default',
                file_path=staged_path,
            )
            data['ingestion_batch_id'] = record.ingestion_batch_id
            data['upload_id'] = record.upload_id
            return (
                f'Ingestion queued: upload `{record.upload_id}`, batch `{record.ingestion_batch_id}`, '
                f'status {record.status}.\n'
                f'Staging table prepared: {summary or "schema not detected"}.'
            )
        finally:
            if cleanup:
                try:
                    staged_path.unlink(missing_ok=True)
                    shutil.rmtree(staged_path.parent, ignore_errors=True)
                except Exception:
                    logger.warning('Failed to clean up temp file: %s', staged_path)

    def _resolve_excel(self, data: Dict) -> tuple:
        """Download the Excel/CSV from a Teams attachment URL or direct link.
        Returns (Path | None, needs_cleanup: bool, note: str)."""
        file_name = str(data.get('excel_file_name') or '').strip()
        url = str(data.get('excel_download_url') or data.get('excel_file_url') or '').strip()
        if url:
            return download_excel_to_temp(url, file_name or 'teams-upload.xlsx')
        return None, False, 'No attachment or URL provided.'

    # ── utility ──────────────────────────────────────────────────────────────

    def _available_data_sources(self) -> List[str]:
        """Return the list of data source options presented in step 0."""
        sources = ['Excel upload in Teams chat', 'Managed PBIP project repository']
        if settings.azure_storage_account:
            sources.append('Azure Blob Storage')
        sources.extend(['SharePoint / OneDrive', 'Fabric Lakehouse'])
        return sources

    @staticmethod
    def _infer_auth_mode(data: Dict) -> str:
        """Guess whether service-principal auth is available based on
        what was discovered during the destination scan."""
        scan = data.get('destination_scan') or {}
        if scan.get('fabric_workspaces') or scan.get('sharepoint_sites'):
            return 'service_principal'
        return 'delegated_user_or_manual'

    @staticmethod
    def _join_messages(prefix_msgs: List[str], main: str) -> str:
        """Concatenate auto-selection messages with the main prompt."""
        if prefix_msgs:
            return '\n\n'.join(['\n'.join(prefix_msgs), main])
        return main
