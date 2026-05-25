"""Data source discovery and project management.

Handles scanning for available data sources (Fabric workspaces,
SharePoint sites, managed PBIP projects) and initiating dashboard
creation from existing project data.
"""

import logging
from typing import Any, Dict, List

from config.settings import settings
from src.teams import formatters
from src.teams.graph_client import MicrosoftGraphClient
from src.teams.session_store import SessionStore

logger = logging.getLogger(__name__)


class DataSourceManager:
    """Discovers available data sources and creates dashboards from them.

    Queries the Microsoft Graph API for Fabric workspaces and SharePoint
    sites, and checks the local PBIP project registry for managed projects.
    """

    def __init__(self, sessions: SessionStore, graph: MicrosoftGraphClient):
        self._sessions = sessions
        self._graph = graph

    # -- data source scanning ------------------------------------------------

    def scan(self) -> str:
        """Scan all accessible data sources and return structured text.

        Returns a human-readable, structured summary for the LLM to
        compose into a natural conversational response.  Includes:
        - Fabric / Power BI workspaces with direct URLs
        - SharePoint sites with direct URLs
        - Managed PBIP projects with table/column counts
        - Permission errors (if any)
        """
        scan = self._graph.scan_publish_destinations()

        # Load managed PBIP projects from the project registry
        projects = self._load_managed_projects()

        parts: List[str] = []

        # -- Fabric / Power BI workspaces ------------------------------------
        fabric = scan.get('fabric_workspaces') or []
        if fabric:
            parts.append(f'Power BI / Fabric workspaces ({len(fabric)}):')
            for ws in fabric[:10]:
                name = ws.get('name', 'workspace')
                ws_id = ws.get('id', '')
                url = f'https://app.powerbi.com/groups/{ws_id}' if ws_id else ''
                parts.append(f'  - {name} — {url}' if url else f'  - {name}')

        # -- SharePoint sites ------------------------------------------------
        sites = scan.get('sharepoint_sites') or []
        if sites:
            parts.append(f'SharePoint sites ({len(sites)}):')
            for site in sites[:10]:
                name = site.get('name', 'Site')
                url = site.get('webUrl', '')
                parts.append(f'  - {name} — {url}' if url else f'  - {name}')

        # -- Managed PBIP projects -------------------------------------------
        if projects:
            parts.append(f'Managed PBIP projects ({len(projects)}):')
            for proj in projects[:10]:
                display = proj.get('display_name') or proj.get('project_id', 'project')
                summary = proj.get('summary') or {}
                counts = summary.get('counts') or {}
                tables = summary.get('tables') or []
                data_sources = summary.get('data_sources') or []

                # Filter out internal Power BI tables (DateTableTemplate_*, LocalDateTable_*)
                user_tables = [
                    t for t in tables
                    if not (t.get('name', '').startswith('DateTableTemplate_')
                            or t.get('name', '').startswith('LocalDateTable_'))
                ]

                # Build a compact detail string
                source_types = ', '.join(
                    ds.get('type', '') for ds in data_sources if ds.get('type')
                )
                # Show only user-facing table names
                table_names = ', '.join(t.get('name', '') for t in user_tables[:5])
                
                # Use filtered table count for display
                user_table_count = len(user_tables)
                detail = f'{user_table_count} table{"s" if user_table_count != 1 else ""}'
                if counts.get('measures'):
                    detail += f', {counts["measures"]} measure{"s" if counts["measures"] != 1 else ""}'
                if source_types:
                    detail += f' ({source_types})'
                if table_names:
                    detail += f' — {table_names}'

                parts.append(f'  - {display}: {detail}')
                parts.append('    Ready to use — just say "create a dashboard" to get started.')

        # -- Permission errors -----------------------------------------------
        errors = scan.get('errors') or []
        if errors:
            # Translate technical errors into user-friendly messages
            parts.append('Some sources may need additional permissions:')
            for err in errors:
                if 'SharePoint' in err:
                    parts.append('  - SharePoint access is limited — contact your admin for permissions')
                elif 'Fabric' in err or 'Power BI' in err:
                    parts.append('  - Some Power BI workspaces may require additional permissions')
                else:
                    parts.append('  - Some resources could not be accessed')

        if not parts:
            parts.append('No data sources found with current permissions.')

        return '\n'.join(parts)

    # -- project details -----------------------------------------------------

    def get_project_details(self, session_key: str, project_name: str) -> str:
        """Look up detailed metadata for a managed project.

        Performs a fuzzy match on the project display name or ID,
        then returns tables, columns, measures, data sources, paths,
        and context file links in a Markdown-formatted response.
        """
        projects = self._load_managed_projects()
        if projects is None:
            return f'I couldn\'t find project "{project_name}". Please check the name and try again.'

        # Fuzzy match on display name or project ID
        match = self._fuzzy_match_project(project_name, projects)
        if not match:
            available = ', '.join(
                p.get('display_name', p.get('project_id', '?')) for p in projects[:10]
            )
            return f'I couldn\'t find "{project_name}". Available projects: {available}'

        # Extract project metadata
        summary = match.get('summary') or {}
        counts = summary.get('counts') or {}
        all_tables = summary.get('tables') or []
        data_sources = summary.get('data_sources') or []
        display = match.get('display_name') or match.get('project_id', '')

        # Filter out internal Power BI tables
        tables = [
            t for t in all_tables
            if not (t.get('name', '').startswith('DateTableTemplate_')
                    or t.get('name', '').startswith('LocalDateTable_'))
        ]

        parts = [f'**{display}**\n']

        # Data source info (user-friendly)
        if data_sources:
            parts.append('**Data sources:**')
            for ds in data_sources:
                ds_name = ds.get('name', 'Data source')
                ds_type = ds.get('type', '')
                line = f'- {ds_name}'
                if ds_type:
                    line += f' ({ds_type})'
                parts.append(line)

        # Table listing (filtered for user tables only)
        if tables:
            user_table_count = len(tables)
            parts.append(f'\n**Tables** ({user_table_count}):')
            for t in tables[:10]:
                tname = t.get('name', '?')
                cols = t.get('columns') or []
                measures = t.get('measures') or []
                
                # Format columns nicely without technical details
                clean_cols = [c.split('=')[0].strip() if '=' in c else c for c in cols[:8]]
                col_str = ', '.join(clean_cols)
                if len(cols) > 8:
                    col_str += f' (+{len(cols) - 8} more)'
                line = f'- **{tname}**: {col_str}'
                if measures:
                    line += f' | {len(measures)} measure{"s" if len(measures) != 1 else ""}'
                parts.append(line)

        # Summary counts (use filtered count)
        user_table_count = len(tables)
        measure_count = counts.get('measures', 0)
        relationship_count = counts.get('relationships', 0)
        
        summary_parts = []
        if user_table_count:
            summary_parts.append(f'{user_table_count} table{"s" if user_table_count != 1 else ""}')
        if measure_count:
            summary_parts.append(f'{measure_count} measure{"s" if measure_count != 1 else ""}')
        if relationship_count:
            summary_parts.append(f'{relationship_count} relationship{"s" if relationship_count != 1 else ""}')
        
        if summary_parts:
            parts.append(f'\n**Summary:** {", ".join(summary_parts)}')

        # Don't show internal paths to users - they don't need them

        # Context file - only show if user-relevant (external URL)
        ctx = match.get('context') or {}
        if isinstance(ctx, dict):
            blob_url = ctx.get('blob_url', '')
            orig_file = ctx.get('original_filename', '')
            if blob_url and orig_file:
                parts.append(f'\n**Source file:** [{orig_file}]({blob_url})')

        # Add helpful next steps
        parts.append('\n**What you can do:**')
        parts.append('- Say "create a dashboard" to build a report from this data')
        parts.append('- Ask me questions about the data')
        parts.append('- Say "analyze" to get insights')

        # Persist project in session for context carry-forward
        self._sessions.update(session_key, last_artifacts={
            'project_name': display,
            'project_id': match.get('project_id', ''),
            'dataset_columns': [
                c for t in tables for c in (t.get('columns') or [])[:5]
            ][:15],
        })

        return '\n'.join(parts)

    # -- dashboard creation --------------------------------------------------

    def create_dashboard(
        self, session_key: str, project_name: str, report_name: str = '',
    ) -> str:
        """Create a dashboard from a managed PBIP project — skip file upload.

        Fuzzy-matches the project name, pre-populates the flow with project
        data, and jumps directly to the publish-destination selection step.
        """
        projects = self._load_managed_projects()
        if not projects:
            return f'Could not find "{project_name}" as a managed project.'

        # Fuzzy match
        match = self._fuzzy_match_project(project_name, projects)
        if not match:
            return f'"{project_name}" not found as a managed project.'

        display = match.get('display_name') or match.get('project_id', '')
        auto_name = report_name or f'{display} Dashboard'

        # Skip upload+ingestion → go straight to publish destination selection
        previous = self._sessions.get(session_key) or {}
        scan = self._graph.scan_publish_destinations()
        self._sessions.set(session_key, {
            'flow': 'create_power_bi',
            'step': 'publish_target_type',
            'data': {
                'data_source': f'Managed project: {display}',
                'excel_file_name': '',
                'cloud_ingestion_plan': 'Already managed in PBIP repository',
                'report_name': auto_name,
                'destination_scan': scan,
                'managed_project_id': match.get('project_id', ''),
            },
            'last_artifacts': previous.get('last_artifacts', {}),
            'conversation_history': previous.get('conversation_history', []),
            'action_summaries': previous.get('action_summaries', []),
        })

        scan_summary = formatters.format_destination_scan_summary(scan)
        return (
            f'Using managed project **{display}** — data already available, no file upload needed.\n'
            f'Report name: **{auto_name}**\n\n'
            f'{scan_summary}\n\n'
            'Where should I publish the result?\n'
            '1) SharePoint document library — I\'ll send you a download link\n'
            '2) Fabric workspace\n'
            '3) Both SharePoint and Fabric\n\n'
            'Reply with 1–3.'
        )

    # -- internal helpers ----------------------------------------------------

    @staticmethod
    def _load_managed_projects() -> List[Dict[str, Any]]:
        """Load managed PBIP projects from the project registry.

        Returns an empty list if the project store is not available.
        """
        try:
            from src.project_store import get_managed_project_service
            store = get_managed_project_service()
            return store.list_projects()
        except Exception:
            return []

    @staticmethod
    def _fuzzy_match_project(
        name: str, projects: List[Dict[str, Any]],
    ) -> Dict[str, Any] | None:
        """Find a project by fuzzy-matching the display name or ID.

        Matches if the search term is a substring of the display name
        or project ID (case-insensitive), or vice versa.
        """
        name_lower = name.lower().strip()
        for p in projects:
            dn = (p.get('display_name') or '').lower()
            pid = (p.get('project_id') or '').lower()
            if name_lower in dn or name_lower in pid or dn in name_lower:
                return p
        return None
