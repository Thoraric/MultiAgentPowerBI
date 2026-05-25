"""Verify the current state of the xzy report."""
import base64
import json
import subprocess
import time
import requests

WORKSPACE = "8c594253-020c-423a-b4b4-d57c9c2906d5"
REPORT_ID = "42e95ec3-3d10-414a-aa86-26fd760b9213"


def get_az_token(resource):
    out = subprocess.check_output(
        ["az", "account", "get-access-token", "--resource", resource,
         "--query", "accessToken", "-o", "tsv"],
        shell=True,
    )
    return out.decode().strip()


def main():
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
    parts = resp.json()["definition"]["parts"]

    print(f"Total parts: {len(parts)}")
    visuals = []
    for p in parts:
        if p["path"].endswith("/visual.json") and "/visuals/" in p["path"]:
            content = base64.b64decode(p["payload"]).decode("utf-8")
            vj = json.loads(content)
            vt = vj.get("visual", {}).get("visualType", "?")
            qstate = (vj.get("visual", {}).get("query") or {}).get("queryState") or {}
            roles = []
            for role, rd in qstate.items():
                for proj in rd.get("projections", []):
                    roles.append(f"{role}={proj.get('queryRef', '?')}")
            visuals.append((vt, roles, p["path"]))
    print(f"Found {len(visuals)} visuals:")
    for vt, roles, path in visuals:
        print(f"  - {vt}: {roles}")
        print(f"    @ {path}")


if __name__ == "__main__":
    main()
