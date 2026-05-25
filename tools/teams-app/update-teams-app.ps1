Import-Module MicrosoftTeams

# Connect using the current Azure AD session
$token = az account get-access-token --resource "https://api.interfaces.records.teams.microsoft.com" --query accessToken -o tsv 2>$null
if (-not $token) {
    $token = az account get-access-token --resource "48ac35b8-9aa8-4d74-927d-1f4a14a0b239" --query accessToken -o tsv 2>$null
}

# Try connecting with access token
try {
    Write-Host "Connecting to Teams..."
    Connect-MicrosoftTeams -AccessTokens @($token, $token) -ErrorAction Stop
    Write-Host "Connected to Teams!"
} catch {
    Write-Host "Token auth failed: $($_.Exception.Message)"
    Write-Host "Trying interactive login..."
    try {
        Connect-MicrosoftTeams -ErrorAction Stop
        Write-Host "Connected interactively!"
    } catch {
        Write-Host "Interactive login failed: $($_.Exception.Message)"
        exit 1
    }
}

$zipPath = "E:\projects\automatedagent\tools\teams-app\coassist-work-bot.zip"
$appExternalId = "67bd138e-c459-4b93-a120-9ae14838e1cc"

# Find existing app
Write-Host "Looking for existing app..."
try {
    $existingApps = Get-CsTeamsApp -ExternalId $appExternalId -ErrorAction SilentlyContinue
    if (-not $existingApps) {
        $existingApps = Get-CsTeamsApp -ErrorAction SilentlyContinue | Where-Object { $_.ExternalId -eq $appExternalId }
    }
} catch {
    Write-Host "Search error: $($_.Exception.Message)"
    $existingApps = $null
}

if ($existingApps) {
    $appId = if ($existingApps -is [array]) { $existingApps[0].Id } else { $existingApps.Id }
    Write-Host "Found existing app: $appId. Updating..."
    try {
        Update-CsTeamsApp -Id $appId -Path $zipPath -ErrorAction Stop
        Write-Host "App updated successfully!"
    } catch {
        Write-Host "Update error: $($_.Exception.Message)"
    }
} else {
    Write-Host "No existing app found. Publishing new app..."
    try {
        $result = New-CsTeamsApp -Path $zipPath -ErrorAction Stop
        Write-Host "App published: $($result | ConvertTo-Json -Depth 3)"
    } catch {
        Write-Host "Publish error: $($_.Exception.Message)"
    }
}

Disconnect-MicrosoftTeams -ErrorAction SilentlyContinue
