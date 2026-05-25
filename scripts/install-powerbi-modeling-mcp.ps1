param(
    [Parameter(Mandatory = $false)]
    [string]$Version = 'latest',

    [Parameter(Mandatory = $false)]
    [string]$Platform = 'win32-x64',

    [Parameter(Mandatory = $false)]
    [string]$InstallRoot = 'data-local\tools\powerbi-modeling-mcp',

    [Parameter(Mandatory = $false)]
    [switch]$Force
)

$ErrorActionPreference = 'Stop'

function Write-Step {
    param([string]$Message)
    Write-Host "`n==> $Message" -ForegroundColor Cyan
}

$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
. (Join-Path $PSScriptRoot 'powerbi-modeling-mcp-common.ps1')

Write-Step 'Resolving the official Microsoft Power BI Modeling MCP package'
$marketplaceInfo = Get-PowerBIModelingMcpMarketplaceInfo -Version $Version -Platform $Platform
Write-Host "Version: $($marketplaceInfo.Version)" -ForegroundColor Gray
Write-Host "Download: $($marketplaceInfo.DownloadUrl)" -ForegroundColor Gray

Write-Step 'Installing the local Modeling MCP executable'
$exePath = Install-PowerBIModelingMcp `
    -ProjectRoot $projectRoot `
    -Version $marketplaceInfo.Version `
    -Platform $Platform `
    -InstallRootRelative $InstallRoot `
    -Force:$Force

Write-Host "`nModeling MCP installation complete." -ForegroundColor Green
Write-Host "Executable: $exePath" -ForegroundColor Gray
