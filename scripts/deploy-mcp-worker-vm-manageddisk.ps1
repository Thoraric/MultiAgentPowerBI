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
    [string]$VmSize = 'Standard_B1ms',

    [Parameter(Mandatory = $false)]
    [string]$DataDiskName = 'mcp-worker-projects-disk',

    [Parameter(Mandatory = $false)]
    [int]$DataDiskSizeGB = 128,

    [Parameter(Mandatory = $false)]
    [string]$McpVersion = 'latest',

    [Parameter(Mandatory = $false)]
    [string]$McpPlatform = 'win32-x64'
)

$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'powerbi-modeling-mcp-common.ps1')

function Write-Step {
    param([string]$Message)
    Write-Host "`n==> $Message" -ForegroundColor Cyan
}

function New-RandomPassword {
    $chars = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789'
    $random = -join (1..28 | ForEach-Object { $chars[(Get-Random -Minimum 0 -Maximum $chars.Length)] })
    return "Aa1$random"
}

function Ensure-ProviderRegistered {
    param([string]$Namespace)

    $state = az provider show --namespace $Namespace --query registrationState -o tsv
    if ($state -ne 'Registered') {
        az provider register --namespace $Namespace --wait --output none
    }
}

function Invoke-VmScript {
    param(
        [string]$ResourceGroupName,
        [string]$VmName,
        [string[]]$Scripts,
        [int]$MaxRetries = 12,
        [int]$DelaySeconds = 20
    )

    for ($attempt = 1; $attempt -le $MaxRetries; $attempt++) {
        $raw = az vm run-command invoke `
            --resource-group $ResourceGroupName `
            --name $VmName `
            --command-id RunPowerShellScript `
            --scripts $Scripts `
            --output json 2>&1

        if ($LASTEXITCODE -eq 0) {
            return ($raw | ConvertFrom-Json)
        }

        $rawText = ($raw | Out-String)
        if ($rawText -match 'Run command extension execution is in progress|\(Conflict\)') {
            Start-Sleep -Seconds $DelaySeconds
            continue
        }

        throw "VM run-command failed: $rawText"
    }

    throw 'VM run-command retries exhausted due repeated Conflict state.'
}

Write-Step 'Checking Azure context'
$null = az account show --output none

Write-Step 'Ensuring required Azure resource providers are registered'
Ensure-ProviderRegistered -Namespace 'Microsoft.Compute'
Ensure-ProviderRegistered -Namespace 'Microsoft.Network'
Ensure-ProviderRegistered -Namespace 'Microsoft.Storage'

Write-Step 'Ensuring resource group exists'
$exists = az group exists --name $ResourceGroupName
if ($exists -ne 'true') {
    az group create --name $ResourceGroupName --location $Location --output none
}

if ([string]::IsNullOrWhiteSpace($AdminPassword)) {
    $AdminPassword = New-RandomPassword
    Write-Host 'Generated an admin password for this deployment.' -ForegroundColor Yellow
}

$vmExists = az vm show --resource-group $ResourceGroupName --name $VmName --query name -o tsv 2>$null
if ($LASTEXITCODE -ne 0 -or -not $vmExists) {
    Write-Step 'Creating Windows VM worker'
    az vm create `
        --resource-group $ResourceGroupName `
        --name $VmName `
        --location $Location `
        --image 'MicrosoftWindowsServer:WindowsServer:2022-datacenter-azure-edition:latest' `
        --size $VmSize `
        --admin-username $AdminUsername `
        --admin-password $AdminPassword `
        --authentication-type password `
        --output none
    if ($LASTEXITCODE -ne 0) {
        throw 'VM creation failed.'
    }
} else {
    Write-Step 'VM already exists, skipping create'
}

$diskExists = az disk show --resource-group $ResourceGroupName --name $DataDiskName --query name -o tsv 2>$null
if ($LASTEXITCODE -ne 0 -or -not $diskExists) {
    Write-Step 'Creating managed data disk for project storage'
    az disk create `
        --resource-group $ResourceGroupName `
        --name $DataDiskName `
        --location $Location `
        --size-gb $DataDiskSizeGB `
        --sku StandardSSD_LRS `
        --output none
    if ($LASTEXITCODE -ne 0) {
        throw 'Managed disk creation failed.'
    }
} else {
    Write-Step 'Managed data disk already exists, skipping create'
}

$attached = az vm show --resource-group $ResourceGroupName --name $VmName --query "storageProfile.dataDisks[?name=='$DataDiskName'] | length(@)" -o tsv
if ($LASTEXITCODE -ne 0) {
    throw 'Unable to query VM data disk attachments.'
}
if ($attached -eq '0') {
    Write-Step 'Attaching managed data disk to VM'
    az vm disk attach `
        --resource-group $ResourceGroupName `
        --vm-name $VmName `
        --name $DataDiskName `
        --output none
    if ($LASTEXITCODE -ne 0) {
        throw 'Managed disk attach failed.'
    }
} else {
    Write-Step 'Managed data disk already attached'
}

Write-Step 'Preparing project storage mount (P:) on VM'
$storageSetup = Invoke-VmScript -ResourceGroupName $ResourceGroupName -VmName $VmName -Scripts @(
    'Initialize-Disk -Number 2 -PartitionStyle GPT -ErrorAction SilentlyContinue | Out-Null',
    'New-Partition -DiskNumber 2 -UseMaximumSize -DriveLetter P -ErrorAction SilentlyContinue | Out-Null',
    'Format-Volume -DriveLetter P -FileSystem NTFS -NewFileSystemLabel ProjectStorage -Force -ErrorAction SilentlyContinue | Out-Null',
    'New-Item -ItemType Directory -Path "P:\projects" -Force | Out-Null',
    'New-Item -ItemType Directory -Path "P:\logs" -Force | Out-Null',
    'Test-Path "P:\projects"',
    'Test-Path "P:\logs"'
)

$mcpInfo = Get-PowerBIModelingMcpMarketplaceInfo -Version $McpVersion -Platform $McpPlatform
Write-Step "Installing MCP package version $($mcpInfo.Version) on VM"
$mcpInstall = Invoke-VmScript -ResourceGroupName $ResourceGroupName -VmName $VmName -Scripts @(
    'New-Item -ItemType Directory -Path "C:\mcp" -Force | Out-Null',
    "Invoke-WebRequest -Uri '$($mcpInfo.DownloadUrl)' -OutFile 'C:\mcp\powerbi-modeling-mcp.zip' -UseBasicParsing",
    'if (Test-Path "C:\mcp\installed") { Remove-Item "C:\mcp\installed" -Recurse -Force }',
    'Expand-Archive -Path "C:\mcp\powerbi-modeling-mcp.zip" -DestinationPath "C:\mcp\installed" -Force',
    'Get-ChildItem "C:\mcp\installed" -Recurse -File -Filter "powerbi-modeling-mcp.exe" | Select-Object -First 1 -ExpandProperty FullName'
)

Write-Step 'Writing worker status contract file'
$statusWrite = Invoke-VmScript -ResourceGroupName $ResourceGroupName -VmName $VmName -Scripts @(
    'New-Item -ItemType Directory -Path "C:\worker" -Force | Out-Null',
    '@{mcpExePath="C:\mcp\installed\extension\server\powerbi-modeling-mcp.exe";mountedProjectDrive="P:";projectsPath="P:\projects";logsPath="P:\logs"} | ConvertTo-Json -Compress | Set-Content -Path C:\worker\mcp-worker-status.json -Encoding UTF8',
    'Get-Content C:\worker\mcp-worker-status.json',
    'Test-Path C:\worker\mcp-worker-status.json'
)

Write-Step 'Deployment result summary'
$publicIp = az vm list-ip-addresses --resource-group $ResourceGroupName --name $VmName --query "[0].virtualMachine.network.publicIpAddresses[0].ipAddress" -o tsv
if (-not $publicIp) { $publicIp = '(none)' }

Write-Host "VM Name:            $VmName" -ForegroundColor White
Write-Host "Resource Group:     $ResourceGroupName" -ForegroundColor White
Write-Host "Location:           $Location" -ForegroundColor White
Write-Host "VM Size:            $VmSize" -ForegroundColor White
Write-Host "Admin Username:     $AdminUsername" -ForegroundColor White
Write-Host "Admin Password:     $AdminPassword" -ForegroundColor Yellow
Write-Host "Public IP:          $publicIp" -ForegroundColor White
Write-Host "MCP Version:        $($mcpInfo.Version)" -ForegroundColor White

Write-Host "`nStorage setup output:" -ForegroundColor Green
Write-Host ($storageSetup.value[0].message)
Write-Host "`nMCP install output:" -ForegroundColor Green
Write-Host ($mcpInstall.value[0].message)
Write-Host "`nWorker status file output:" -ForegroundColor Green
Write-Host ($statusWrite.value[0].message)
