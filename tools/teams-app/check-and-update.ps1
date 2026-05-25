$tenantId = "4b7100b5-408e-4548-b85c-260369bc2e16"
$clientId = "acfd5e05-2524-47ed-b115-dd2666118c2f"
$clientSecret = "OOJ8Q~5DyBas4CBd1dQm5af3dtj-gsEEdmchbaK4"

$body = @{
    grant_type    = "client_credentials"
    client_id     = $clientId
    client_secret = $clientSecret
    scope         = "https://graph.microsoft.com/.default"
}

# Get fresh token
$tokenResponse = Invoke-RestMethod -Uri "https://login.microsoftonline.com/$tenantId/oauth2/v2.0/token" -Method Post -Body $body
$token = $tokenResponse.access_token
$listHeaders = @{ Authorization = "Bearer $token" }

# Check current app definition
$teamsAppId = "43d24de7-4fd3-45c9-9c84-ab41fe270295"
Write-Host "=== Current App Definition ==="
try {
    $defs = Invoke-RestMethod -Uri "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps/$teamsAppId/appDefinitions" -Method Get -Headers $listHeaders
    foreach ($def in $defs.value) {
        Write-Host "  Version: $($def.version)"
        Write-Host "  DisplayName: $($def.displayName)"
        Write-Host "  Description: $($def.shortDescription)"
        Write-Host "  PublishingState: $($def.publishingState)"
        Write-Host "  BotId: $($def.bot.id)"
        Write-Host "  ---"
    }
} catch {
    Write-Host "Error: $($_.Exception.Message)"
    if ($_.Exception.Response) {
        $reader = [System.IO.StreamReader]::new($_.Exception.Response.GetResponseStream())
        Write-Host "Response: $($reader.ReadToEnd())"
    }
}

# Try beta endpoint for update
Write-Host ""
Write-Host "=== Trying Beta API ==="
$zipPath = "E:\projects\automatedagent\tools\teams-app\coassist-work-bot.zip"
$zipBytes = [System.IO.File]::ReadAllBytes($zipPath)
$uploadHeaders = @{
    Authorization  = "Bearer $token"
    "Content-Type" = "application/zip"
}

try {
    $result = Invoke-RestMethod -Uri "https://graph.microsoft.com/beta/appCatalogs/teamsApps/$teamsAppId/appDefinitions" -Method Post -Headers $uploadHeaders -Body $zipBytes -ErrorAction Stop
    Write-Host "SUCCESS via beta: $($result | ConvertTo-Json -Depth 3)"
} catch {
    Write-Host "Beta update error: $($_.Exception.Message)"
    if ($_.Exception.Response) {
        $reader = [System.IO.StreamReader]::new($_.Exception.Response.GetResponseStream())
        Write-Host "Response: $($reader.ReadToEnd())"
    }
}

# Try deleting and re-publishing
Write-Host ""
Write-Host "=== Trying Delete + Republish ==="
try {
    Write-Host "Deleting app..."
    Invoke-RestMethod -Uri "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps/$teamsAppId" -Method Delete -Headers $listHeaders -ErrorAction Stop
    Write-Host "Deleted!"

    Start-Sleep -Seconds 2

    Write-Host "Publishing new app..."
    $result = Invoke-RestMethod -Uri "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps" -Method Post -Headers $uploadHeaders -Body $zipBytes -ErrorAction Stop
    Write-Host "SUCCESS: Published! $($result | ConvertTo-Json -Depth 3)"
} catch {
    Write-Host "Delete/Publish error: $($_.Exception.Message)"
    if ($_.Exception.Response) {
        $reader = [System.IO.StreamReader]::new($_.Exception.Response.GetResponseStream())
        Write-Host "Response: $($reader.ReadToEnd())"
    }
}
