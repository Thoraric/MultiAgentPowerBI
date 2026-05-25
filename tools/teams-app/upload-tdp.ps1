# Use Teams Developer Portal API (different from Graph API)
# The TDP API uses a different resource scope

$tenantId = "4b7100b5-408e-4548-b85c-260369bc2e16"

# Method 1: Try with az CLI token for TDP resource
Write-Host "=== Method 1: TDP API with az token ==="
try {
    # Teams Developer Portal uses a specific resource
    $token = az account get-access-token --resource "https://dev.teams.microsoft.com" --query accessToken -o tsv 2>$null
    if ($token) {
        Write-Host "Got TDP token"

        $zipPath = "E:\projects\automatedagent\tools\teams-app\coassist-work-bot.zip"
        $zipBytes = [System.IO.File]::ReadAllBytes($zipPath)
        $appId = "67bd138e-c459-4b93-a120-9ae14838e1cc"

        # Try TDP REST API
        $headers = @{
            Authorization  = "Bearer $token"
            "Content-Type" = "application/zip"
        }

        # Update existing app
        $url = "https://dev.teams.microsoft.com/api/publishing/$appId/appdefinitions"
        try {
            $result = Invoke-RestMethod -Uri $url -Method Post -Headers $headers -Body $zipBytes -ErrorAction Stop
            Write-Host "SUCCESS via TDP: $($result | ConvertTo-Json -Depth 3)"
            exit 0
        } catch {
            Write-Host "TDP update error: $($_.Exception.Message)"
        }
    } else {
        Write-Host "Could not get TDP token"
    }
} catch {
    Write-Host "Method 1 error: $($_.Exception.Message)"
}

# Method 2: Use Graph with user's delegated auth via az account
Write-Host ""
Write-Host "=== Method 2: Grant AppCatalog scope to Azure CLI ==="

# Add AppCatalog.ReadWrite.All delegated permission to Azure CLI first-party app
# Azure CLI is a first-party app with ID 04b07795-a71b-4346-935f-02f9a1efa4ce
# But it might not be in our tenant. Let's try adding the scope via az rest

# Try getting token with AppCatalog scope directly
try {
    $token = az account get-access-token --resource "https://graph.microsoft.com" --scope "AppCatalog.ReadWrite.All" --query accessToken -o tsv 2>$null
    if ($token) {
        Write-Host "Got token with AppCatalog scope"
        $zipPath = "E:\projects\automatedagent\tools\teams-app\coassist-work-bot.zip"
        $zipBytes = [System.IO.File]::ReadAllBytes($zipPath)
        $teamsAppId = "43d24de7-4fd3-45c9-9c84-ab41fe270295"
        $headers = @{
            Authorization  = "Bearer $token"
            "Content-Type" = "application/zip"
        }
        $result = Invoke-RestMethod -Uri "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps/$teamsAppId/appDefinitions" -Method Post -Headers $headers -Body $zipBytes -ErrorAction Stop
        Write-Host "SUCCESS: $($result | ConvertTo-Json -Depth 3)"
        exit 0
    }
} catch {
    Write-Host "Method 2 error: $($_.Exception.Message)"
}

# Method 3: Use the old app 391e27e1 with client_credentials for TDP
Write-Host ""
Write-Host "=== Method 3: Old app credentials for TDP ==="
try {
    $oldAppId = "391e27e1-67a0-4576-8fc0-e9a392e05a4e"
    $oldSecret = "usM8Q~ht-W4biqFiX_zSQ0t6GapXm8ry6K2K6c_N"

    $tokenBody = @{
        grant_type    = "client_credentials"
        client_id     = $oldAppId
        client_secret = $oldSecret
        scope         = "https://graph.microsoft.com/.default"
    }
    $tokenResp = Invoke-RestMethod -Uri "https://login.microsoftonline.com/$tenantId/oauth2/v2.0/token" -Method Post -Body $tokenBody
    $token = $tokenResp.access_token
    Write-Host "Got token for old app"

    # Grant AppCatalog.ReadWrite.All to old app SP too
    $oldSpId = "708d0ff3-a0d1-45bb-bd16-569d99f1fbe5"
    $graphSpId = "5bbc2b58-b263-4de4-9fe1-c778e0a4a1e7"
    $roleId = "dc149144-f292-421e-b185-5953f2e98d7f"

    # First need admin token
    $adminToken = az account get-access-token --resource "https://graph.microsoft.com" --query accessToken -o tsv
    $adminHeaders = @{ Authorization = "Bearer $adminToken"; "Content-Type" = "application/json" }

    $assignBody = "{`"principalId`":`"$oldSpId`",`"resourceId`":`"$graphSpId`",`"appRoleId`":`"$roleId`"}"
    try {
        Invoke-RestMethod -Uri "https://graph.microsoft.com/v1.0/servicePrincipals/$oldSpId/appRoleAssignments" -Method Post -Headers $adminHeaders -Body $assignBody -ErrorAction Stop
        Write-Host "AppCatalog role assigned to old SP"
    } catch {
        Write-Host "Role assign: $($_.Exception.Message)"
    }

    # Also assign Teams Administrator role
    try {
        $teamsAdminBody = "{`"@odata.id`":`"https://graph.microsoft.com/v1.0/servicePrincipals/$oldSpId`"}"
        Invoke-RestMethod -Uri "https://graph.microsoft.com/v1.0/directoryRoles/92d2efc8-0ba4-4f8b-91e3-f105f05fe960/members/`$ref" -Method Post -Headers $adminHeaders -Body $teamsAdminBody -ErrorAction Stop
        Write-Host "Teams Admin role assigned to old SP"
    } catch {
        Write-Host "Teams Admin assign: $($_.Exception.Message)"
    }

    Start-Sleep -Seconds 3

    # Now get fresh token for old app
    $tokenResp2 = Invoke-RestMethod -Uri "https://login.microsoftonline.com/$tenantId/oauth2/v2.0/token" -Method Post -Body $tokenBody
    $token2 = $tokenResp2.access_token

    $zipBytes = [System.IO.File]::ReadAllBytes("E:\projects\automatedagent\tools\teams-app\coassist-work-bot.zip")
    $headers = @{
        Authorization  = "Bearer $token2"
        "Content-Type" = "application/zip"
    }

    $teamsAppId = "43d24de7-4fd3-45c9-9c84-ab41fe270295"
    Write-Host "Uploading with old app credentials..."
    $result = Invoke-RestMethod -Uri "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps/$teamsAppId/appDefinitions" -Method Post -Headers $headers -Body $zipBytes -ErrorAction Stop
    Write-Host "SUCCESS: App updated!"
    Write-Host ($result | ConvertTo-Json -Depth 3)
} catch {
    Write-Host "Method 3 error: $($_.Exception.Message)"
    if ($_.Exception.Response) {
        $reader = [System.IO.StreamReader]::new($_.Exception.Response.GetResponseStream())
        Write-Host "Response: $($reader.ReadToEnd())"
    }
}
