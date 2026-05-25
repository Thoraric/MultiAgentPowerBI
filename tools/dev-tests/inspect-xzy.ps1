$token = az account get-access-token --resource "https://analysis.windows.net/powerbi/api" --query accessToken -o tsv
$headers = @{ Authorization = "Bearer $token" }
$workspace = "8c594253-020c-423a-b4b4-d57c9c2906d5"

# List reports
Write-Host "=== Listing reports ==="
$reports = Invoke-RestMethod -Uri "https://api.powerbi.com/v1.0/myorg/groups/$workspace/reports" -Headers $headers
$xzy = $reports.value | Where-Object { $_.name -like "*xzy*" }
if (-not $xzy) {
    Write-Host "xzy not found. Available:"
    $reports.value | ForEach-Object { Write-Host "  - $($_.name) ($($_.id))" }
    exit 1
}

Write-Host "Found xzy: id=$($xzy.id), name=$($xzy.name)"
$reportId = $xzy.id

# Pull report definition via Fabric API
Write-Host ""
Write-Host "=== Pulling report definition via Fabric API ==="
$fabricToken = az account get-access-token --resource "https://api.fabric.microsoft.com" --query accessToken -o tsv
$fabricHeaders = @{
    Authorization  = "Bearer $fabricToken"
    "Content-Type" = "application/json"
}

# POST to get definition
$defResp = Invoke-WebRequest -Uri "https://api.fabric.microsoft.com/v1/workspaces/$workspace/reports/$reportId/getDefinition" -Method Post -Headers $fabricHeaders -Body "{}" -UseBasicParsing
Write-Host "Status: $($defResp.StatusCode)"

if ($defResp.StatusCode -eq 202) {
    # Long running operation
    $location = $defResp.Headers.Location
    if ($location -is [array]) { $location = $location[0] }
    Write-Host "Long running op: $location"

    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 2
        $statusResp = Invoke-WebRequest -Uri $location -Headers $fabricHeaders -UseBasicParsing
        $status = ($statusResp.Content | ConvertFrom-Json).status
        Write-Host "  Attempt $i`: $status"
        if ($status -eq "Succeeded") {
            # Get the result
            $resultUrl = "$location/result"
            $defResp = Invoke-WebRequest -Uri $resultUrl -Headers $fabricHeaders -UseBasicParsing
            break
        } elseif ($status -eq "Failed") {
            Write-Host "Operation failed"
            exit 1
        }
    }
}

$def = $defResp.Content | ConvertFrom-Json
$parts = $def.definition.parts
Write-Host "Got $($parts.Count) parts"

Write-Host ""
Write-Host "=== All file paths ==="
foreach ($part in $parts) {
    Write-Host "  $($part.path)"
}

# Look at report.json content
Write-Host ""
Write-Host "=== report.json content ==="
$rjPart = $parts | Where-Object { $_.path -eq "report.json" -or $_.path -like "*report.json" } | Select-Object -First 1
if ($rjPart) {
    $content = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($rjPart.payload))
    $rj = $content | ConvertFrom-Json
    Write-Host "  Top-level keys: $($rj.PSObject.Properties.Name -join ', ')"
    if ($rj.sections) {
        Write-Host "  Legacy format: $($rj.sections.Count) sections"
        foreach ($sec in $rj.sections) {
            $vcs = if ($sec.visualContainers) { $sec.visualContainers.Count } else { 0 }
            Write-Host "    Section $($sec.name): $vcs visualContainers"
        }
    } else {
        Write-Host "  Modern format (no sections)"
        Write-Host "  First 500 chars: $($content.Substring(0, [Math]::Min(500, $content.Length)))"
    }
}

# Look at pages.json
Write-Host ""
Write-Host "=== pages.json content ==="
$pagesPart = $parts | Where-Object { $_.path -eq "definition/pages/pages.json" } | Select-Object -First 1
if ($pagesPart) {
    $content = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($pagesPart.payload))
    Write-Host "  $content"
}

# Look at any visual.json
Write-Host ""
Write-Host "=== First visual.json files ==="
$visualParts = $parts | Where-Object { $_.path -like "*visuals/*/visual.json" }
Write-Host "  Found $($visualParts.Count) visual.json files"
foreach ($vp in $visualParts | Select-Object -First 3) {
    Write-Host "  Path: $($vp.path)"
    $content = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($vp.payload))
    Write-Host "  First 300 chars: $($content.Substring(0, [Math]::Min(300, $content.Length)))"
    Write-Host ""
}
