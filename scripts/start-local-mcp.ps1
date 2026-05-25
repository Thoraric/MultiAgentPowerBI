param(
    [Parameter(Mandatory = $false)]
    [string]$ResourceGroupName = 'pbip-editor-rg',

    [Parameter(Mandatory = $false)]
    [string]$WebAppName = 'pbipeditor-api-dev',

    [Parameter(Mandatory = $false)]
    [string]$PowerBIModelingMcpCommand,

    [Parameter(Mandatory = $false)]
    [string]$PowerBIModelingMcpArgs = '["--start"]',

    [Parameter(Mandatory = $false)]
    [string]$PowerBIModelingMcpVersion = 'latest',

    [Parameter(Mandatory = $false)]
    [string]$PowerBIModelingMcpInstallRoot = 'data-local\tools\powerbi-modeling-mcp',

    [Parameter(Mandatory = $false)]
    [int]$Port = 8000,

    [Parameter(Mandatory = $false)]
    [string]$VenvPath = '.venv-local',

    [Parameter(Mandatory = $false)]
    [switch]$SkipInstall,

    [Parameter(Mandatory = $false)]
    [switch]$SkipMcpInstall,

    [Parameter(Mandatory = $false)]
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'powerbi-modeling-mcp-common.ps1')

function Write-Step {
    param([string]$Message)
    Write-Host "`n==> $Message" -ForegroundColor Cyan
}

function Write-Info {
    param([string]$Message)
    Write-Host $Message -ForegroundColor Gray
}

function Resolve-PythonCommand {
    $candidates = @(
        @{ Command = 'py'; Arguments = @('-3.11') },
        @{ Command = 'py'; Arguments = @('-3.10') },
        @{ Command = 'python'; Arguments = @() }
    )

    foreach ($candidate in $candidates) {
        if (Get-Command $candidate.Command -ErrorAction SilentlyContinue) {
            return $candidate
        }
    }

    throw 'Python was not found. Install Python 3.10+ and try again.'
}

function Get-AppSettingMap {
    param(
        [string]$WebAppName,
        [string]$ResourceGroupName
    )

    $settings = az webapp config appsettings list `
        --name $WebAppName `
        --resource-group $ResourceGroupName `
        --output json | ConvertFrom-Json

    $map = @{}
    foreach ($entry in $settings) {
        $map[$entry.name] = [string]$entry.value
    }
    return $map
}

Write-Step 'Checking Azure CLI login and loading Azure app settings'
$null = az account show --output none
$appSettings = Get-AppSettingMap -WebAppName $WebAppName -ResourceGroupName $ResourceGroupName

$python = Resolve-PythonCommand
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$venvRoot = Join-Path $projectRoot $VenvPath
$venvPython = Join-Path $venvRoot 'Scripts\python.exe'
$localDataRoot = Join-Path $projectRoot 'data-local'

Write-Step 'Resolving the local Power BI Modeling MCP executable'
if (-not $PowerBIModelingMcpCommand) {
    $PowerBIModelingMcpCommand = Find-PowerBIModelingMcpExecutable `
        -ProjectRoot $projectRoot `
        -InstallRootRelative $PowerBIModelingMcpInstallRoot
}

if (-not $PowerBIModelingMcpCommand -and -not $SkipMcpInstall) {
    Write-Info 'No existing Modeling MCP installation was found. Downloading the official Microsoft package.'
    $PowerBIModelingMcpCommand = Install-PowerBIModelingMcp `
        -ProjectRoot $projectRoot `
        -Version $PowerBIModelingMcpVersion `
        -InstallRootRelative $PowerBIModelingMcpInstallRoot
}

if ([string]::IsNullOrWhiteSpace($PowerBIModelingMcpCommand)) {
    throw 'A local Power BI Modeling MCP executable path is required. Run .\scripts\install-powerbi-modeling-mcp.ps1 or pass -PowerBIModelingMcpCommand.'
}

if (-not (Test-Path $PowerBIModelingMcpCommand)) {
    throw "The MCP executable was not found: $PowerBIModelingMcpCommand"
}

Write-Step 'Preparing local Python environment'
if (-not (Test-Path $venvPython)) {
    & $python.Command @($python.Arguments + @('-m', 'venv', $venvRoot))
}

if (-not $SkipInstall) {
    & $venvPython -m pip install --upgrade pip
    & $venvPython -m pip install -r (Join-Path $projectRoot 'requirements.txt')
}

Write-Step 'Setting local environment variables'
$env:API_HOST = '127.0.0.1'
$env:API_PORT = [string]$Port
$env:API_RELOAD = 'true'
$env:DEBUG = 'false'
$env:APP_DATA_PATH = $localDataRoot
$env:PBIP_REPOSITORY_PATH = Join-Path $localDataRoot 'pbip-repository'
$env:PROJECT_REGISTRY_PATH = Join-Path $localDataRoot 'project-registry.json'
$env:CONTEXT_CACHE_PATH = Join-Path $localDataRoot 'context-cache'
$env:AZURE_AI_PROJECT_NAME = $appSettings['AZURE_AI_PROJECT_NAME']
$env:AZURE_AI_PROJECT_ENDPOINT = $appSettings['AZURE_AI_PROJECT_ENDPOINT']
$env:AZURE_AI_MODEL_DEPLOYMENT = $appSettings['AZURE_AI_MODEL_DEPLOYMENT']
$env:AZURE_STORAGE_ACCOUNT = $appSettings['AZURE_STORAGE_ACCOUNT']
$env:AZURE_STORAGE_KEY = $appSettings['AZURE_STORAGE_KEY']
$env:AZURE_CONTEXT_CONTAINER_NAME = $appSettings['AZURE_CONTEXT_CONTAINER_NAME']
$env:AZURE_BACKUP_CONTAINER_NAME = $appSettings['AZURE_BACKUP_CONTAINER_NAME']
$env:GIT_USER_NAME = $appSettings['GIT_USER_NAME']
$env:GIT_USER_EMAIL = $appSettings['GIT_USER_EMAIL']
$env:AI_CLEANUP_TEMP_AGENTS = 'true'
$env:POWERBI_MCP_TRANSPORT = 'stdio'
$env:POWERBI_MODELING_MCP_COMMAND = (Resolve-Path $PowerBIModelingMcpCommand).Path
$env:POWERBI_MODELING_MCP_ARGS = $PowerBIModelingMcpArgs
$env:POWERBI_MODELING_MCP_SKIP_CONFIRMATION = 'true'

New-Item -ItemType Directory -Force -Path $localDataRoot | Out-Null

Write-Host "`nLocal MCP server settings:" -ForegroundColor Green
Write-Info "  API docs:          http://127.0.0.1:$Port/docs"
Write-Info "  Health check:      http://127.0.0.1:$Port/health"
Write-Info "  Local data folder: $localDataRoot"
Write-Info "  MCP executable:    $($env:POWERBI_MODELING_MCP_COMMAND)"
Write-Info "  Azure Foundry endpoint: $($env:AZURE_AI_PROJECT_ENDPOINT)"
Write-Info "  Azure model deployment: $($env:AZURE_AI_MODEL_DEPLOYMENT)"

if (-not $NoBrowser) {
    Start-Process "http://127.0.0.1:$Port/docs" | Out-Null
}

Write-Step 'Starting the local MCP-enabled API server'
Push-Location $projectRoot
try {
    & $venvPython -m uvicorn src.api.main:app --host 127.0.0.1 --port $Port --reload
} finally {
    Pop-Location
}
