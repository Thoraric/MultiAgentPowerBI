"""Pull the xzy report from Fabric and inspect its file structure.

This tells us whether Fabric uses the legacy PBIR format (report.json with sections)
or the modern PBIR format (definition/pages/{pageId}/visuals/{visualId}/visual.json).
"""
import base64
import json
import sys
from pathlib import Path

# Load environment
sys.path.insert(0, str(Path(__file__).parent))
from dotenv import load_dotenv
load_dotenv()

from src.teams.graph_client import MicrosoftGraphClient
from config.settings import settings

def main():
    workspace_id = settings.fabric_default_workspace_id or "8c594253-020c-423a-b4b4-d57c9c2906d5"
    print(f"Workspace ID: {workspace_id}")

    import os
    graph = MicrosoftGraphClient(
        client_id=os.environ.get("BOT_APP_ID", "391e27e1-67a0-4576-8fc0-e9a392e05a4e"),
        client_secret=os.environ.get("BOT_APP_SECRET") or os.environ.get("MICROSOFT_APP_PASSWORD", "usM8Q~ht-W4biqFiX_zSQ0t6GapXm8ry6K2K6c_N"),
        tenant_id=os.environ.get("BOT_TENANT_ID", "4b7100b5-408e-4548-b85c-260369bc2e16"),
    )

    # List reports to find xzy
    reports, err = graph.list_powerbi_reports(workspace_id)
    if err:
        print(f"List error: {err}")
        # Try fallback
        items, err2 = graph.list_fabric_items(workspace_id, item_type="Report")
        if err2:
            print(f"Fallback error: {err2}")
            return
        reports = items

    xzy = None
    for r in reports:
        name = (r.get("name") or r.get("displayName") or "").lower()
        if "xzy" in name:
            xzy = r
            break

    if not xzy:
        print(f"xzy report not found. Available reports:")
        for r in reports[:20]:
            print(f"  - {r.get('name') or r.get('displayName')}")
        return

    report_id = xzy.get("id")
    report_name = xzy.get("name") or xzy.get("displayName")
    print(f"Found: {report_name} (id={report_id})")

    # Pull the report definition
    parts, err = graph.pull_fabric_item_definition(
        workspace_id, report_id, item_type="reports"
    )
    if err:
        print(f"Pull error: {err}")
        return

    print(f"\n=== Pulled {len(parts)} parts ===\n")

    # Categorize files
    report_json_parts = []
    definition_pages_parts = []
    visual_json_parts = []
    other_parts = []

    for part in parts:
        path = part.get("path", "")
        if path == "report.json" or path.endswith("/report.json"):
            report_json_parts.append(part)
        elif "definition/pages" in path and path.endswith("visual.json"):
            visual_json_parts.append(part)
        elif "definition/pages" in path:
            definition_pages_parts.append(part)
        else:
            other_parts.append(part)

    print(f"report.json files: {len(report_json_parts)}")
    print(f"visual.json files in definition/pages: {len(visual_json_parts)}")
    print(f"Other definition/pages files: {len(definition_pages_parts)}")
    print(f"Other files: {len(other_parts)}")

    print("\n=== All file paths ===")
    for part in parts:
        print(f"  {part.get('path')}")

    # Examine report.json
    for part in report_json_parts:
        print(f"\n=== {part.get('path')} ===")
        payload = part.get("payload", "")
        if part.get("payloadType") == "InlineBase64":
            content = base64.b64decode(payload).decode("utf-8")
        else:
            content = payload
        try:
            rj = json.loads(content)
            if "sections" in rj:
                sections = rj.get("sections", [])
                print(f"  Legacy PBIR format with {len(sections)} sections")
                for section in sections:
                    vcs = section.get("visualContainers", [])
                    print(f"    Section {section.get('name')}: {len(vcs)} visualContainers")
            else:
                print(f"  Modern PBIR format (no sections key)")
                print(f"  Top-level keys: {list(rj.keys())}")
        except Exception as e:
            print(f"  Parse error: {e}")
            print(f"  First 500 chars: {content[:500]}")

    # Show visual.json files
    if visual_json_parts:
        print(f"\n=== Visual files from definition/pages ===")
        for part in visual_json_parts:
            print(f"  {part.get('path')}")
            payload = part.get("payload", "")
            if part.get("payloadType") == "InlineBase64":
                content = base64.b64decode(payload).decode("utf-8")
            else:
                content = payload
            try:
                vj = json.loads(content)
                vtype = vj.get("visual", {}).get("visualType", "?")
                name = vj.get("name", "?")
                print(f"    visualType={vtype}, name={name}")
            except Exception as e:
                print(f"    Parse error: {e}")

if __name__ == "__main__":
    main()
