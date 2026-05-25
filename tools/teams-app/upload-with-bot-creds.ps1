# Get a token using the bot app's own credentials (which now have AppCatalog.ReadWrite.All)
$tenantId = "4b7100b5-408e-4548-b85c-260369bc2e16"
$clientId = "acfd5e05-2524-47ed-b115-dd2666118c2f"
$clientSecret = "OOJ8Q~5DyBas4CBd1dQm5af3dtj-gsEEdmchbaK4"

$body = @{
    grant_type    = "client_credentials"
    client_id     = $clientId
    client_secret = $clientSecret
    scope         = "https://graph.microsoft.com/.default"
}

Write-Host "Getting token for bot app..."
$tokenResponse = Invoke-RestMethod -Uri "https://login.microsoftonline.com/$tenantId/oauth2/v2.0/token" -Method Post -Body $body
$token = $tokenResponse.access_token
Write-Host "Token obtained (expires in $($tokenResponse.expires_in)s)"

$zipPath = "E:\projects\automatedagent\tools\teams-app\coassist-work-bot.zip"
$zipBytes = [System.IO.File]::ReadAllBytes($zipPath)
Write-Host "Zip size: $($zipBytes.Length) bytes"

$headers = @{
    Authorization  = "Bearer $token"
    "Content-Type" = "application/zip"
}

# Step 1: Check if the app already exists in the catalog
Write-Host ""
Write-Host "Searching catalog for existing app..."
try {
    $listHeaders = @{ Authorization = "Bearer $token" }
    $apps = Invoke-RestMethod -Uri "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps" -Method Get -Headers $listHeaders
    Write-Host "Found $($apps.value.Count) apps in catalog"

    $myApp = $apps.value | Where-Object { $_.externalId -eq "67bd138e-c459-4b93-a120-9ae14838e1cc" -or $_.displayName -like "*CoAssist*" }

    if ($myApp) {
        $teamsAppId = $myApp.id
        Write-Host "Found existing app: $($myApp.displayName) (id=$teamsAppId, externalId=$($myApp.externalId))"

        # Update existing app
        Write-Host "Updating existing app..."
        try {
            Invoke-RestMethod -Uri "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps/$teamsAppId/appDefinitions" -Method Post -Headers $headers -Body $zipBytes -ErrorAction Stop
            Write-Host "SUCCESS: App updated!"
            exit 0
        } catch {
            Write-Host "Update failed: $($_.Exception.Message)"
            if ($_.Exception.Response) {
                $reader = [System.IO.StreamReader]::new($_.Exception.Response.GetResponseStream())
                Write-Host "Response: $($reader.ReadToEnd())"
            }
        }
    } else {
        Write-Host "App not found in catalog"
        foreach ($app in $apps.value) {
            Write-Host "  - $($app.displayName) ($($app.externalId))"
        }
    }
} catch {
    Write-Host "Catalog search error: $($_.Exception.Message)"
    if ($_.Exception.Response) {
        $reader = [System.IO.StreamReader]::new($_.Exception.Response.GetResponseStream())
        Write-Host "Response: $($reader.ReadToEnd())"
    }
}

# Step 2: Publish new app
Write-Host ""
Write-Host "Publishing new app to catalog..."
try {
    $result = Invoke-RestMethod -Uri "https://graph.microsoft.com/v1.0/appCatalogs/teamsApps" -Method Post -Headers $headers -Body $zipBytes -ErrorAction Stop
    Write-Host "SUCCESS: App published!"
    Write-Host ($result | ConvertTo-Json -Depth 5)
} catch {
    Write-Host "Publish error: $($_.Exception.Message)"
    if ($_.Exception.Response) {
        $reader = [System.IO.StreamReader]::new($_.Exception.Response.GetResponseStream())
        Write-Host "Response: $($reader.ReadToEnd())"
    }
}
