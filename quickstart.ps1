# Quick Deploy Script - Simplified deployment for first-time users
# This script guides you through the deployment process step by step

param(
    [Parameter(Mandatory=$false)]
    [string]$AiProjectName
)

Write-Host @"
╔════════════════════════════════════════════════════════════╗
║     PBIP Editor - Azure Deployment Quick Start            ║
╚════════════════════════════════════════════════════════════╝
"@ -ForegroundColor Cyan

Write-Host "`nThis script will help you deploy your PBIP Editor to Azure.`n" -ForegroundColor White

# Step 1: Check Azure CLI
Write-Host "[1/6] Checking Azure CLI..." -ForegroundColor Yellow
try {
    $null = az version 2>$null
    Write-Host "  ✓ Azure CLI is installed" -ForegroundColor Green
} catch {
    Write-Host "  ✗ Azure CLI not found!" -ForegroundColor Red
    Write-Host "`n  Please install Azure CLI from: https://aka.ms/InstallAzureCli" -ForegroundColor Red
    Write-Host "  After installation, restart PowerShell and run this script again." -ForegroundColor Red
    exit 1
}

# Step 2: Login to Azure
Write-Host "`n[2/6] Azure Login..." -ForegroundColor Yellow
$account = $null
try {
    $account = az account show 2>$null | ConvertFrom-Json
    Write-Host "  ✓ Already logged in as: $($account.user.name)" -ForegroundColor Green
    Write-Host "    Subscription: $($account.name)" -ForegroundColor Gray
    
    $changeAccount = Read-Host "`n  Use this account? (Y/n)"
    if ($changeAccount -eq 'n' -or $changeAccount -eq 'N') {
        Write-Host "  Opening login page..." -ForegroundColor Gray
        az login
        $account = az account show | ConvertFrom-Json
    }
} catch {
    Write-Host "  Not logged in. Opening login page..." -ForegroundColor Gray
    az login
    $account = az account show | ConvertFrom-Json
}

# Step 3: Get AI Project Name
Write-Host "`n[3/6] Azure AI Foundry Project..." -ForegroundColor Yellow
if (-not $AiProjectName) {
    Write-Host @"
  You need an Azure AI Foundry project name.
  
  If you don't have one yet:
  1. Go to: https://portal.azure.com
  2. Search for "Azure AI Foundry" or "AI Studio"
  3. Create a new project
  4. Copy the project name
  
"@ -ForegroundColor Gray
    
    $AiProjectName = Read-Host "  Enter your AI Foundry Project Name"
    
    if ([string]::IsNullOrWhiteSpace($AiProjectName)) {
        Write-Host "  ✗ Project name is required!" -ForegroundColor Red
        exit 1
    }
}
Write-Host "  ✓ Using AI Project: $AiProjectName" -ForegroundColor Green

# Step 4: Choose deployment settings
Write-Host "`n[4/6] Deployment Configuration..." -ForegroundColor Yellow

$appName = Read-Host "  App name (press Enter for 'pbipeditor')"
if ([string]::IsNullOrWhiteSpace($appName)) { $appName = "pbipeditor" }

$location = Read-Host "  Azure region (press Enter for 'eastus')"
if ([string]::IsNullOrWhiteSpace($location)) { $location = "eastus" }

Write-Host "`n  Deployment summary:" -ForegroundColor Cyan
Write-Host "    App Name: $appName" -ForegroundColor Gray
Write-Host "    Location: $location" -ForegroundColor Gray
Write-Host "    Resource Group: $appName-rg" -ForegroundColor Gray
Write-Host "    AI Project: $AiProjectName" -ForegroundColor Gray

$confirm = Read-Host "`n  Deploy with these settings? (Y/n)"
if ($confirm -eq 'n' -or $confirm -eq 'N') {
    Write-Host "  Deployment cancelled." -ForegroundColor Yellow
    exit 0
}

# Step 5: Deploy
Write-Host "`n[5/6] Deploying to Azure..." -ForegroundColor Yellow
Write-Host "  This will take 3-5 minutes. Please wait..." -ForegroundColor Gray

try {
    # Run the main deployment script
    $result = & "$PSScriptRoot\deploy.ps1" `
        -ResourceGroupName "$appName-rg" `
        -Location $location `
        -AppName $appName `
        -Environment "dev" `
        -AppServicePlanSku "B1" `
        -AiProjectName $AiProjectName
    
    if ($LASTEXITCODE -eq 0) {
        Write-Host "  ✓ Deployment completed!" -ForegroundColor Green
    }
} catch {
    Write-Host "  ✗ Deployment failed: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}

# Step 6: Final instructions
Write-Host "`n[6/6] Next Steps..." -ForegroundColor Yellow

$webAppName = "$appName-api-dev"
$webAppUrl = "https://$webAppName.azurewebsites.net"

Write-Host @"

╔════════════════════════════════════════════════════════════╗
║                 DEPLOYMENT SUCCESSFUL! 🎉                  ║
╚════════════════════════════════════════════════════════════╝

Your PBIP Editor API is now running at:
  $webAppUrl

What you can do now:

  1. Test the API:
     curl $webAppUrl/health

  2. View API documentation:
     Start-Process "$webAppUrl/docs"

  3. View logs:
     az webapp log tail --name $webAppName --resource-group $appName-rg

  4. Open in Azure Portal:
     Start-Process "https://portal.azure.com/#resource/subscriptions/$($account.id)/resourceGroups/$appName-rg/providers/Microsoft.Web/sites/$webAppName"

Need help? Check the deployment guide:
  d:\projects\automatedagent\docs\DEPLOYMENT.md

"@ -ForegroundColor White

# Offer to open browser
$openBrowser = Read-Host "Open API documentation in browser? (Y/n)"
if ($openBrowser -ne 'n' -and $openBrowser -ne 'N') {
    Start-Process "$webAppUrl/docs"
}

Write-Host "`nDeployment complete! 🚀`n" -ForegroundColor Green
