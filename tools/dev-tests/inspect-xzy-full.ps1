$token = az account get-access-token --resource "https://analysis.windows.net/powerbi/api" --query accessToken -o tsv
$workspace = "8c594253-020c-423a-b4b4-d57c9c2906d5"
$reportId = "42e95ec3-3d10-414a-aa86-26fd760b9213"

$fabricToken = az account get-access-token --resource "https://api.fabric.microsoft.com" --query accessToken -o tsv
$fabricHeaders = @{
    Authorization  = "Bearer $fabricToken"
    "Content-Type" = "application/json"
}

$defResp = Invoke-WebRequest -Uri "https://api.fabric.microsoft.com/v1/workspaces/$workspace/reports/$reportId/getDefinition" -Method Post -Headers $fabricHeaders -Body "{}" -UseBasicParsing
if ($defResp.StatusCode -eq 202) {
    $location = $defResp.Headers.Location
    if ($location -is [array]) { $location = $location[0] }
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 2
        $statusResp = Invoke-WebRequest -Uri $location -Headers $fabricHeaders -UseBasicParsing
        $status = ($statusResp.Content | ConvertFrom-Json).status
        if ($status -eq "Succeeded") {
            $defResp = Invoke-WebRequest -Uri "$location/result" -Headers $fabricHeaders -UseBasicParsing
            break
        } elseif ($status -eq "Failed") { exit 1 }
    }
}

$def = $defResp.Content | ConvertFrom-Json
$parts = $def.definition.parts

Write-Host "=== FULL visual.json content (pie chart) ==="
$vp = $parts | Where-Object { $_.path -like "*visuals/*/visual.json" } | Select-Object -First 1
$content = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($vp.payload))
Write-Host $content

Write-Host ""
Write-Host "=== FULL page.json content ==="
$pp = $parts | Where-Object { $_.path -like "*/page.json" -and $_.path -notlike "*pages.json*" } | Select-Object -First 1
$content2 = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($pp.payload))
Write-Host $content2

Write-Host ""
Write-Host "=== FULL definition/report.json content ==="
$rj = $parts | Where-Object { $_.path -eq "definition/report.json" } | Select-Object -First 1
$content3 = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($rj.payload))
Write-Host $content3

Write-Host ""
Write-Host "=== FULL definition.pbir content ==="
$pbir = $parts | Where-Object { $_.path -eq "definition.pbir" } | Select-Object -First 1
if ($pbir) {
    $content4 = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($pbir.payload))
    Write-Host $content4
}

Write-Host ""
Write-Host "=== FULL .platform content ==="
$plat = $parts | Where-Object { $_.path -eq ".platform" } | Select-Object -First 1
if ($plat) {
    $content5 = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($plat.payload))
    Write-Host $content5
}
