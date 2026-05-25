"""Microsoft Graph and Power BI REST API client.

Unified client for discovering Fabric workspaces, SharePoint sites/libraries,
and reading/writing SharePoint files via Microsoft Graph.  All token management
is handled internally with scope-based caching.
"""

import logging
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import requests

logger = logging.getLogger(__name__)


class MicrosoftGraphClient:
    """Client for Microsoft Graph and Power BI REST APIs.

    Uses configured Teams/Entra app client-credentials to obtain tokens.
    Token caching is thread-safe and scope-keyed.
    """

    def __init__(self, client_id: str, client_secret: str, tenant_id: str):
        self._client_id = client_id
        self._client_secret = client_secret
        self._tenant_id = tenant_id
        self._token_cache: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()

    # -- Fabric workspaces ---------------------------------------------------

    def list_fabric_workspaces(self, limit: int = 25) -> Tuple[List[Dict[str, str]], Optional[str]]:
        """Return accessible Fabric workspaces via the Power BI REST API.
        
        Always includes 'My Workspace' as the first option since it's the
        user's personal workspace that's always available but not returned
        by the /groups endpoint.
        """
        token = self._get_token('https://analysis.windows.net/powerbi/api/.default')
        if not token:
            return [], 'Missing credentials or consent for Power BI API (Workspace.Read.All).'

        # Always include "My Workspace" as a fallback - it's the personal workspace
        # that every Power BI user has. The /groups API doesn't return it.
        results = [{'id': '', 'name': 'My Workspace'}]

        try:
            resp = requests.get(
                f'https://api.powerbi.com/v1.0/myorg/groups?$top={limit}',
                headers={'Authorization': f'Bearer {token}'},
                timeout=20,
            )
            if resp.status_code == 200:
                payload = resp.json() if resp.content else {}
                items = payload.get('value') if isinstance(payload, dict) else []
                for item in items or []:
                    if not isinstance(item, dict):
                        continue
                    results.append({
                        'id': str(item.get('id') or ''),
                        'name': str(item.get('name') or 'workspace'),
                    })
            # Even if API returns non-200, we still have My Workspace
            return results, None
        except Exception as exc:
            logger.warning('Fabric workspace discovery failed: %s', exc)
            # Return My Workspace even on error
            return results, None

    # -- SharePoint sites ----------------------------------------------------

    def list_sharepoint_sites(self, limit: int = 15) -> Tuple[List[Dict[str, str]], Optional[str]]:
        """Return accessible SharePoint sites via Microsoft Graph."""
        token = self._get_token('https://graph.microsoft.com/.default')
        if not token:
            return [], 'Missing credentials or consent for Graph API (Sites.Read.All).'

        headers = {'Authorization': f'Bearer {token}'}
        sites: List[Dict[str, str]] = []

        try:
            # Root site
            root_resp = requests.get(
                'https://graph.microsoft.com/v1.0/sites/root?$select=id,displayName,webUrl',
                headers=headers,
                timeout=20,
            )
            if root_resp.status_code == 200:
                root = root_resp.json()
                if isinstance(root, dict):
                    sites.append({
                        'id': str(root.get('id') or ''),
                        'name': str(root.get('displayName') or 'Root Site'),
                        'webUrl': str(root.get('webUrl') or ''),
                    })

            # Search for all sites
            search_resp = requests.get(
                f'https://graph.microsoft.com/v1.0/sites?search=*&$top={limit}&$select=id,displayName,webUrl',
                headers=headers,
                timeout=20,
            )
            if search_resp.status_code == 200:
                payload = search_resp.json() if search_resp.content else {}
                for item in payload.get('value') or []:
                    if not isinstance(item, dict):
                        continue
                    site_id = str(item.get('id') or '')
                    if site_id and any(s.get('id') == site_id for s in sites):
                        continue
                    sites.append({
                        'id': site_id,
                        'name': str(item.get('displayName') or 'Site'),
                        'webUrl': str(item.get('webUrl') or ''),
                    })

            if sites:
                return sites, None
            return [], f'Graph API returned {search_resp.status_code}.'
        except Exception as exc:
            logger.warning('SharePoint site discovery failed: %s', exc)
            return [], str(exc)

    # -- SharePoint document libraries ---------------------------------------

    def list_sharepoint_libraries(self, site_id: str) -> List[Dict[str, str]]:
        """Return document libraries for a given SharePoint site."""
        if not site_id:
            return []
        token = self._get_token('https://graph.microsoft.com/.default')
        if not token:
            return []
        try:
            resp = requests.get(
                f'https://graph.microsoft.com/v1.0/sites/{site_id}/drives?$top=25',
                headers={'Authorization': f'Bearer {token}'},
                timeout=20,
            )
            if resp.status_code != 200:
                return []
            payload = resp.json() if resp.content else {}
            libraries = []
            for item in payload.get('value') or []:
                if not isinstance(item, dict):
                    continue
                drive_type = str(item.get('driveType') or '').lower()
                if drive_type and drive_type != 'documentlibrary':
                    continue
                libraries.append({
                    'id': str(item.get('id') or ''),
                    'name': str(item.get('name') or 'Documents'),
                })
            return libraries
        except Exception as exc:
            logger.warning('SharePoint library listing failed for site %s: %s', site_id, exc)
            return []

    def list_site_lists(
        self, site_id: str, limit: int = 25,
    ) -> Tuple[List[Dict[str, str]], Optional[str]]:
        """Return Microsoft Lists available in a SharePoint site."""
        if not site_id:
            return [], 'Missing site_id.'
        token = self._get_token('https://graph.microsoft.com/.default')
        if not token:
            return [], 'Missing credentials or consent for Graph API (Sites.Read.All).'

        try:
            resp = requests.get(
                f'https://graph.microsoft.com/v1.0/sites/{site_id}/lists',
                headers={'Authorization': f'Bearer {token}'},
                params={'$top': str(limit), '$select': 'id,name,webUrl,list'},
                timeout=20,
            )
            if resp.status_code != 200:
                return [], f'Graph API returned {resp.status_code}.'

            payload = resp.json() if resp.content else {}
            rows = payload.get('value') if isinstance(payload, dict) else []
            items: List[Dict[str, str]] = []
            for row in rows or []:
                if not isinstance(row, dict):
                    continue
                metadata = row.get('list') if isinstance(row.get('list'), dict) else {}
                if bool(metadata.get('hidden')):
                    continue
                items.append(
                    {
                        'id': str(row.get('id') or ''),
                        'name': str(row.get('name') or 'List'),
                        'webUrl': str(row.get('webUrl') or ''),
                        'template': str(metadata.get('template') or ''),
                    }
                )
            return items, None
        except Exception as exc:
            logger.warning('Microsoft Lists discovery failed for site %s: %s', site_id, exc)
            return [], str(exc)

    def list_list_items_preview(
        self, site_id: str, list_id: str, limit: int = 5,
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """Return a small preview of list rows for analysis context."""
        if not site_id or not list_id:
            return [], 'Missing site_id or list_id.'
        token = self._get_token('https://graph.microsoft.com/.default')
        if not token:
            return [], 'Missing credentials or consent for Graph API (Sites.Read.All).'

        try:
            resp = requests.get(
                f'https://graph.microsoft.com/v1.0/sites/{site_id}/lists/{list_id}/items',
                headers={'Authorization': f'Bearer {token}'},
                params={'$top': str(limit), '$expand': 'fields'},
                timeout=20,
            )
            if resp.status_code != 200:
                return [], f'Graph API returned {resp.status_code}.'

            payload = resp.json() if resp.content else {}
            rows = payload.get('value') if isinstance(payload, dict) else []
            preview: List[Dict[str, Any]] = []
            for row in rows or []:
                if not isinstance(row, dict):
                    continue
                fields = row.get('fields') if isinstance(row.get('fields'), dict) else {}
                clean_fields: Dict[str, Any] = {}
                for key, value in fields.items():
                    if key.startswith('@'):
                        continue
                    clean_fields[str(key)] = value
                if clean_fields:
                    preview.append(clean_fields)
            return preview, None
        except Exception as exc:
            logger.warning('Microsoft Lists preview failed for %s/%s: %s', site_id, list_id, exc)
            return [], str(exc)

    def list_drive_children(
        self,
        site_id: str,
        drive_id: str,
        *,
        folder_path: str = '',
        limit: int = 25,
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """List immediate files/folders from a SharePoint document library path."""
        if not site_id or not drive_id:
            return [], 'Missing site_id or drive_id.'
        token = self._get_token('https://graph.microsoft.com/.default')
        if not token:
            return [], 'Missing credentials or consent for Graph API (Files.Read.All).'

        endpoint = (
            f'https://graph.microsoft.com/v1.0/sites/{site_id}/drives/{drive_id}/root/children'
            if not folder_path
            else f'https://graph.microsoft.com/v1.0/sites/{site_id}/drives/{drive_id}/root:/{folder_path}:/children'
        )

        try:
            resp = requests.get(
                endpoint,
                headers={'Authorization': f'Bearer {token}'},
                params={'$top': str(limit), '$select': 'id,name,webUrl,size,lastModifiedDateTime,file,folder'},
                timeout=20,
            )
            if resp.status_code != 200:
                return [], f'Graph API returned {resp.status_code}.'

            payload = resp.json() if resp.content else {}
            rows = payload.get('value') if isinstance(payload, dict) else []
            items: List[Dict[str, Any]] = []
            for row in rows or []:
                if not isinstance(row, dict):
                    continue
                kind = 'folder' if isinstance(row.get('folder'), dict) else 'file'
                items.append(
                    {
                        'id': str(row.get('id') or ''),
                        'name': str(row.get('name') or ''),
                        'webUrl': str(row.get('webUrl') or ''),
                        'size': int(row.get('size') or 0),
                        'lastModifiedDateTime': str(row.get('lastModifiedDateTime') or ''),
                        'kind': kind,
                    }
                )
            return items, None
        except Exception as exc:
            logger.warning('SharePoint drive listing failed for site=%s drive=%s: %s', site_id, drive_id, exc)
            return [], str(exc)

    def search_drive_items(
        self, drive_id: str, query: str, *, limit: int = 25,
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """Search files/folders by keyword within a document library."""
        if not drive_id:
            return [], 'Missing drive_id.'
        token = self._get_token('https://graph.microsoft.com/.default')
        if not token:
            return [], 'Missing credentials or consent for Graph API (Files.Read.All).'

        safe_query = (query or '').replace("'", "''").strip()
        if not safe_query:
            return [], 'Missing search query.'

        try:
            resp = requests.get(
                f'https://graph.microsoft.com/v1.0/drives/{drive_id}/root/search(q=\'{safe_query}\')',
                headers={'Authorization': f'Bearer {token}'},
                params={'$top': str(limit), '$select': 'id,name,webUrl,size,lastModifiedDateTime,file,folder'},
                timeout=20,
            )
            if resp.status_code != 200:
                return [], f'Graph API returned {resp.status_code}.'

            payload = resp.json() if resp.content else {}
            rows = payload.get('value') if isinstance(payload, dict) else []
            items: List[Dict[str, Any]] = []
            for row in rows or []:
                if not isinstance(row, dict):
                    continue
                kind = 'folder' if isinstance(row.get('folder'), dict) else 'file'
                items.append(
                    {
                        'id': str(row.get('id') or ''),
                        'name': str(row.get('name') or ''),
                        'webUrl': str(row.get('webUrl') or ''),
                        'size': int(row.get('size') or 0),
                        'lastModifiedDateTime': str(row.get('lastModifiedDateTime') or ''),
                        'kind': kind,
                    }
                )
            return items, None
        except Exception as exc:
            logger.warning('SharePoint drive search failed for drive=%s query=%s: %s', drive_id, query, exc)
            return [], str(exc)

    # -- SharePoint file operations ------------------------------------------

    def upload_file_to_sharepoint(
        self, site_id: str, drive_id: str, folder_path: str, file_name: str, content: bytes,
    ) -> Optional[Dict[str, str]]:
        """Upload a file to a SharePoint document library folder."""
        token = self._get_token('https://graph.microsoft.com/.default')
        if not token:
            return None
        try:
            url = (
                f'https://graph.microsoft.com/v1.0/sites/{site_id}/drives/{drive_id}'
                f'/root:/{folder_path}/{file_name}:/content'
            )
            resp = requests.put(
                url,
                headers={
                    'Authorization': f'Bearer {token}',
                    'Content-Type': 'application/octet-stream',
                },
                data=content,
                timeout=60,
            )
            if resp.status_code in (200, 201):
                data = resp.json()
                return {
                    'id': str(data.get('id') or ''),
                    'name': str(data.get('name') or file_name),
                    'webUrl': str(data.get('webUrl') or ''),
                }
            logger.warning('SharePoint upload returned %d: %s', resp.status_code, resp.text[:200])
            return None
        except Exception as exc:
            logger.warning('SharePoint file upload failed: %s', exc)
            return None

    def download_file_from_sharepoint(
        self, site_id: str, drive_id: str, item_path: str,
    ) -> Optional[bytes]:
        """Download a file from SharePoint by path."""
        token = self._get_token('https://graph.microsoft.com/.default')
        if not token:
            return None
        try:
            url = (
                f'https://graph.microsoft.com/v1.0/sites/{site_id}/drives/{drive_id}'
                f'/root:/{item_path}:/content'
            )
            resp = requests.get(
                url,
                headers={'Authorization': f'Bearer {token}'},
                timeout=60,
            )
            if resp.status_code == 200:
                return resp.content
            return None
        except Exception as exc:
            logger.warning('SharePoint file download failed: %s', exc)
            return None

    # -- Combined scan -------------------------------------------------------

    def scan_publish_destinations(self) -> Dict[str, Any]:
        """Discover available Fabric workspaces and SharePoint sites."""
        scan: Dict[str, Any] = {
            'fabric_workspaces': [],
            'sharepoint_sites': [],
            'errors': [],
        }

        fabric_items, fabric_err = self.list_fabric_workspaces()
        if fabric_items:
            scan['fabric_workspaces'] = fabric_items
        if fabric_err:
            scan['errors'].append(f'Fabric: {fabric_err}')

        site_items, site_err = self.list_sharepoint_sites()
        if site_items:
            scan['sharepoint_sites'] = site_items
        if site_err:
            scan['errors'].append(f'SharePoint: {site_err}')

        return scan

    # -- Power BI report export (screenshots) --------------------------------

    def export_report_page(
        self, workspace_id: str, report_id: str, page_name: str = '',
    ) -> Optional[bytes]:
        """Export a Power BI report page as PNG image.

        Requires the report to be published to a Fabric/Power BI workspace.
        Uses the Power BI REST API ExportToFile capability.
        """
        token = self._get_token('https://analysis.windows.net/powerbi/api/.default')
        if not token:
            return None
        try:
            export_body: Dict[str, Any] = {'format': 'PNG'}
            if page_name:
                export_body['powerBIReportConfiguration'] = {
                    'pages': [{'pageName': page_name}],
                }

            # Start export
            resp = requests.post(
                f'https://api.powerbi.com/v1.0/myorg/groups/{workspace_id}'
                f'/reports/{report_id}/ExportTo',
                headers={
                    'Authorization': f'Bearer {token}',
                    'Content-Type': 'application/json',
                },
                json=export_body,
                timeout=30,
            )
            if resp.status_code not in (200, 202):
                logger.warning('Power BI export initiation failed: %d', resp.status_code)
                return None

            export_data = resp.json()
            export_id = export_data.get('id')
            if not export_id:
                return None

            # Poll for completion (max 60 seconds)
            for _ in range(12):
                time.sleep(5)
                poll_resp = requests.get(
                    f'https://api.powerbi.com/v1.0/myorg/groups/{workspace_id}'
                    f'/reports/{report_id}/exports/{export_id}',
                    headers={'Authorization': f'Bearer {token}'},
                    timeout=20,
                )
                if poll_resp.status_code != 200:
                    continue
                poll_data = poll_resp.json()
                status = str(poll_data.get('status') or '').lower()
                if status == 'succeeded':
                    file_url = poll_data.get('resourceLocation')
                    if file_url:
                        file_resp = requests.get(
                            file_url,
                            headers={'Authorization': f'Bearer {token}'},
                            timeout=30,
                        )
                        if file_resp.status_code == 200:
                            return file_resp.content
                    return None
                if status == 'failed':
                    return None

            return None
        except Exception as exc:
            logger.warning('Power BI report export failed: %s', exc)
            return None

    # -- Power BI workspace operations --------------------------------------

    def list_powerbi_reports(
        self, workspace_id: str, limit: int = 100,
    ) -> Tuple[List[Dict[str, str]], Optional[str]]:
        """Return reports for a specific Fabric/Power BI workspace."""
        workspace_id = str(workspace_id or '').strip()
        if not workspace_id:
            return [], 'Missing workspace_id.'

        token = self._get_token('https://analysis.windows.net/powerbi/api/.default')
        if not token:
            return [], 'Missing credentials or consent for Power BI API (Report.Read.All).'

        try:
            resp = requests.get(
                f'https://api.powerbi.com/v1.0/myorg/groups/{workspace_id}/reports',
                headers={'Authorization': f'Bearer {token}'},
                params={'$top': str(limit)},
                timeout=20,
            )
            if resp.status_code != 200:
                return [], f'Power BI API returned {resp.status_code}.'

            payload = resp.json() if resp.content else {}
            rows = payload.get('value') if isinstance(payload, dict) else []
            reports: List[Dict[str, str]] = []
            for row in rows or []:
                if not isinstance(row, dict):
                    continue
                reports.append(
                    {
                        'id': str(row.get('id') or ''),
                        'name': str(row.get('name') or 'Report'),
                        'webUrl': str(row.get('webUrl') or ''),
                        'datasetId': str(row.get('datasetId') or ''),
                    }
                )
            return reports, None
        except Exception as exc:
            logger.warning('Power BI report listing failed for workspace=%s: %s', workspace_id, exc)
            return [], str(exc)

    def list_powerbi_datasets(
        self, workspace_id: str, limit: int = 100,
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """Return datasets for a specific Fabric/Power BI workspace."""
        workspace_id = str(workspace_id or '').strip()
        if not workspace_id:
            return [], 'Missing workspace_id.'

        token = self._get_token('https://analysis.windows.net/powerbi/api/.default')
        if not token:
            return [], 'Missing credentials or consent for Power BI API (Dataset.Read.All).'

        try:
            resp = requests.get(
                f'https://api.powerbi.com/v1.0/myorg/groups/{workspace_id}/datasets',
                headers={'Authorization': f'Bearer {token}'},
                params={'$top': str(limit)},
                timeout=20,
            )
            if resp.status_code != 200:
                return [], f'Power BI API returned {resp.status_code}.'

            payload = resp.json() if resp.content else {}
            rows = payload.get('value') if isinstance(payload, dict) else []
            datasets: List[Dict[str, Any]] = []
            for row in rows or []:
                if not isinstance(row, dict):
                    continue
                datasets.append(
                    {
                        'id': str(row.get('id') or ''),
                        'name': str(row.get('name') or 'Dataset'),
                        'configuredBy': str(row.get('configuredBy') or ''),
                        'isRefreshable': bool(row.get('isRefreshable', False)),
                    }
                )
            return datasets, None
        except Exception as exc:
            logger.warning('Power BI dataset listing failed for workspace=%s: %s', workspace_id, exc)
            return [], str(exc)

    def clone_powerbi_report(
        self,
        *,
        workspace_id: str,
        report_id: str,
        target_name: str,
        target_workspace_id: str = '',
        target_model_id: str = '',
    ) -> Tuple[Dict[str, Any], Optional[str]]:
        """Clone a report in place or to another workspace."""
        workspace_id = str(workspace_id or '').strip()
        report_id = str(report_id or '').strip()
        target_name = str(target_name or '').strip()
        target_workspace_id = str(target_workspace_id or '').strip()
        target_model_id = str(target_model_id or '').strip()
        if not workspace_id or not report_id:
            return {}, 'Missing workspace_id or report_id.'
        if not target_name:
            return {}, 'Missing target_name.'

        token = self._get_token('https://analysis.windows.net/powerbi/api/.default')
        if not token:
            return {}, 'Missing credentials or consent for Power BI API (Content.Create).'

        body: Dict[str, Any] = {'name': target_name}
        if target_workspace_id and target_workspace_id != workspace_id:
            body['targetWorkspaceId'] = target_workspace_id
        if target_model_id:
            body['targetModelId'] = target_model_id

        try:
            resp = requests.post(
                f'https://api.powerbi.com/v1.0/myorg/groups/{workspace_id}/reports/{report_id}/Clone',
                headers={
                    'Authorization': f'Bearer {token}',
                    'Content-Type': 'application/json',
                },
                json=body,
                timeout=30,
            )
            if resp.status_code not in (200, 201, 202):
                return {}, f'Power BI API returned {resp.status_code}: {resp.text[:300]}'

            payload = resp.json() if resp.content else {}
            return {
                'id': str(payload.get('id') or ''),
                'name': str(payload.get('name') or target_name),
                'webUrl': str(payload.get('webUrl') or ''),
                'embedUrl': str(payload.get('embedUrl') or ''),
                'datasetId': str(payload.get('datasetId') or ''),
            }, None
        except Exception as exc:
            logger.warning('Power BI report clone failed for workspace=%s report=%s: %s', workspace_id, report_id, exc)
            return {}, str(exc)

    # -- Fabric item definitions (pull/push PBIP) ------------------------------

    def pull_fabric_item_definition(
        self, workspace_id: str, item_id: str, item_type: str = 'reports',
        fmt: str = '',
    ) -> Tuple[List[Dict[str, str]], Optional[str]]:
        """Pull a Fabric item definition (report or semantic model) as PBIP parts.

        Returns a list of dicts: [{"path": "...", "payload": "<base64>", "payloadType": "..."}]

        Uses a fresh requests.Session per call (no cross-call connection reuse)
        and retries transient connection errors (ConnectionResetError, RemoteDisconnected,
        ChunkedEncodingError). Fabric occasionally drops keep-alive sockets after
        long-running operations, which would otherwise surface as a one-shot failure.
        """
        token = self._get_token('https://api.fabric.microsoft.com/.default')
        if not token:
            return [], 'Missing credentials for Fabric API.'

        url = (
            f'https://api.fabric.microsoft.com/v1/workspaces/{workspace_id}'
            f'/{item_type}/{item_id}/getDefinition'
        )
        body: Dict[str, Any] = {}
        if fmt:
            body['format'] = fmt

        headers = {
            'Authorization': f'Bearer {token}',
            'Content-Type': 'application/json',
            # Force a fresh TCP connection — defends against stale keep-alive sockets.
            'Connection': 'close',
        }

        # Retry transient network errors with backoff.
        from requests.exceptions import (
            ConnectionError as _ReqConnectionError,
            ChunkedEncodingError as _ReqChunkedEncodingError,
            Timeout as _ReqTimeout,
        )
        max_attempts = 4
        last_exc: Optional[Exception] = None
        for attempt in range(max_attempts):
            session = requests.Session()
            try:
                resp = session.post(url, headers=headers, json=body, timeout=30)
                # Direct 200 response
                if resp.status_code == 200:
                    data = resp.json()
                    return data.get('definition', {}).get('parts', []), None

                # 202 = async operation
                if resp.status_code == 202:
                    location = resp.headers.get('Location') or resp.headers.get('Operation-Location', '')
                    if not location:
                        return [], 'No polling URL in 202 response.'
                    return self._poll_fabric_operation(token, location)

                # 5xx is also worth a retry; 4xx is permanent.
                if 500 <= resp.status_code < 600 and attempt < max_attempts - 1:
                    logger.info(
                        'Fabric getDefinition returned %s, retrying (attempt %d/%d)',
                        resp.status_code, attempt + 1, max_attempts,
                    )
                    time.sleep(2 ** attempt)
                    continue
                return [], f'Fabric API returned {resp.status_code}.'
            except (_ReqConnectionError, _ReqChunkedEncodingError, _ReqTimeout) as exc:
                last_exc = exc
                if attempt < max_attempts - 1:
                    backoff = 2 ** attempt  # 1s, 2s, 4s
                    logger.info(
                        'Fabric getDefinition connection error (%s), retrying in %ds (attempt %d/%d)',
                        exc, backoff, attempt + 1, max_attempts,
                    )
                    time.sleep(backoff)
                    continue
                logger.warning('Fabric getDefinition failed after %d attempts: %s', max_attempts, exc)
                return [], str(exc)
            except Exception as exc:
                logger.warning('Fabric getDefinition failed: %s', exc)
                return [], str(exc)
            finally:
                try:
                    session.close()
                except Exception:
                    pass
        return [], str(last_exc) if last_exc else 'Fabric getDefinition failed.'

    def push_fabric_item_definition(
        self, workspace_id: str, item_id: str, item_type: str,
        parts: List[Dict[str, str]],
    ) -> Optional[str]:
        """Push an updated item definition back to Fabric.

        Returns None on success or an error string.
        """
        token = self._get_token('https://api.fabric.microsoft.com/.default')
        if not token:
            return 'Missing credentials for Fabric API.'

        url = (
            f'https://api.fabric.microsoft.com/v1/workspaces/{workspace_id}'
            f'/{item_type}/{item_id}/updateDefinition'
        )

        try:
            resp = requests.post(
                url,
                headers={
                    'Authorization': f'Bearer {token}',
                    'Content-Type': 'application/json',
                },
                json={'definition': {'parts': parts}},
                timeout=60,
            )
            if resp.status_code == 200:
                return None
            if resp.status_code == 202:
                location = resp.headers.get('Location', '')
                if not location:
                    return None  # No polling URL; assume queued
                # Wait for completion and propagate the error if it fails
                err = self._poll_fabric_write_operation(token, location)
                if err:
                    return f'Fabric updateDefinition operation failed: {err}'
                return None
            return f'Fabric updateDefinition returned {resp.status_code}: {resp.text[:500]}'
        except Exception as exc:
            logger.warning('Fabric updateDefinition failed: %s', exc)
            return str(exc)

    def _poll_fabric_write_operation(
        self, token: str, location: str, max_polls: int = 24,
    ) -> Optional[str]:
        """Poll a Fabric async write operation (e.g. updateDefinition).

        Unlike ``_poll_fabric_operation`` which fetches a result payload,
        write operations only expose a status. Returns None on success or an
        error description on failure/timeout.
        """
        import time as _time

        for _ in range(max_polls):
            _time.sleep(3)
            try:
                poll_resp = requests.get(
                    location,
                    headers={'Authorization': f'Bearer {token}'},
                    timeout=20,
                )
                if poll_resp.status_code != 200:
                    continue
                poll_data = poll_resp.json()
                status = str(poll_data.get('status') or '').lower()
                if status in {'succeeded', 'completed'}:
                    return None
                if status == 'failed':
                    err_obj = poll_data.get('error') or {}
                    if isinstance(err_obj, dict):
                        msg = err_obj.get('message') or err_obj.get('code') or str(err_obj)
                    else:
                        msg = str(err_obj)
                    return msg or 'Unknown error'
            except Exception as exc:
                logger.debug('Fabric write poll error: %s', exc)
                continue
        return 'Operation timed out after polling.'

    def _poll_fabric_operation(
        self, token: str, location: str, max_polls: int = 12,
    ) -> Tuple[List[Dict[str, str]], Optional[str]]:
        """Poll a Fabric async operation until completion.

        Each poll uses a fresh requests.Session with ``Connection: close`` so
        we never reuse keep-alive sockets that Fabric may have closed
        server-side.
        """
        import time as _time

        poll_headers = {
            'Authorization': f'Bearer {token}',
            'Connection': 'close',
        }

        for _ in range(max_polls):
            _time.sleep(5)
            session = requests.Session()
            try:
                poll_resp = session.get(location, headers=poll_headers, timeout=20)
                if poll_resp.status_code != 200:
                    continue
                poll_data = poll_resp.json()
                status = str(poll_data.get('status') or '').lower()
                if status == 'succeeded':
                    # Fetch the result on a fresh session — defends against the
                    # poll-vs-result race where the result endpoint reuses a
                    # closed socket.
                    with requests.Session() as result_session:
                        result_resp = result_session.get(
                            f'{location}/result',
                            headers=poll_headers,
                            timeout=30,
                        )
                    if result_resp.status_code == 200:
                        result_data = result_resp.json()
                        defn = result_data.get('definition', result_data)
                        return defn.get('parts', []), None
                    return [], f'Failed to fetch operation result: {result_resp.status_code}'
                if status == 'failed':
                    return [], f'Fabric operation failed: {poll_data.get("error", "")}'
            except Exception as exc:
                logger.debug('Fabric poll error: %s', exc)
                continue
            finally:
                try:
                    session.close()
                except Exception:
                    pass
        return [], 'Fabric operation timed out.'

    # -- Power BI dataset schema -----------------------------------------------

    def list_dataset_tables(
        self, workspace_id: str, dataset_id: str,
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """Return tables and columns for a Power BI dataset."""
        if not workspace_id or not dataset_id:
            return [], 'Missing workspace_id or dataset_id.'
        token = self._get_token('https://analysis.windows.net/powerbi/api/.default')
        if not token:
            return [], 'Missing credentials for Power BI API.'

        try:
            resp = requests.get(
                f'https://api.powerbi.com/v1.0/myorg/groups/{workspace_id}'
                f'/datasets/{dataset_id}/tables',
                headers={'Authorization': f'Bearer {token}'},
                timeout=20,
            )
            if resp.status_code != 200:
                return [], f'Power BI API returned {resp.status_code}.'

            payload = resp.json() if resp.content else {}
            tables: List[Dict[str, Any]] = []
            for row in payload.get('value') or []:
                if not isinstance(row, dict):
                    continue
                columns = []
                for col in row.get('columns') or []:
                    if isinstance(col, dict):
                        columns.append({
                            'name': str(col.get('name') or ''),
                            'dataType': str(col.get('dataType') or 'string'),
                            'isHidden': bool(col.get('isHidden', False)),
                        })
                tables.append({
                    'name': str(row.get('name') or ''),
                    'columns': columns,
                })
            return tables, None
        except Exception as exc:
            logger.warning('Dataset tables failed for %s/%s: %s', workspace_id, dataset_id, exc)
            return [], str(exc)

    def execute_dax_query(
        self,
        workspace_id: str,
        dataset_id: str,
        dax: str,
        *,
        timeout: int = 20,
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """Execute a DAX query against a Power BI dataset and return rows.

        Uses the Power BI REST API ``executeQueries`` endpoint.
        Requires the dataset to have the XMLA endpoint enabled
        and the service principal to have at least Build permission.

        Returns (rows, error).  Each row is a dict of column→value.
        """
        if not workspace_id or not dataset_id:
            return [], 'Missing workspace_id or dataset_id.'
        token = self._get_token('https://analysis.windows.net/powerbi/api/.default')
        if not token:
            return [], 'Missing credentials for Power BI API.'

        body = {
            'queries': [{'query': dax}],
            'serializerSettings': {'includeNulls': True},
        }
        try:
            resp = requests.post(
                f'https://api.powerbi.com/v1.0/myorg/groups/{workspace_id}'
                f'/datasets/{dataset_id}/executeQueries',
                headers={
                    'Authorization': f'Bearer {token}',
                    'Content-Type': 'application/json',
                },
                json=body,
                timeout=timeout,
            )
            if resp.status_code != 200:
                return [], f'DAX query returned HTTP {resp.status_code}: {resp.text[:200]}'

            payload = resp.json() if resp.content else {}
            results = (payload.get('results') or [{}])
            tables = (results[0].get('tables') or [{}]) if results else [{}]
            rows_raw = tables[0].get('rows', []) if tables else []

            return rows_raw, None
        except Exception as exc:
            logger.warning('DAX query failed for %s/%s: %s', workspace_id, dataset_id, exc)
            return [], str(exc)

    # -- Token management (internal) -----------------------------------------

    def _get_token(self, scope: str) -> Optional[str]:
        """Acquire an access token for the given scope, with caching."""
        now = time.time()

        with self._lock:
            cached = self._token_cache.get(scope, {})
            token = cached.get('token')
            expires_at = float(cached.get('expires_at', 0))
            if token and expires_at - 60 > now:
                return token

        if not self._client_id or not self._client_secret or not self._tenant_id:
            return None

        try:
            resp = requests.post(
                f'https://login.microsoftonline.com/{self._tenant_id}/oauth2/v2.0/token',
                data={
                    'grant_type': 'client_credentials',
                    'client_id': self._client_id,
                    'client_secret': self._client_secret,
                    'scope': scope,
                },
                timeout=20,
            )
            if resp.status_code != 200:
                logger.warning('Token request for scope %s failed: %d', scope, resp.status_code)
                return None
            payload = resp.json() if resp.content else {}
            access_token = str(payload.get('access_token') or '')
            expires_in = int(payload.get('expires_in') or 3600)
            if not access_token:
                return None

            with self._lock:
                self._token_cache[scope] = {
                    'token': access_token,
                    'expires_at': now + expires_in,
                }
            return access_token
        except Exception as exc:
            logger.warning('Token acquisition failed for scope %s: %s', scope, exc)
            return None
