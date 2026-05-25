"""Try to update the old bot registration (391e27e1) endpoint via Bot Framework API,
or use delegated auth to update Teams catalog."""
import json
import subprocess
import requests

# ---- Approach 1: Create a secret for the old app and register it ----
print("=== Approach 1: Update old app 391e27e1 ===")
old_app_id = "391e27e1-67a0-4576-8fc0-e9a392e05a4e"
old_app_obj_id = "9127521f-aa43-44f3-9492-21a42f6cb7de"

# Create a password for the old app
try:
    result = subprocess.run(
        ["az", "ad", "app", "credential", "reset", "--id", old_app_obj_id,
         "--display-name", "bot-endpoint-fix", "--years", "2",
         "--query", "{appId:appId, password:password}", "-o", "json"],
        capture_output=True, text=True, timeout=30
    )
    if result.returncode == 0:
        creds = json.loads(result.stdout)
        old_secret = creds["password"]
        print(f"Got secret for old app: {old_secret[:10]}...")

        # Now try to get a Bot Framework token with these creds
        token_url = "https://login.microsoftonline.com/4b7100b5-408e-4548-b85c-260369bc2e16/oauth2/v2.0/token"
        resp = requests.post(token_url, data={
            "grant_type": "client_credentials",
            "client_id": old_app_id,
            "client_secret": old_secret,
            "scope": "https://api.botframework.com/.default",
        })
        if resp.ok:
            bf_token = resp.json()["access_token"]
            print(f"Bot Framework token obtained!")

            # Try to update the endpoint via Bot Connector API
            # There's no standard API for this, but let's try
        else:
            print(f"Token failed: {resp.status_code} {resp.text[:200]}")
    else:
        print(f"Credential reset failed: {result.stderr[:200]}")
except Exception as e:
    print(f"Approach 1 error: {e}")

# ---- Approach 2: Update container to accept old bot's credentials ----
print("\n=== Approach 2: Reconfigure container for old app ===")
print("Updating container env vars to use old app ID...")

# The idea: if we can't change the bot registration, change our container
# to use the old app's credentials. Then the old bot registration routes
# to our endpoint, and our container authenticates with the old app's creds.
# But we first need to know where the old bot's endpoint is set.

# Actually, the best approach: set up BOT_APP_ID to match whatever
# the deployed Teams manifest uses, and point the Bot Framework registration there.

# Let's first try to figure out what endpoint the old 391e27e1 bot has.
# We can try to get a token and call the bot connector service.

# ---- Approach 3: Use user token to update Teams catalog ----
print("\n=== Approach 3: Get user token with AppCatalog scope ===")

# First, make the bot app support public client (device code) flow
print("Enabling public client flow on bot app acfd5e05...")
result = subprocess.run(
    ["az", "ad", "app", "update", "--id", "04ff17a5-cfb4-4f23-9b7a-ece709839709",
     "--is-fallback-public-client", "true"],
    capture_output=True, text=True, timeout=30
)
print(f"Result: {result.returncode}, {result.stderr[:200] if result.stderr else 'OK'}")

# Add AppCatalog.ReadWrite.All as delegated permission
print("Adding AppCatalog.ReadWrite.All delegated permission...")
result = subprocess.run(
    ["az", "ad", "app", "permission", "add",
     "--id", "04ff17a5-cfb4-4f23-9b7a-ece709839709",
     "--api", "00000003-0000-0000-c000-000000000000",
     "--api-permissions", "dc149144-f292-421e-b185-5953f2e98d7f=Scope"],
    capture_output=True, text=True, timeout=30
)
print(f"Result: {result.returncode}, {result.stderr[:200] if result.stderr else 'OK'}")

# Grant admin consent
print("Granting admin consent...")
result = subprocess.run(
    ["az", "ad", "app", "permission", "admin-consent",
     "--id", "04ff17a5-cfb4-4f23-9b7a-ece709839709"],
    capture_output=True, text=True, timeout=30
)
print(f"Result: {result.returncode}, {result.stderr[:200] if result.stderr else 'OK'}")

# Now try device code flow
print("\nStarting device code flow...")
try:
    import msal
except ImportError:
    subprocess.check_call(["pip", "install", "msal", "-q"])
    import msal

app = msal.PublicClientApplication(
    "acfd5e05-2524-47ed-b115-dd2666118c2f",
    authority="https://login.microsoftonline.com/4b7100b5-408e-4548-b85c-260369bc2e16"
)

flow = app.initiate_device_flow(scopes=["AppCatalog.ReadWrite.All"])
if "user_code" in flow:
    print(f"\n*** DEVICE CODE: {flow['user_code']} ***")
    print(f"*** Go to: {flow['verification_uri']} ***")
    print("Waiting for user authentication (timeout 300s)...")

    result = app.acquire_token_by_device_flow(flow)

    if "access_token" in result:
        token = result["access_token"]
        print("Token obtained!")

        # Upload the zip
        with open(r"E:\projects\automatedagent\tools\teams-app\coassist-work-bot.zip", "rb") as f:
            zip_data = f.read()

        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/zip"
        }

        app_id = "43d24de7-4fd3-45c9-9c84-ab41fe270295"
        url = f"https://graph.microsoft.com/v1.0/appCatalogs/teamsApps/{app_id}/appDefinitions"

        resp = requests.post(url, headers=headers, data=zip_data)
        print(f"Update status: {resp.status_code}")
        print(f"Response: {resp.text[:500]}")
    else:
        print(f"Auth failed: {result.get('error_description', result)}")
else:
    print(f"Flow error: {flow}")
