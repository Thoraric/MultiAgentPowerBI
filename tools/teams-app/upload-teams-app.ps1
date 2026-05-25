$token = az account get-access-token --resource "https://graph.microsoft.com" --query accessToken -o tsv
$zipPath = "E:\projects\automatedagent\tools\teams-app\coassist-work-bot.zip"
$appId = "67bd138e-c459-4b93-a120-9ae14838e1cc"

$headers = @{
    Authorization = "Bearer $token"
    "Content-Type" = "application/zip"
}

# First try: update existing app in the org catalog
Write-Host "Attempting to find existing app in catalog..."
try {
    $listHeaders = @{
        Authorization = "Bearer $token"
    }
    $apps = Invoke-RestMethod -Uri "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps?`$filter=externalId eq '$appId'" -Method Get -Headers $listHeaders
    Write-Host "Found apps: $($apps.value.Count)"
    if ($apps.value.Count -gt 0) {
        $teamsAppId = $apps.value[0].id
        Write-Host "Updating existing app: $teamsAppId"
        $zipBytes = [System.IO.File]::ReadAllBytes($zipPath)
        Invoke-RestMethod -Uri "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps/$teamsAppId/appDefinitions" -Method Post -Headers $headers -Body $zipBytes
        Write-Host "App updated successfully!"
        exit 0
    }
} catch {
    Write-Host "Catalog search error: $($_.Exception.Message)"
}

# Second try: publish new app to catalog
Write-Host "Attempting to publish new app to catalog..."
try {
    $zipBytes = [System.IO.File]::ReadAllBytes($zipPath)
    $result = Invoke-RestMethod -Uri "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps" -Method Post -Headers $headers -Body $zipBytes
    Write-Host "App published: $($result | ConvertTo-Json -Depth 3)"
    exit 0
} catch {
    Write-Host "Publish error: $($_.Exception.Message)"
    if ($_.Exception.Response) {
        $reader = [System.IO.StreamReader]::new($_.Exception.Response.GetResponseStream())
        $body = $reader.ReadToEnd()
        Write-Host "Response body: $body"
    }
}

# Third try: upload as personal app
Write-Host "Attempting to upload as personal/sideloaded app..."
try {
    $zipBytes = [System.IO.File]::ReadAllBytes($zipPath)
    $meHeaders = @{
        Authorization = "Bearer $token"
        "Content-Type" = "application/zip"
    }
    $result = Invoke-RestMethod -Uri "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps?requiresReview=false" -Method Post -Headers $meHeaders -Body $zipBytes
    Write-Host "Personal upload: $($result | ConvertTo-Json -Depth 3)"
} catch {
    Write-Host "Personal upload error: $($_.Exception.Message)"
    if ($_.Exception.Response) {
        $reader = [System.IO.StreamReader]::new($_.Exception.Response.GetResponseStream())
        $body = $reader.ReadToEnd()
        Write-Host "Response body: $body"
    }
}
