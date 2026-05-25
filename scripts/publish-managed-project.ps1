param(
    [Parameter(Mandatory = $true)]
    [string]$ProjectId,

    [Parameter(Mandatory = $true)]
    [string]$ProjectPath,

    [Parameter(Mandatory = $false)]
    [string]$DisplayName = '',

    [Parameter(Mandatory = $false)]
    [string]$BaseUrl = 'https://pbipeditor-api-dev.azurewebsites.net'
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem

function Write-Step {
    param([string]$Message)
    Write-Host "`n==> $Message" -ForegroundColor Cyan
}

$resolvedProjectPath = (Resolve-Path $ProjectPath).Path
$projectRoot = Split-Path -Parent $PSScriptRoot
$tempRoot = Join-Path $projectRoot 'data-local\publish'
New-Item -ItemType Directory -Force -Path $tempRoot | Out-Null
$zipPath = Join-Path $tempRoot "$ProjectId-publish.zip"

Write-Step 'Creating a zip archive from the local PBIP folder'
if (Test-Path $zipPath) {
    Remove-Item $zipPath -Force
}
[System.IO.Compression.ZipFile]::CreateFromDirectory(
    $resolvedProjectPath,
    $zipPath,
    [System.IO.Compression.CompressionLevel]::Optimal,
    $false
)

Write-Step 'Publishing the PBIP bundle back to Azure'
$command = @(
    'curl.exe',
    '-i',
    '-X', 'POST',
    "$BaseUrl/api/projects/register-upload",
    '-F', "project_id=$ProjectId",
    '-F', "pbip_archive=@$zipPath;type=application/zip"
)

if (-not [string]::IsNullOrWhiteSpace($DisplayName)) {
    $command += @('-F', "display_name=$DisplayName")
}

& $command[0] @($command[1..($command.Length - 1)])

Write-Host "`nPublish finished." -ForegroundColor Green
Write-Host "Uploaded zip: $zipPath" -ForegroundColor Gray
