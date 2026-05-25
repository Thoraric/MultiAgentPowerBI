# Device code flow to get AppCatalog.ReadWrite.All token and upload manifest
$ErrorActionPreference = "Stop"

# Install MSAL.PS if needed
if (-not (Get-Module -ListAvailable MSAL.PS)) {
    Write-Host "Installing MSAL.PS..."
    Install-Module MSAL.PS -Scope CurrentUser -Force -AllowClobber -SkipPublisherCheck 2>&1 | Out-Null
}
Import-Module MSAL.PS -ErrorAction Stop

$clientId = "acfd5e05-2524-47ed-b115-dd2666118c2f"
$tenantId = "4b7100b5-408e-4548-b85c-260369bc2e16"
$scopes = @("AppCatalog.ReadWrite.All")

Write-Host "Starting device code flow..."
Write-Host "You will need to authenticate in a browser."

try {
    $token = Get-MsalToken -ClientId $clientId -TenantId $tenantId -Scopes $scopes -DeviceCode
    $accessToken = $token.AccessToken
    Write-Host "Token obtained!"
} catch {
    Write-Host "MSAL.PS failed: $($_.Exception.Message)"
    Write-Host ""
    Write-Host "Trying manual device code flow..."

    # Manual device code flow
    $deviceCodeBody = @{
        client_id = $clientId
        scope     = "AppCatalog.ReadWrite.All offline_access"
    }
    $deviceResp = Invoke-RestMethod -Uri "https://login.microsoftonline.com/$tenantId/oauth2/v2.0/devicecode" -Method Post -Body $deviceCodeBody

    Write-Host ""
    Write-Host "========================================================"
    Write-Host "  DEVICE CODE: $($deviceResp.user_code)"
    Write-Host "  Go to: $($deviceResp.verification_uri)"
    Write-Host "========================================================"
    Write-Host ""
    Write-Host "Waiting for authentication (up to 15 minutes)..."

    $pollBody = @{
        grant_type  = "urn:ietf:params:oauth:grant-type:device_code"
        client_id   = $clientId
        device_code = $deviceResp.device_code
    }

    $accessToken = $null
    $maxAttempts = 180  # 15 minutes at 5s intervals
    for ($i = 0; $i -lt $maxAttempts; $i++) {
        Start-Sleep -Seconds 5
        try {
            $tokenResp = Invoke-RestMethod -Uri "https://login.microsoftonline.com/$tenantId/oauth2/v2.0/token" -Method Post -Body $pollBody
            $accessToken = $tokenResp.access_token
            Write-Host "Authenticated!"
            break
        } catch {
            $errBody = $_.ErrorDetails.Message | ConvertFrom-Json -ErrorAction SilentlyContinue
            if ($errBody.error -eq "authorization_pending") {
                if ($i % 12 -eq 0) { Write-Host "  Still waiting..." }
                continue
            } elseif ($errBody.error -eq "expired_token") {
                Write-Host "Device code expired. Please run again."
                exit 1
            } else {
                Write-Host "Poll error: $($errBody.error) - $($errBody.error_description)"
                continue
            }
        }
    }

    if (-not $accessToken) {
        Write-Host "Authentication timed out."
        exit 1
    }
}

# Now upload the Teams app
$zipPath = "E:\projects\automatedagent\tools\teams-app\coassist-work-bot.zip"
$zipBytes = [System.IO.File]::ReadAllBytes($zipPath)
$teamsAppId = "43d24de7-4fd3-45c9-9c84-ab41fe270295"

$headers = @{
    Authorization  = "Bearer $accessToken"
    "Content-Type" = "application/zip"
}

Write-Host "Uploading Teams app update..."
try {
    $result = Invoke-RestMethod -Uri "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps/$teamsAppId/appDefinitions" -Method Post -Headers $headers -Body $zipBytes -ErrorAction Stop
    Write-Host "SUCCESS: App updated!"
    Write-Host ($result | ConvertTo-Json -Depth 3)
} catch {
    Write-Host "Update error: $($_.Exception.Message)"
    if ($_.Exception.Response) {
        $reader = [System.IO.StreamReader]::new($_.Exception.Response.GetResponseStream())
        $body = $reader.ReadToEnd()
        Write-Host "Response: $body"
    }

    # Try publish new
    Write-Host ""
    Write-Host "Trying to publish as new..."
    try {
        $result = Invoke-RestMethod -Uri "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps?requiresReview=false" -Method Post -Headers $headers -Body $zipBytes -ErrorAction Stop
        Write-Host "SUCCESS: App published!"
        Write-Host ($result | ConvertTo-Json -Depth 3)
    } catch {
        Write-Host "Publish error: $($_.Exception.Message)"
        if ($_.Exception.Response) {
            $reader = [System.IO.StreamReader]::new($_.Exception.Response.GetResponseStream())
            Write-Host "Response: $($reader.ReadToEnd())"
        }
    }
}
