$ErrorActionPreference = 'Stop'

$rawDisk = Get-Disk | Where-Object PartitionStyle -Eq 'RAW' | Select-Object -First 1
if ($rawDisk) {
    Initialize-Disk -Number $rawDisk.Number -PartitionStyle GPT -PassThru | Out-Null
    New-Partition -DiskNumber $rawDisk.Number -UseMaximumSize -DriveLetter P | Out-Null
    Format-Volume -DriveLetter P -FileSystem NTFS -NewFileSystemLabel 'ProjectStorage' -Confirm:$false | Out-Null
}

if (-not (Get-PSDrive -Name P -ErrorAction SilentlyContinue)) {
    $volume = Get-Volume | Where-Object FileSystemLabel -EQ 'ProjectStorage' | Select-Object -First 1
    if ($volume -and $volume.DriveLetter -ne 'P') {
        Set-Partition -DriveLetter $volume.DriveLetter -NewDriveLetter P
    }
}

if (-not (Get-PSDrive -Name P -ErrorAction SilentlyContinue)) {
    throw 'Project drive P: is not available after disk initialization.'
}

New-Item -ItemType Directory -Path 'P:\projects' -Force | Out-Null
New-Item -ItemType Directory -Path 'P:\logs' -Force | Out-Null
New-Item -ItemType Directory -Path 'C:\mcp' -Force | Out-Null
New-Item -ItemType Directory -Path 'C:\worker' -Force | Out-Null

$downloadUrl = 'https://marketplace.visualstudio.com/_apis/public/gallery/publishers/analysis-services/vsextensions/powerbi-modeling-mcp/latest/vspackage?targetPlatform=win32-x64'
$zipPath = 'C:\mcp\powerbi-modeling-mcp.zip'
Invoke-WebRequest -Uri $downloadUrl -OutFile $zipPath

$extractPath = 'C:\mcp\installed'
if (Test-Path $extractPath) {
    Remove-Item $extractPath -Recurse -Force
}
Expand-Archive -Path $zipPath -DestinationPath $extractPath -Force

$mcpExe = Get-ChildItem -Path $extractPath -Recurse -File -Filter 'powerbi-modeling-mcp.exe' | Select-Object -First 1
if (-not $mcpExe) {
    throw 'powerbi-modeling-mcp.exe not found after extraction.'
}

$status = @{
    mcpExePath = $mcpExe.FullName
    mountedProjectDrive = 'P:'
    projectsPath = 'P:\projects'
    logsPath = 'P:\logs'
    updatedUtc = (Get-Date).ToUniversalTime().ToString('o')
} | ConvertTo-Json -Compress

Set-Content -Path 'C:\worker\mcp-worker-status.json' -Value $status -Encoding UTF8
Write-Output $status
