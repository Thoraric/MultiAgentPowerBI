"""End-to-end local test: pull xzy → add bar chart → push back → verify.

This runs the actual fabric sync/collect/push pipeline without going through
Teams, so we can iterate quickly and see any errors directly.
"""
import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import requests

from src.report_editor.service import ReportEditorService
from src.teams.services import ServiceRunner


WORKSPACE = "8c594253-020c-423a-b4b4-d57c9c2906d5"
REPORT_ID = "42e95ec3-3d10-414a-aa86-26fd760b9213"


def get_az_token(resource: str) -> str:
    out = subprocess.check_output(
        ["az", "account", "get-access-token", "--resource", resource,
         "--query", "accessToken", "-o", "tsv"],
        shell=True,
    )
    return out.decode().strip()


def fabric_pull_definition(workspace_id: str, report_id: str) -> list:
    token = get_az_token("https://api.fabric.microsoft.com")
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    url = f"https://api.fabric.microsoft.com/v1/workspaces/{workspace_id}/reports/{report_id}/getDefinition"
    resp = requests.post(url, headers=headers, json={}, timeout=30)
    if resp.status_code == 202:
        # poll
        location = resp.headers.get("Location")
        for _ in range(30):
            import time
            time.sleep(2)
            poll = requests.get(location, headers=headers, timeout=20).json()
            if poll.get("status") == "Succeeded":
                resp = requests.get(f"{location}/result", headers=headers, timeout=30)
                break
            if poll.get("status") == "Failed":
                raise RuntimeError(f"Pull failed: {poll}")
    data = resp.json()
    return data["definition"]["parts"]


def fabric_push_definition(workspace_id: str, report_id: str, parts: list) -> None:
    token = get_az_token("https://api.fabric.microsoft.com")
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    url = f"https://api.fabric.microsoft.com/v1/workspaces/{workspace_id}/reports/{report_id}/updateDefinition"
    resp = requests.post(url, headers=headers, json={"definition": {"parts": parts}}, timeout=60)
    print(f"  push status={resp.status_code}")
    if resp.status_code == 202:
        location = resp.headers.get("Location")
        for i in range(30):
            import time
            time.sleep(3)
            poll_resp = requests.get(location, headers=headers, timeout=20)
            if poll_resp.status_code != 200:
                continue
            poll = poll_resp.json()
            status = str(poll.get("status", "")).lower()
            print(f"    poll {i}: {status}")
            if status in ("succeeded", "completed"):
                return
            if status == "failed":
                raise RuntimeError(f"Push failed: {poll}")
        raise RuntimeError("Push timed out")
    elif resp.status_code in (200,):
        return
    else:
        raise RuntimeError(f"Push returned {resp.status_code}: {resp.text[:500]}")


def sm_pull_definition(workspace_id: str, sm_id: str) -> list:
    token = get_az_token("https://api.fabric.microsoft.com")
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    url = f"https://api.fabric.microsoft.com/v1/workspaces/{workspace_id}/semanticModels/{sm_id}/getDefinition"
    resp = requests.post(url, headers=headers, json={"format": "TMDL"}, timeout=30)
    if resp.status_code == 202:
        location = resp.headers.get("Location")
        for _ in range(30):
            import time
            time.sleep(2)
            poll = requests.get(location, headers=headers, timeout=20).json()
            if poll.get("status") == "Succeeded":
                resp = requests.get(f"{location}/result", headers=headers, timeout=30)
                break
    data = resp.json()
    return data["definition"]["parts"]


def main():
    print("=== Pulling xzy report from Fabric ===")
    report_parts = fabric_pull_definition(WORKSPACE, REPORT_ID)
    print(f"Got {len(report_parts)} report parts")
    for p in report_parts:
        print(f"  - {p['path']}")

    # Get dataset id from definition.pbir
    dataset_id = None
    for p in report_parts:
        if p["path"] == "definition.pbir":
            content = base64.b64decode(p["payload"]).decode("utf-8")
            pbir = json.loads(content)
            conn = pbir.get("datasetReference", {}).get("byConnection", {}).get("connectionString", "")
            import re
            m = re.search(r"semanticmodelid=([a-f0-9-]+)", conn)
            if m:
                dataset_id = m.group(1)
            break
    print(f"Dataset ID: {dataset_id}")

    # Pull semantic model
    if dataset_id:
        print("\n=== Pulling semantic model (TMDL) ===")
        model_parts = sm_pull_definition(WORKSPACE, dataset_id)
        print(f"Got {len(model_parts)} model parts")
    else:
        model_parts = []

    # Write everything to temp dir as PBIP project
    temp = Path(tempfile.mkdtemp(prefix="xzy-test-"))
    project_dir = temp / "xzy"
    project_dir.mkdir()
    report_dir = project_dir / "xzy.Report"
    for p in report_parts:
        path = report_dir / p["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(p["payload"]))
    if model_parts:
        sm_dir = project_dir / "xzy.SemanticModel"
        for p in model_parts:
            path = sm_dir / p["path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(base64.b64decode(p["payload"]))

    print(f"\n=== Wrote project to {project_dir} ===")
    print("Files:")
    for fp in sorted(report_dir.rglob("*")):
        if fp.is_file():
            print(f"  {fp.relative_to(report_dir).as_posix()}")

    # Run _ensure_report_pages (should be no-op for modern PBIR)
    print("\n=== _ensure_report_pages (should no-op) ===")
    # We need a service instance to call it; use a dummy one via the static-ish method
    runner = ServiceRunner.__new__(ServiceRunner)
    runner._ensure_report_pages(report_dir)
    print("Done")

    # Use ReportEditorService to create a bar chart matching the pie chart's data
    print("\n=== Creating bar chart via ReportEditorService ===")
    editor = ReportEditorService()
    result = editor.create_visual(
        project_root=str(project_dir),
        visual_type="clustered bar chart",
        fields={"category": "DoctorName", "y": "ExperienceYears"},
        table_name="DimDoctor",
        title="Doctor Experience Years",
    )
    print(f"create_visual result: {json.dumps(result, indent=2)}")

    # List files after create_visual
    print("\n=== Files after create_visual ===")
    for fp in sorted(report_dir.rglob("*")):
        if fp.is_file():
            rel = fp.relative_to(report_dir).as_posix()
            print(f"  {rel}")

    # Run _sync_pages_to_report_json (should be no-op for modern PBIR now)
    print("\n=== _sync_pages_to_report_json (should no-op for modern PBIR) ===")
    ServiceRunner._sync_pages_to_report_json(report_dir)

    print("\n=== Files after sync ===")
    for fp in sorted(report_dir.rglob("*")):
        if fp.is_file():
            rel = fp.relative_to(report_dir).as_posix()
            print(f"  {rel}")

    # Collect parts
    print("\n=== Collecting parts ===")
    updated_parts = ServiceRunner._collect_fabric_parts(report_dir)
    print(f"Collected {len(updated_parts)} parts")
    for p in updated_parts:
        print(f"  - {p['path']}")

    # Push back to Fabric
    print("\n=== Pushing to Fabric ===")
    try:
        fabric_push_definition(WORKSPACE, REPORT_ID, updated_parts)
        print("Push succeeded!")
    except Exception as e:
        print(f"Push FAILED: {e}")
        return

    # Verify: pull again and count visuals
    print("\n=== Verifying by pulling again ===")
    verify_parts = fabric_pull_definition(WORKSPACE, REPORT_ID)
    visual_count = 0
    types_found = []
    for p in verify_parts:
        if p["path"].endswith("/visual.json") and "/visuals/" in p["path"]:
            visual_count += 1
            content = base64.b64decode(p["payload"]).decode("utf-8")
            vj = json.loads(content)
            vtype = vj.get("visual", {}).get("visualType", "?")
            types_found.append(vtype)
    print(f"Total visuals: {visual_count}, types: {types_found}")
    if "clusteredBarChart" in types_found or "barChart" in types_found:
        print("SUCCESS! Bar chart persisted in Fabric!")
    else:
        print("FAILURE: Bar chart not found in re-pulled report.")


if __name__ == "__main__":
    main()
