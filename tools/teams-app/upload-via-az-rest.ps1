# Use az rest which uses the user's own delegated token
# First, add AppCatalog.ReadWrite.All delegated permission to the Azure CLI app

$zipPath = "E:\projects\automatedagent\tools\teams-app\coassist-work-bot.zip"
$zipBase64 = [System.Convert]::ToBase64String([System.IO.File]::ReadAllBytes($zipPath))
$teamsAppId = "43d24de7-4fd3-45c9-9c84-ab41fe270295"

# Get user's token with correct scope - try via MSAL device code
Write-Host "Attempting device code auth with AppCatalog scope..."

# Use Python + MSAL for device code flow
$pythonScript = @"
import sys
try:
    import msal
except ImportError:
    import subprocess
    subprocess.check_call([sys.executable, '-m', 'pip', 'install', 'msal', '-q'])
    import msal
import requests, json

# Use the well-known Azure CLI client ID for delegated auth
app = msal.PublicClientApplication(
    '04b07795-a71b-4346-935f-02f9a1efa4ce',
    authority='https://login.microsoftonline.com/4b7100b5-408e-4548-b85c-260369bc2e16'
)

# Try silent auth first (cached tokens)
accounts = app.get_accounts()
result = None
if accounts:
    result = app.acquire_token_silent(
        ['AppCatalog.ReadWrite.All'],
        account=accounts[0]
    )

if not result:
    # Device code flow
    flow = app.initiate_device_flow(scopes=['AppCatalog.ReadWrite.All'])
    if 'user_code' not in flow:
        print(f'FLOW_ERROR: {json.dumps(flow)}')
        sys.exit(1)
    print(f'DEVICE_CODE: {flow["user_code"]}')
    print(f'URL: {flow["verification_uri"]}')
    result = app.acquire_token_by_device_flow(flow)

if 'access_token' in result:
    print(f'TOKEN: {result["access_token"][:50]}...')

    token = result['access_token']

    # Upload the zip
    with open(r'E:\projects\automatedagent\tools\teams-app\coassist-work-bot.zip', 'rb') as f:
        zip_data = f.read()

    headers = {
        'Authorization': f'Bearer {token}',
        'Content-Type': 'application/zip'
    }

    app_id = '43d24de7-4fd3-45c9-9c84-ab41fe270295'
    url = f'https://graph.microsoft.com/v1.0/appCatalogs/teamsApps/{app_id}/appDefinitions'

    resp = requests.post(url, headers=headers, data=zip_data)
    print(f'STATUS: {resp.status_code}')
    print(f'RESPONSE: {resp.text[:500]}')

    if resp.status_code >= 400:
        # Try publish new
        url2 = 'https://graph.microsoft.com/v1.0/appCatalogs/teamsApps'
        resp2 = requests.post(url2, headers=headers, data=zip_data)
        print(f'PUBLISH STATUS: {resp2.status_code}')
        print(f'PUBLISH RESPONSE: {resp2.text[:500]}')
else:
    print(f'AUTH_ERROR: {json.dumps(result)}')
"@

$pythonScript | python 2>&1
