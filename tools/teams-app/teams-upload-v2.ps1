# Try to upload Teams app using device code flow with MSAL
# First, let's try Connect-MicrosoftTeams with explicit credentials

$ErrorActionPreference = "Continue"

# Method 1: Try with account ID (non-interactive)
Write-Host "=== Method 1: Connect-MicrosoftTeams with AccountId ==="
try {
    Import-Module MicrosoftTeams -ErrorAction Stop

    # Get current user context from az CLI
    $accountInfo = az account show --query "{user:user.name, tenantId:tenantId}" -o json | ConvertFrom-Json
    $tenantId = $accountInfo.tenantId
    $userEmail = $accountInfo.user

    Write-Host "Tenant: $tenantId"
    Write-Host "User: $userEmail"

    # Try connecting with tenant ID
    Connect-MicrosoftTeams -TenantId $tenantId -ErrorAction Stop
    Write-Host "Connected!"

    $zipPath = "E:\projects\automatedagent\tools\teams-app\coassist-work-bot.zip"

    # Try to find existing app
    Write-Host "Searching for existing app..."
    $apps = Get-CsTeamsApp -ErrorAction SilentlyContinue
    $myApp = $apps | Where-Object { $_.ExternalId -eq "67bd138e-c459-4b93-a120-9ae14838e1cc" -or $_.DisplayName -like "*CoAssist*" }

    if ($myApp) {
        $appId = $myApp.Id
        Write-Host "Found: $($myApp.DisplayName) ($appId)"
        Write-Host "Updating..."
        Update-CsTeamsApp -Id $appId -Path $zipPath -ErrorAction Stop
        Write-Host "SUCCESS: App updated!"
    } else {
        Write-Host "Not found, publishing new..."
        $result = New-CsTeamsApp -Path $zipPath -DistributionMethod "organization" -ErrorAction Stop
        Write-Host "SUCCESS: App published! $($result | ConvertTo-Json)"
    }

    Disconnect-MicrosoftTeams -ErrorAction SilentlyContinue
    exit 0
} catch {
    Write-Host "Method 1 failed: $($_.Exception.Message)"
}

# Method 2: Use Graph API with consent prompt via MSAL
Write-Host ""
Write-Host "=== Method 2: Direct Graph API with admin consent ==="
try {
    # Grant admin consent for AppCatalog.ReadWrite.All to the Azure CLI app
    # Azure CLI app ID: 04b07795-a71b-4346-935f-02f9a1efa4ce

    # First, let's try to use az rest with custom scope
    $graphToken = az account get-access-token --resource "https://graph.microsoft.com" --query accessToken -o tsv

    # Check current permissions
    Write-Host "Checking available permissions..."
    $headers = @{
        Authorization = "Bearer $graphToken"
    }

    # Try beta API for personal app upload
    $zipBytes = [System.IO.File]::ReadAllBytes("E:\projects\automatedagent\tools\teams-app\coassist-work-bot.zip")

    # Try uploading via beta endpoint
    $uploadHeaders = @{
        Authorization = "Bearer $graphToken"
        "Content-Type" = "application/zip"
    }

    $result = Invoke-RestMethod -Uri "https://graph.microsoft.com/beta/appCatalogs/teamsApps?requiresReview=false" -Method Post -Headers $uploadHeaders -Body $zipBytes -ErrorAction Stop
    Write-Host "SUCCESS via beta: $($result | ConvertTo-Json -Depth 3)"
    exit 0
} catch {
    Write-Host "Method 2 failed: $($_.Exception.Message)"
    if ($_.Exception.Response) {
        $reader = [System.IO.StreamReader]::new($_.Exception.Response.GetResponseStream())
        Write-Host "Response: $($reader.ReadToEnd())"
    }
}

Write-Host ""
Write-Host "=== SUMMARY ==="
Write-Host "All programmatic upload methods failed."
Write-Host "The zip file is ready at: E:\projects\automatedagent\tools\teams-app\coassist-work-bot.zip"
Write-Host "Manual upload needed via Teams > Apps > Manage your apps > Upload a custom app"
