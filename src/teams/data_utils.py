"""Data utilities for Excel/CSV schema inference and SQL staging.

Handles attachment extraction, file download, schema detection from sample
rows, and CREATE TABLE statement generation.
"""

import csv
import logging
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)


def extract_attachments(
    attachments: List[Dict[str, Any]],
    allowed_extensions: Set[str],
) -> List[Dict[str, str]]:
    """Pull matching attachments from a Teams message payload."""
    extracted: List[Dict[str, str]] = []
    for item in attachments:
        name = str(item.get('name') or '').strip()
        content_url = str(item.get('contentUrl') or '').strip()
        content = item.get('content') if isinstance(item.get('content'), dict) else {}
        download_url = str(content.get('downloadUrl') or '').strip()
        content_type = str(item.get('contentType') or '').lower()
        _, ext = os.path.splitext(name.lower())
        url_ext = os.path.splitext(content_url.lower())[1]
        is_match = (
            ext in allowed_extensions
            or url_ext in allowed_extensions
            or any(e in content_type for e in allowed_extensions)
            or 'excel' in content_type
            or 'spreadsheet' in content_type
        )
        if is_match:
            extracted.append({
                'name': name or 'attachment',
                'contentUrl': content_url,
                'downloadUrl': download_url,
            })
    return extracted


def download_excel_to_temp(
    file_url: str, file_name: str, access_token: str = '',
) -> Tuple[Optional[Path], bool, str]:
    """Download a file URL to a temp directory.  Returns (path, needs_cleanup, note)."""
    import requests

    temp_dir = Path(tempfile.mkdtemp(prefix='teams-excel-'))
    safe_name = file_name or 'teams-upload.xlsx'
    destination = temp_dir / safe_name

    try:
        auth_attempts = []
        if access_token:
            auth_attempts.append({'Authorization': f'Bearer {access_token}'})
        auth_attempts.append({})

        resp = None
        for headers in auth_attempts:
            resp = requests.get(file_url, headers=headers, timeout=30)
            if resp.status_code == 200 and resp.content:
                destination.write_bytes(resp.content)
                return destination, True, 'downloaded from Teams attachment URL'

        status = resp.status_code if resp else 'no response'
        return None, False, f'download failed with status {status}'
    except Exception as exc:
        shutil.rmtree(temp_dir, ignore_errors=True)
        return None, False, f'download error: {exc}'


def infer_schema_and_staging_sql(file_path: Path) -> Tuple[str, str]:
    """Detect column schema from an Excel/CSV file and generate CREATE TABLE SQL."""
    ext = file_path.suffix.lower()
    columns: List[str] = []
    sample_rows: List[List[str]] = []

    if ext == '.csv':
        try:
            with file_path.open('r', encoding='utf-8-sig', newline='') as fh:
                reader = csv.reader(fh)
                columns = next(reader, [])
                for _, row in zip(range(20), reader):
                    sample_rows.append([str(cell) for cell in row])
        except Exception as exc:
            logger.warning('CSV schema inference failed for %s: %s', file_path, exc)
            return '', ''
    else:
        try:
            import openpyxl
            wb = openpyxl.load_workbook(filename=file_path, read_only=True, data_only=True)
            sheet = wb.active
            first_row = next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), None)
            if first_row:
                columns = [str(v or '').strip() for v in first_row]
            for row in sheet.iter_rows(min_row=2, max_row=21, values_only=True):
                sample_rows.append([str(v or '') for v in row])
        except Exception as exc:
            logger.warning('Spreadsheet schema inference failed for %s: %s', file_path, exc)
            return '', ''

    normalized = [c for c in columns if str(c).strip()]
    if not normalized:
        return '0 columns detected from header', ''

    table_name = _sanitize_sql_identifier(file_path.stem or 'uploaded_dataset')
    col_defs = []
    schema_parts = []
    for idx, col_name in enumerate(normalized):
        safe_col = _sanitize_sql_identifier(str(col_name) or f'column_{idx + 1}')
        values = [row[idx] for row in sample_rows if idx < len(row)]
        sql_type = _infer_sql_type(values)
        col_defs.append(f'    [{safe_col}] {sql_type} NULL')
        schema_parts.append(f'{safe_col}:{sql_type}')

    create_sql = f'CREATE TABLE [dbo].[stg_{table_name}] (\n' + ',\n'.join(col_defs) + '\n);'
    summary = f'{len(normalized)} columns sampled ({", ".join(schema_parts[:8])})'
    return summary, create_sql


def _sanitize_sql_identifier(raw: str) -> str:
    cleaned = re.sub(r'[^A-Za-z0-9_]+', '_', raw.strip()).strip('_')
    if not cleaned:
        cleaned = 'column'
    if cleaned[0].isdigit():
        cleaned = f'c_{cleaned}'
    return cleaned[:120]


def _infer_sql_type(values: List[str]) -> str:
    filtered = [v.strip() for v in values if str(v).strip()]
    if not filtered:
        return 'NVARCHAR(4000)'
    if all(v.lower() in {'true', 'false', '0', '1'} for v in filtered):
        return 'BIT'
    if all(re.fullmatch(r'-?\d+', v) for v in filtered):
        return 'BIGINT'
    if all(re.fullmatch(r'-?\d+(\.\d+)?', v) for v in filtered):
        return 'FLOAT'
    if all(re.fullmatch(r'\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?', v) for v in filtered):
        return 'DATETIME2'
    max_len = max(len(v) for v in filtered)
    if max_len <= 255:
        return 'NVARCHAR(255)'
    if max_len <= 1000:
        return 'NVARCHAR(1000)'
    return 'NVARCHAR(4000)'


def looks_like_excel_url(text: str) -> bool:
    """Check if text looks like a URL pointing to an Excel/CSV file."""
    low = text.lower()
    return (
        (low.startswith('http://') or low.startswith('https://'))
        and any(low.endswith(ext) for ext in ('.xlsx', '.xls', '.csv'))
    )
