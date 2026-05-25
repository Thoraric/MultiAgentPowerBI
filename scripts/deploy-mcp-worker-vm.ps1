param(
    [Parameter(Mandatory = $false)]
    [string]$ResourceGroupName = 'coassist-v1-rg',

    [Parameter(Mandatory = $false)]
    [string]$Location = 'eastus',

    [Parameter(Mandatory = $false)]
    [string]$VmName = 'mcp-worker-vm',

    [Parameter(Mandatory = $false)]
    [string]$AdminUsername = 'azureworker',

    [Parameter(Mandatory = $false)]
    [string]$AdminPassword,

    [Parameter(Mandatory = $false)]
    [string]$StorageAccountName = 'stcoassistkiz7c5weqj',

    [Parameter(Mandatory = $false)]
    [string]$FileShareName = 'pbip-worker',

    [Parameter(Mandatory = $false)]
    [string]$McpVersion = 'latest',

    [Parameter(Mandatory = $false)]
    [string]$McpPlatform = 'win32-x64',

    [Parameter(Mandatory = $false)]
    [string]$VmSize = 'Standard_D4s_v5',

    [Parameter(Mandatory = $false)]
    [switch]$NoPublicIp
)

$ErrorActionPreference = 'Stop'

function Write-Step {
    param([string]$Message)
    Write-Host "`n==> $Message" -ForegroundColor Cyan
}

function New-RandomPassword {
    $chars = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!@#$%^&*()_-+=' 
    $random = -join (1..28 | ForEach-Object { $chars[(Get-Random -Minimum 0 -Maximum $chars.Length)] })
    return "Aa1!$random"
}

Write-Step 'Checking Azure context'
$null = az account show --output none

Write-Step 'Ensuring resource group exists'
$exists = az group exists --name $ResourceGroupName
if ($exists -ne 'true') {
    az group create --name $ResourceGroupName --location $Location --output none
}

if ([string]::IsNullOrWhiteSpace($AdminPassword)) {
    $AdminPassword = New-RandomPassword
    Write-Host 'Generated an admin password for this deployment.' -ForegroundColor Yellow
}

Write-Step 'Ensuring storage account exists'
$storage = az storage account show --name $StorageAccountName --resource-group $ResourceGroupName --output json | ConvertFrom-Json
if (-not $storage) {
    throw "Storage account not found: $StorageAccountName"
}

Write-Step 'Ensuring Azure File share exists'
$storageKey = az storage account keys list --resource-group $ResourceGroupName --account-name $StorageAccountName --query "[0].value" -o tsv
az storage share create --name $FileShareName --account-name $StorageAccountName --account-key $storageKey --output none

$vmExists = az vm show --resource-group $ResourceGroupName --name $VmName --output none 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Step 'Creating Windows VM worker'

    $vmArgs = @(
        'vm', 'create',
        '--resource-group', $ResourceGroupName,
        '--name', $VmName,
        '--image', 'MicrosoftWindowsServer:WindowsServer:2022-datacenter-azure-edition:latest',
        '--size', $VmSize,
        '--admin-username', $AdminUsername,
        '--admin-password', $AdminPassword,
        '--authentication-type', 'password'
    )

    if ($NoPublicIp) {
        $vmArgs += @('--public-ip-address', '""')
    }

    az @vmArgs --output none
} else {
    Write-Step 'VM already exists, skipping create'
}

Write-Step 'Bootstrapping MCP executable and file share mount on VM'
$downloadUrl = if ($McpVersion -eq 'latest') {
    "https://marketplace.visualstudio.com/_apis/public/gallery/publishers/analysis-services/vsextensions/powerbi-modeling-mcp/latest/vspackage?targetPlatform=$McpPlatform"
} else {
    "https://marketplace.visualstudio.com/_apis/public/gallery/publishers/analysis-services/vsextensions/powerbi-modeling-mcp/$McpVersion/vspackage?targetPlatform=$McpPlatform"
}

$bootstrapScript = @"
param(
  [string]
  `$StorageAccount,
  [string]
  `$StorageKey,
  [string]
  `$ShareName,
  [string]
  `$DownloadUrl
)

`$ErrorActionPreference = 'Stop'

New-Item -ItemType Directory -Path 'C:\mcp' -Force | Out-Null
New-Item -ItemType Directory -Path 'C:\worker' -Force | Out-Null

`$securePassword = ConvertTo-SecureString `$StorageKey -AsPlainText -Force
`$credential = New-Object System.Management.Automation.PSCredential("Azure\`$StorageAccount", `$securePassword)

if (-not (Get-PSDrive -Name P -ErrorAction SilentlyContinue)) {
    New-PSDrive -Name P -PSProvider FileSystem -Root "\\`$StorageAccount.file.core.windows.net\`$ShareName" -Credential `$credential -Persist | Out-Null
}

New-Item -ItemType Directory -Path 'P:\projects' -Force | Out-Null
New-Item -ItemType Directory -Path 'P:\logs' -Force | Out-Null

`$zipPath = 'C:\mcp\powerbi-modeling-mcp.zip'
Invoke-WebRequest -Uri `$DownloadUrl -OutFile `$zipPath

`$extractPath = 'C:\mcp\installed'
if (Test-Path `$extractPath) {
    Remove-Item `$extractPath -Recurse -Force
}
Expand-Archive -Path `$zipPath -DestinationPath `$extractPath -Force

`$exe = Get-ChildItem -Path `$extractPath -Recurse -File -Filter 'powerbi-modeling-mcp.exe' | Select-Object -First 1
if (-not `$exe) {
    throw 'powerbi-modeling-mcp.exe not found after extraction.'
}

`$status = @{
    mcpExePath = `$exe.FullName
    mountedShare = 'P:'
    sharePath = "\\`$StorageAccount.file.core.windows.net\`$ShareName"
    projectsPath = 'P:\projects'
    logsPath = 'P:\logs'
} | ConvertTo-Json -Compress

Set-Content -Path 'C:\worker\mcp-worker-status.json' -Value `$status -Encoding UTF8
Write-Output `$status
"@

$runResult = az vm run-command invoke `
    --resource-group $ResourceGroupName `
    --name $VmName `
    --command-id RunPowerShellScript `
    --scripts $bootstrapScript `
    --parameters StorageAccount=$StorageAccountName StorageKey=$storageKey ShareName=$FileShareName DownloadUrl=$downloadUrl `
    --output json | ConvertFrom-Json

Write-Step 'Deployment result summary'
$publicIp = az vm list-ip-addresses --resource-group $ResourceGroupName --name $VmName --query "[0].virtualMachine.network.publicIpAddresses[0].ipAddress" -o tsv
if (-not $publicIp) { $publicIp = '(none)' }

Write-Host "VM Name:            $VmName" -ForegroundColor White
Write-Host "Resource Group:     $ResourceGroupName" -ForegroundColor White
Write-Host "Admin Username:     $AdminUsername" -ForegroundColor White
Write-Host "Admin Password:     $AdminPassword" -ForegroundColor Yellow
Write-Host "Public IP:          $publicIp" -ForegroundColor White
Write-Host "Storage Share:      \\$StorageAccountName.file.core.windows.net\$FileShareName" -ForegroundColor White
Write-Host "Run Command Status: $($runResult.value[0].displayStatus)" -ForegroundColor Green

Write-Host "`nWorker bootstrap output:" -ForegroundColor Green
Write-Host $runResult.value[0].message
