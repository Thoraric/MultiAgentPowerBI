"""Message formatting utilities for Teams channel responses.

Provides consistent, user-friendly message formatting including:
- Help text and menu prompts
- Run status and result formatting
- Progress indicators with step icons
- Destination scan summaries
- Data source inventory formatting

All functions return plain-text or Markdown strings suitable
for rendering in Microsoft Teams.
"""

from typing import Any, Dict, List


def format_name_with_optional_id(name: str, object_id: str, show_ids: bool) -> str:
    """Format a display name with an optional technical ID."""
    if show_ids and object_id:
        return f'{name} ({object_id})' if name else object_id
    return name or object_id or 'not selected'


def help_text() -> str:
    return (
        'I am your Power BI workflow assistant. Here is what I can do:\n\n'
        '**Create & Build**\n'
        '- `create power bi` — guided report creation from any data source\n'
        '- `create table from datasource` — generate a staging table from your last upload\n\n'
        '**Analyze & Review**\n'
        '- `analyst <question>` — data analysis with business context\n'
        '- `analyze visual <image-url>` — screenshot review with improvement suggestions\n'
        '- Upload an Excel/CSV file and I will proactively guide next steps\n\n'
        '**Manage & Track**\n'
        '- `what is happening` — plain-language progress summary\n\n'
        '**Preferences**\n'
        '- `show ids` / `hide ids` — toggle technical ID display\n'
        '- `help` — show this message'
    )


def prompt_menu() -> str:
    return (
        'What would you like to do?\n\n'
        '1) **Create Power BI** — build a new report from your data\n'
        '2) **Upload a file** — send an Excel/CSV and I will onboard it\n'
        '3) **Create staging table** — generate SQL from your last upload\n'
        '4) **Change report** — modify an existing report (e.g. "change report add a filter")\n'
        '5) **Analyst question** — ask a data question (e.g. "analyst summarize Q4 trends")\n'
        '6) **Analyze a visual** — upload a screenshot for review\n'
        '7) **What is happening** — see progress on current tasks\n\n'
        'Tip: just send `create power bi` and I will guide you step by step.'
    )


def small_talk_response() -> str:
    return (
        'Hi! I am your Power BI workflow assistant.\n\n'
        'I can help you design reports, stage data ingestion, and run analyst-style reviews.\n\n'
        'Try these:\n'
        '- `create power bi`\n'
        '- `analyst summarize the latest sales trend`\n'
        '- Or just upload an Excel file and I will take it from there.'
    )


def out_of_scope_response() -> str:
    return (
        'I specialize in Power BI workflows and data analysis.\n\n'
        'I can help with report creation, data ingestion, visual review, and analyst runs.\n'
        'Send `help` for a list of everything I can do, or `create power bi` to get started.'
    )


def live_progress_intro(text: str, has_excel_attachment: bool) -> str:
    """Quick acknowledgement for file attachment detection."""
    if has_excel_attachment:
        return 'I detected a datasource attachment — processing it now.'
    return ''


def format_run_status(run: Any) -> str:
    summary = run.summary or 'Processing...'
    return (
        f'**Task status: {run.status}**\n\n'
        f'{summary}'
    )


def format_run_result(run: Any) -> str:
    """Format the complete result of a run for the user.

    Extracts the proposal, planning summary, guidelines, and dataset info
    from the run artifacts and presents them in a readable format.
    """
    parts: list[str] = []

    # Extract useful info from artifacts
    clarification = _find_artifact(run.artifacts, 'clarification_request')
    if clarification and clarification.get('question'):
        return (
            'Before I continue, I need one clarification:\n'
            f"{clarification.get('question')}"
        )

    guidelines = _find_artifact(run.artifacts, 'dashboard_guidelines_rag')
    dataset = _find_artifact(run.artifacts, 'dataset_sample')
    context = _find_artifact(run.artifacts, 'context_snapshot')
    microsoft_lists = _find_artifact(run.artifacts, 'microsoft_lists_agent')
    sharepoint_files = _find_artifact(run.artifacts, 'sharepoint_files_agent')

    # Project context
    if context:
        facts = context.get('facts') or []
        display_name = context.get('display_name') or ''
        if display_name:
            parts.append(f'**Project:** {display_name}')
        if facts:
            parts.append(' | '.join(facts))

    # Dataset sample info
    if dataset and dataset.get('available'):
        cols = dataset.get('columns') or []
        if cols:
            parts.append(f'\n**Data columns available:** {", ".join(cols[:12])}')
        # Don't show internal file paths to users

    # Guidelines matched
    if guidelines:
        matches = guidelines.get('matches') or []
        if matches:
            parts.append('\n**Relevant guidelines:**')
            for match in matches[:3]:
                excerpt = match.get('excerpt') or match.get('chunk') or (match if isinstance(match, str) else str(match))
                if excerpt:
                    parts.append(f'> {str(excerpt)[:200]}')

    # Microsoft Lists scan summary
    if microsoft_lists and microsoft_lists.get('available'):
        matches = microsoft_lists.get('matching_lists') or []
        if matches:
            parts.append('\n**Matching Microsoft Lists:**')
            for row in matches[:5]:
                if not isinstance(row, dict):
                    continue
                site_name = row.get('site_name', 'Site')
                list_name = row.get('list_name', 'List')
                parts.append(f'- {site_name} / {list_name}')

    # SharePoint file scan summary
    if sharepoint_files and sharepoint_files.get('available'):
        matches = sharepoint_files.get('matching_files') or []
        if matches:
            parts.append('\n**Matching SharePoint files:**')
            for row in matches[:6]:
                if not isinstance(row, dict):
                    continue
                site_name = row.get('site_name', 'Site')
                file_name = row.get('file_name', 'File')
                parts.append(f'- {site_name}: {file_name}')

    # References section — link to every resource the system touched
    refs = _collect_references(run)
    if refs:
        parts.append('\n**References:**')
        parts.extend(refs)

    # Status line
    if run.status == 'blocked_for_approval':
        parts.append('\n⚠️ This task needs approval before it can proceed. Send `approve` to continue.')
    elif run.status == 'accepted':
        parts.append('\n✅ Task accepted and ready.')

    if not parts:
        parts.append(run.summary or 'Task created.')

    return '\n'.join(parts)


def _find_artifact(artifacts: list, artifact_type: str) -> dict | None:
    """Find an artifact by type in the run's artifact list."""
    for a in artifacts or []:
        if isinstance(a, dict) and a.get('type') == artifact_type:
            payload = a.get('payload')
            if isinstance(payload, dict):
                return payload
    return None


def _file_basename(path: str) -> str:
    """Extract the file name from a path."""
    return path.rsplit('/', 1)[-1].rsplit('\\', 1)[-1] if path else ''


def _collect_references(run: Any) -> list[str]:
    """Collect user-friendly references from run artifacts."""
    refs: list[str] = []

    # Guideline sources - show just the friendly name without path
    guidelines = _find_artifact(run.artifacts, 'dashboard_guidelines_rag')
    if guidelines:
        matches = guidelines.get('matches') or []
        sources_seen: set[str] = set()
        for m in matches:
            src = ''
            if isinstance(m, dict):
                src = m.get('source') or ''
            if src and src not in sources_seen:
                sources_seen.add(src)
                # Convert filename to friendly name
                basename = _file_basename(src).replace('_', ' ').replace('.md', '').replace('.txt', '')
                refs.append(f'- {basename.title()}')

    # Context snapshot — show project name not ID
    context = _find_artifact(run.artifacts, 'context_snapshot')
    if context:
        display_name = context.get('display_name') or ''
        if display_name:
            refs.append(f'- Project: {display_name}')

    # Governance - show policy info only if meaningful
    governance = _find_artifact(run.artifacts, 'governance')
    if governance:
        reason = governance.get('policy_reason') or ''
        if reason and governance.get('needs_approval'):
            refs.append(f'- Requires approval: {reason}')

    microsoft_lists = _find_artifact(run.artifacts, 'microsoft_lists_agent')
    if microsoft_lists:
        for row in (microsoft_lists.get('matching_lists') or [])[:5]:
            if not isinstance(row, dict):
                continue
            list_url = str(row.get('list_url') or '').strip()
            site_name = str(row.get('site_name') or 'Site').strip()
            list_name = str(row.get('list_name') or 'List').strip()
            label = f'{site_name} / {list_name}'
            refs.append(f'- List: [{label}]({list_url})' if list_url else f'- List: {label}')

    sharepoint_files = _find_artifact(run.artifacts, 'sharepoint_files_agent')
    if sharepoint_files:
        for row in (sharepoint_files.get('matching_files') or [])[:6]:
            if not isinstance(row, dict):
                continue
            file_url = str(row.get('webUrl') or '').strip()
            site_name = str(row.get('site_name') or 'Site').strip()
            file_name = str(row.get('file_name') or 'File').strip()
            label = f'{site_name}: {file_name}'
            refs.append(f'- File: [{label}]({file_url})' if file_url else f'- File: {label}')

    return refs


def data_source_inventory(sources: List[str]) -> str:
    lines = '\n'.join(f'- {s}' for s in sources)
    return (
        'Here are the data sources I can currently work with:\n'
        f'{lines}\n\n'
        'Send `create power bi` and I will guide you through connecting one.'
    )


def format_data_source_scan(
    scan: Dict[str, Any],
    managed_projects: List[Dict[str, Any]],
) -> str:
    """Format a live scan of the user's accessible data resources.

    Used by the keyword fallback path.  The LLM path uses
    ``DataSourceManager.scan()`` instead, which returns structured
    text for the LLM to compose into a natural response.
    """
    parts: list[str] = ['Here is what I found that you have access to:\n']

    # Fabric / Power BI workspaces
    fabric = scan.get('fabric_workspaces') or []
    if fabric:
        parts.append(f'**Power BI / Fabric workspaces** ({len(fabric)})')
        for ws in fabric[:10]:
            name = ws.get('name', 'workspace')
            ws_id = ws.get('id', '')
            url = f'https://app.powerbi.com/groups/{ws_id}' if ws_id else ''
            if url:
                parts.append(f'- [{name}]({url})')
            else:
                parts.append(f'- {name}')

    # SharePoint sites
    sites = scan.get('sharepoint_sites') or []
    if sites:
        parts.append(f'\n**SharePoint sites** ({len(sites)})')
        for site in sites[:10]:
            name = site.get('name', 'Site')
            url = site.get('webUrl', '')
            if url:
                parts.append(f'- [{name}]({url})')
            else:
                parts.append(f'- {name}')

    # Managed PBIP projects
    if managed_projects:
        parts.append(f'\n**Managed PBIP projects** ({len(managed_projects)})')
        for proj in managed_projects[:10]:
            display = proj.get('display_name') or proj.get('project_id', 'project')
            summary = proj.get('summary') or {}
            counts = summary.get('counts') or {}
            all_tables = summary.get('tables') or []
            data_sources = summary.get('data_sources') or []
            
            # Filter out internal Power BI tables
            user_tables = [
                t for t in all_tables
                if not (t.get('name', '').startswith('DateTableTemplate_')
                        or t.get('name', '').startswith('LocalDateTable_'))
            ]
            user_table_count = len(user_tables)
            measures = counts.get('measures', 0)
            
            # Show source type if available
            source_types = set()
            for ds in data_sources:
                ds_type = ds.get('type', '')
                if ds_type:
                    source_types.add(ds_type)
            detail_parts = []
            if user_table_count:
                detail_parts.append(f'{user_table_count} table{"s" if user_table_count != 1 else ""}')
            if measures:
                detail_parts.append(f'{measures} measure{"s" if measures != 1 else ""}')
            if source_types:
                detail_parts.append(f'{", ".join(source_types)}')
            detail = ', '.join(detail_parts)
            line = f'- {display}'
            if detail:
                line += f' ({detail})'
            parts.append(line)

    # Errors / permission issues
    errors = scan.get('errors') or []

    # If nothing found at all
    if not fabric and not sites and not managed_projects:
        parts.append(
            'I could not discover any resources with the current permissions.\n'
            'You can upload an Excel/CSV file directly in this chat, or send '
            '`create power bi` to start the guided setup.'
        )
        if errors:
            parts.append('\n_Some permissions may be needed:_')
            for err in errors:
                if 'SharePoint' in err:
                    parts.append('- SharePoint access is limited')
                elif 'Fabric' in err or 'Power BI' in err:
                    parts.append('- Some Power BI workspaces may require access')
                else:
                    parts.append('- Some resources could not be accessed')
    else:
        parts.append(
            '\nYou can also **upload an Excel or CSV file** directly in this chat. '
            'Send `create power bi` to start building a report from any of these sources.'
        )

    return '\n'.join(parts)


def format_destination_scan_summary(scan: Dict[str, Any]) -> str:
    fabric_count = len(scan.get('fabric_workspaces') or [])
    site_count = len(scan.get('sharepoint_sites') or [])
    lines = [f'**Discovery:** {fabric_count} Fabric workspace(s), {site_count} SharePoint site(s).']
    errors = scan.get('errors') or []
    if errors:
        lines.append('_Some discovery calls were limited by permissions — I may ask you to confirm manually._')
    return '\n'.join(lines)


def format_progress(steps: List[Dict[str, str]]) -> str:
    """Format a list of workflow steps with status indicators.

    Each step dict has 'name' and 'status' (one of 'done', 'active', 'pending').
    """
    icons = {'done': '✅', 'active': '⏳', 'pending': '⬚'}
    lines = [f"{icons.get(s['status'], '⬚')} {s['name']}" for s in steps]
    return '**Progress:**\n' + '\n'.join(lines)


FLOW_STEPS = [
    'Choose data source',
    'Upload data file',
    'Cloud ingestion plan',
    'Report name',
    'Publish destination',
    'Build request',
]


def flow_progress(current_step_index: int) -> str:
    """Generate a progress block for the guided Power BI flow."""
    steps = []
    for i, name in enumerate(FLOW_STEPS):
        if i < current_step_index:
            steps.append({'name': name, 'status': 'done'})
        elif i == current_step_index:
            steps.append({'name': name, 'status': 'active'})
        else:
            steps.append({'name': name, 'status': 'pending'})
    return format_progress(steps)
