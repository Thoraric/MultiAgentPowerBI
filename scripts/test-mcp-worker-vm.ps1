param(
    [Parameter(Mandatory = $false)]
    [string]$ResourceGroupName = 'coassist-v1-rg',

    [Parameter(Mandatory = $false)]
    [string]$VmName = 'mcp-worker-vm'
)

$ErrorActionPreference = 'Stop'

Write-Host "`n==> Running MCP worker validation command on VM" -ForegroundColor Cyan

$result = az vm run-command invoke `
    --resource-group $ResourceGroupName `
    --name $VmName `
    --command-id RunPowerShellScript `
    --scripts 'Test-Path "P:\projects"' `
             'Test-Path "P:\logs"' `
             'Test-Path "C:\mcp\installed\extension\server\powerbi-modeling-mcp.exe"' `
             'Test-Path "C:\worker\mcp-worker-status.json"' `
             'if (Test-Path "C:\worker\mcp-worker-status.json") { Get-Content "C:\worker\mcp-worker-status.json" }' `
    --output json | ConvertFrom-Json

$stdout = $result.value | Where-Object { $_.code -like 'ComponentStatus/StdOut/*' } | Select-Object -First 1
$stderr = $result.value | Where-Object { $_.code -like 'ComponentStatus/StdErr/*' } | Select-Object -First 1

Write-Host "Display status: $($stdout.displayStatus)" -ForegroundColor Green
if ($stderr -and $stderr.message) {
    Write-Host "`nStderr:" -ForegroundColor Yellow
    Write-Host $stderr.message
}

Write-Host "`nStdout:" -ForegroundColor Green
Write-Host $stdout.message

$lines = @()
if ($stdout.message) {
    $lines = $stdout.message -split "`r?`n"
}

$checks = [pscustomobject]@{
    projectsPathExists = if ($lines.Count -ge 1) { [System.Convert]::ToBoolean($lines[0]) } else { $false }
    logsPathExists = if ($lines.Count -ge 2) { [System.Convert]::ToBoolean($lines[1]) } else { $false }
    mcpExeExists = if ($lines.Count -ge 3) { [System.Convert]::ToBoolean($lines[2]) } else { $false }
    statusFileExists = if ($lines.Count -ge 4) { [System.Convert]::ToBoolean($lines[3]) } else { $false }
    statusFilePayload = if ($lines.Count -ge 5) { ($lines[4..($lines.Count - 1)] -join "`n") } else { '' }
}

Write-Host "`nValidation summary:" -ForegroundColor Cyan
$checks | ConvertTo-Json -Depth 5
