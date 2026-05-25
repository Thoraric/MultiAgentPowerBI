# Get Graph API token
$token = az account get-access-token --resource "https://graph.microsoft.com" --query accessToken -o tsv
$zipPath = "E:\projects\automatedagent\tools\teams-app\coassist-work-bot.zip"

# Try sideloading via beta API (me/teamwork/installedApps)
$headers = @{
    Authorization = "Bearer $token"
    "Content-Type" = "application/zip"
}

# Method 1: Try to list my installed apps first
Write-Host "Listing installed apps..."
try {
    $listHeaders = @{ Authorization = "Bearer $token" }
    $installed = Invoke-RestMethod -Uri "https://graph.microsoft.com/v1.0/me/teamwork/installedApps?`$expand=teamsAppDefinition" -Method Get -Headers $listHeaders
    $myApp = $installed.value | Where-Object { $_.teamsAppDefinition.teamsAppId -eq "67bd138e-c459-4b93-a120-9ae14838e1cc" }
    if ($myApp) {
        Write-Host "Found installed app: $($myApp.id)"
        Write-Host "Current version: $($myApp.teamsAppDefinition.version)"
        Write-Host "Bot ID: $($myApp.teamsAppDefinition.bot.id)"
    } else {
        Write-Host "App not found in installed apps. Listing all:"
        foreach ($app in $installed.value) {
            Write-Host "  - $($app.teamsAppDefinition.displayName) ($($app.teamsAppDefinition.teamsAppId))"
        }
    }
} catch {
    Write-Host "List error: $($_.Exception.Message)"
}

# Method 2: Try to upload to user scope
Write-Host ""
Write-Host "Attempting user-scope sideload..."
try {
    $zipBytes = [System.IO.File]::ReadAllBytes($zipPath)
    $boundary = [System.Guid]::NewGuid().ToString()

    $bodyLines = @(
        "--$boundary",
        "Content-Disposition: form-data; name=`"file`"; filename=`"coassist-work-bot.zip`"",
        "Content-Type: application/zip",
        "",
        [System.Text.Encoding]::GetEncoding("iso-8859-1").GetString($zipBytes),
        "--$boundary--"
    )

    $multipartHeaders = @{
        Authorization = "Bearer $token"
        "Content-Type" = "multipart/form-data; boundary=$boundary"
    }

    $result = Invoke-RestMethod -Uri "https://graph.microsoft.com/v1.0/me/teamwork/installedApps" -Method Post -Headers $multipartHeaders -Body ($bodyLines -join "`r`n")
    Write-Host "Sideload result: $($result | ConvertTo-Json -Depth 3)"
} catch {
    Write-Host "Sideload error: $($_.Exception.Message)"
    if ($_.Exception.Response) {
        $reader = [System.IO.StreamReader]::new($_.Exception.Response.GetResponseStream())
        $body = $reader.ReadToEnd()
        Write-Host "Response: $body"
    }
}
