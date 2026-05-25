from dataclasses import dataclass, field
from typing import Any, Dict, Optional


@dataclass
class ContextAssetRecord:
    original_filename: str
    local_cache_path: str
    blob_name: Optional[str] = None
    blob_url: Optional[str] = None
    foundry_file_id: Optional[str] = None
    vector_store_id: Optional[str] = None
    uploaded_at: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ManagedProjectRecord:
    project_id: str
    display_name: str
    source_path: str
    managed_path: str
    pbip_manifest_path: Optional[str]
    latest_commit: Optional[str]
    created_at: str
    updated_at: str
    summary: Dict[str, Any] = field(default_factory=dict)
    context: Optional[ContextAssetRecord] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
