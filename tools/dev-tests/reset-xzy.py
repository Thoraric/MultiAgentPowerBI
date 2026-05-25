"""Remove the bar chart from xzy, leaving only the pie chart."""
import base64
import json
import subprocess
import sys
import time
from pathlib import Path

import requests

WORKSPACE = "8c594253-020c-423a-b4b4-d57c9c2906d5"
REPORT_ID = "42e95ec3-3d10-414a-aa86-26fd760b9213"


def get_az_token(resource: str) -> str:
    out = subprocess.check_output(
        ["az", "account", "get-access-token", "--resource", resource,
         "--query", "accessToken", "-o", "tsv"],
        shell=True,
    )
    return out.decode().strip()


def fabric_pull():
    token = get_az_token("https://api.fabric.microsoft.com")
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    url = f"https://api.fabric.microsoft.com/v1/workspaces/{WORKSPACE}/reports/{REPORT_ID}/getDefinition"
    resp = requests.post(url, headers=headers, json={}, timeout=30)
    if resp.status_code == 202:
        location = resp.headers.get("Location")
        for _ in range(30):
            time.sleep(2)
            poll = requests.get(location, headers=headers, timeout=20).json()
            if poll.get("status") == "Succeeded":
                resp = requests.get(f"{location}/result", headers=headers, timeout=30)
                break
    return resp.json()["definition"]["parts"]


def fabric_push(parts):
    token = get_az_token("https://api.fabric.microsoft.com")
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    url = f"https://api.fabric.microsoft.com/v1/workspaces/{WORKSPACE}/reports/{REPORT_ID}/updateDefinition"
    resp = requests.post(url, headers=headers, json={"definition": {"parts": parts}}, timeout=60)
    print(f"  push status={resp.status_code}")
    if resp.status_code == 202:
        location = resp.headers.get("Location")
        for i in range(30):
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


def main():
    print("Pulling xzy report...")
    parts = fabric_pull()
    print(f"Got {len(parts)} parts")

    # Find all visual.json files
    pie_chart_paths = []
    bar_chart_paths = []
    for p in parts:
        path = p["path"]
        if path.endswith("/visual.json") and "/visuals/" in path:
            content = base64.b64decode(p["payload"]).decode("utf-8")
            vj = json.loads(content)
            vtype = vj.get("visual", {}).get("visualType", "?")
            print(f"  Found {vtype} at {path}")
            if vtype == "pieChart":
                pie_chart_paths.append(path)
            elif vtype in ("clusteredBarChart", "barChart"):
                bar_chart_paths.append(path)

    if not bar_chart_paths:
        print("No bar chart to remove. Already clean.")
        return

    # Remove bar chart parts
    new_parts = [p for p in parts if p["path"] not in bar_chart_paths]
    print(f"\nRemoving {len(bar_chart_paths)} bar chart(s)")
    print(f"New part count: {len(new_parts)}")

    print("\nPushing reset version...")
    fabric_push(new_parts)
    print("Reset complete.")

    # Verify
    print("\nVerifying...")
    verify = fabric_pull()
    visual_count = 0
    types = []
    for p in verify:
        if p["path"].endswith("/visual.json") and "/visuals/" in p["path"]:
            visual_count += 1
            content = base64.b64decode(p["payload"]).decode("utf-8")
            vj = json.loads(content)
            types.append(vj.get("visual", {}).get("visualType", "?"))
    print(f"Final visual count: {visual_count}, types: {types}")


if __name__ == "__main__":
    main()
