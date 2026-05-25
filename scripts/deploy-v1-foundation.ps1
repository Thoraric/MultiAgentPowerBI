param(
    [Parameter(Mandatory=$false)]
    [string]$ResourceGroupName = "coassist-v1-rg",

    [Parameter(Mandatory=$false)]
    [string]$Location = "eastus",

    [Parameter(Mandatory=$false)]
    [string]$SqlLocation = "eastus2",

    [Parameter(Mandatory=$false)]
    [string]$TemplateFile = "./infra/v1/main.bicep",

    [Parameter(Mandatory=$false)]
    [string]$ParametersFile = "./infra/v1/main.parameters.json",

    [Parameter(Mandatory=$false)]
    [switch]$Apply
)

$ErrorActionPreference = "Stop"

Write-Host "Checking Azure CLI login context..." -ForegroundColor Cyan
$account = az account show --output json | ConvertFrom-Json
Write-Host "Using subscription: $($account.name) ($($account.id))" -ForegroundColor Green

Write-Host "Ensuring resource group exists: $ResourceGroupName" -ForegroundColor Cyan
$exists = az group exists --name $ResourceGroupName
if ($exists -ne "true") {
    az group create --name $ResourceGroupName --location $Location --output none
    Write-Host "Resource group created" -ForegroundColor Green
} else {
    Write-Host "Resource group already exists" -ForegroundColor Yellow
}

$deploymentName = "coassist-v1-$(Get-Date -Format 'yyyyMMddHHmmss')"

# Generate a strong temporary SQL bootstrap password for provisioning.
# Keep the character set shell-safe to avoid command parsing issues.
$chars = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'
$randomPart = -join (1..28 | ForEach-Object { $chars[(Get-Random -Minimum 0 -Maximum $chars.Length)] })
$sqlBootstrapPassword = "Aa1_$randomPart"

Write-Host "Running WHAT-IF preview..." -ForegroundColor Cyan
az deployment group what-if `
    --name "$deploymentName-preview" `
    --resource-group $ResourceGroupName `
    --template-file $TemplateFile `
    --parameters @$ParametersFile location="$Location" sqlLocation="$SqlLocation" sqlBootstrapPassword="$sqlBootstrapPassword"

if ($LASTEXITCODE -ne 0) {
    throw "WHAT-IF validation failed."
}

if (-not $Apply) {
    Write-Host "Preview complete. Re-run with -Apply to create resources." -ForegroundColor Yellow
    exit 0
}

Write-Host "Applying deployment..." -ForegroundColor Cyan
$result = az deployment group create `
    --name $deploymentName `
    --resource-group $ResourceGroupName `
    --template-file $TemplateFile `
    --parameters @$ParametersFile location="$Location" sqlLocation="$SqlLocation" sqlBootstrapPassword="$sqlBootstrapPassword" `
    --output json | ConvertFrom-Json

if ($LASTEXITCODE -ne 0) {
    throw "Deployment failed."
}

Write-Host "Deployment completed." -ForegroundColor Green

$outputs = $result.properties.outputs
Write-Host "Container App FQDN: $($outputs.containerAppFqdn.value)" -ForegroundColor White
Write-Host "Storage Account:    $($outputs.storageAccountName.value)" -ForegroundColor White
Write-Host "Key Vault:          $($outputs.keyVaultName.value)" -ForegroundColor White
Write-Host "SQL Server:         $($outputs.sqlServerName.value)" -ForegroundColor White
Write-Host "SQL Database:       $($outputs.sqlDatabaseName.value)" -ForegroundColor White
Write-Host "Service Bus:        $($outputs.serviceBusNamespace.value)" -ForegroundColor White
Write-Host "App Insights:       $($outputs.appInsightsName.value)" -ForegroundColor White
