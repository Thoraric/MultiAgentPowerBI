$tenantId = "4b7100b5-408e-4548-b85c-260369bc2e16"
$clientId = "acfd5e05-2524-47ed-b115-dd2666118c2f"
$clientSecret = "OOJ8Q~5DyBas4CBd1dQm5af3dtj-gsEEdmchbaK4"

$body = @{
    grant_type    = "client_credentials"
    client_id     = $clientId
    client_secret = $clientSecret
    scope         = "https://graph.microsoft.com/.default"
}

$tokenResponse = Invoke-RestMethod -Uri "https://login.microsoftonline.com/$tenantId/oauth2/v2.0/token" -Method Post -Body $body
$token = $tokenResponse.access_token

$zipPath = "E:\projects\automatedagent\tools\teams-app\coassist-work-bot.zip"
$zipBytes = [System.IO.File]::ReadAllBytes($zipPath)

$headers = @{
    Authorization  = "Bearer $token"
    "Content-Type" = "application/zip"
}
$listHeaders = @{ Authorization = "Bearer $token" }

# Find the exact app with externalId 67bd138e-c459-4b93-a120-9ae14838e1cc
Write-Host "Searching for CoAssist Work Bot..."
$filter = "externalId eq '67bd138e-c459-4b93-a120-9ae14838e1cc'"
$url = "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps?`$filter=$filter"
try {
    $result = Invoke-RestMethod -Uri $url -Method Get -Headers $listHeaders
    Write-Host "Filtered results: $($result.value.Count)"
    foreach ($app in $result.value) {
        Write-Host "  App: id=$($app.id), externalId=$($app.externalId), displayName=$($app.displayName)"
    }
    if ($result.value.Count -eq 1) {
        $teamsAppId = $result.value[0].id
        Write-Host "Updating app $teamsAppId ..."
        Invoke-RestMethod -Uri "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps/$teamsAppId/appDefinitions" -Method Post -Headers $headers -Body $zipBytes -ErrorAction Stop
        Write-Host "SUCCESS: App updated!"
        exit 0
    }
} catch {
    Write-Host "Filter search error: $($_.Exception.Message)"
    if ($_.Exception.Response) {
        $reader = [System.IO.StreamReader]::new($_.Exception.Response.GetResponseStream())
        Write-Host "Response: $($reader.ReadToEnd())"
    }
}

# Fallback: search by display name
Write-Host ""
Write-Host "Trying display name filter..."
$filter2 = "displayName eq 'CoAssist Work Bot'"
$url2 = "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps?`$filter=$filter2"
try {
    $result2 = Invoke-RestMethod -Uri $url2 -Method Get -Headers $listHeaders
    Write-Host "Name filter results: $($result2.value.Count)"
    foreach ($app in $result2.value) {
        Write-Host "  App: id=$($app.id), externalId=$($app.externalId), displayName=$($app.displayName), distributionMethod=$($app.distributionMethod)"
    }
    if ($result2.value.Count -ge 1) {
        # Pick the sideLoaded one if available
        $target = $result2.value | Where-Object { $_.distributionMethod -eq "sideloaded" } | Select-Object -First 1
        if (-not $target) { $target = $result2.value[0] }
        $teamsAppId = $target.id
        Write-Host "Updating app $teamsAppId..."
        Invoke-RestMethod -Uri "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps/$teamsAppId/appDefinitions" -Method Post -Headers $headers -Body $zipBytes -ErrorAction Stop
        Write-Host "SUCCESS: App updated!"
        exit 0
    }
} catch {
    Write-Host "Name search error: $($_.Exception.Message)"
    if ($_.Exception.Response) {
        $reader = [System.IO.StreamReader]::new($_.Exception.Response.GetResponseStream())
        Write-Host "Response: $($reader.ReadToEnd())"
    }
}
