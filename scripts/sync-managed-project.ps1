param(
    [Parameter(Mandatory = $true)]
    [string]$ProjectId,

    [Parameter(Mandatory = $false)]
    [string]$BaseUrl = 'https://pbipeditor-api-dev.azurewebsites.net',

    [Parameter(Mandatory = $false)]
    [string]$OutputRoot = '.\data-local\imports',

    [Parameter(Mandatory = $false)]
    [switch]$NoExtract
)

$ErrorActionPreference = 'Stop'

function Write-Step {
    param([string]$Message)
    Write-Host "`n==> $Message" -ForegroundColor Cyan
}

$projectRoot = Split-Path -Parent $PSScriptRoot
$destinationRoot = (Resolve-Path $projectRoot).Path
$outputRootPath = Join-Path $destinationRoot $OutputRoot
$projectFolder = Join-Path $outputRootPath $ProjectId
$zipPath = Join-Path $outputRootPath "$ProjectId-managed.zip"

Write-Step 'Downloading the managed PBIP bundle from Azure'
New-Item -ItemType Directory -Force -Path $outputRootPath | Out-Null
Invoke-WebRequest -Uri "$BaseUrl/api/projects/$ProjectId/download" -OutFile $zipPath

if (-not $NoExtract) {
    Write-Step 'Extracting the managed PBIP bundle locally'
    if (Test-Path $projectFolder) {
        Remove-Item $projectFolder -Recurse -Force
    }
    Expand-Archive -Path $zipPath -DestinationPath $projectFolder -Force
}

Write-Host "`nManaged PBIP download complete." -ForegroundColor Green
Write-Host "Zip file: $zipPath" -ForegroundColor Gray
if (-not $NoExtract) {
    Write-Host "Extracted folder: $projectFolder" -ForegroundColor Gray
}
