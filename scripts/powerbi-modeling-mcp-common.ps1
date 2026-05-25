function Get-PowerBIModelingMcpMarketplaceInfo {
    param(
        [string]$Version = 'latest',
        [string]$Platform = 'win32-x64'
    )

    $publisher = 'analysis-services'
    $extensionName = 'powerbi-modeling-mcp'
    $resolvedVersion = $Version

    if ($resolvedVersion -eq 'latest') {
        try {
            $queryBody = @{
                filters = @(
                    @{
                        criteria = @(
                            @{ filterType = 7; value = $publisher },
                            @{ filterType = 8; value = $extensionName }
                        )
                        pageNumber = 1
                        pageSize = 1
                        sortBy = 0
                        sortOrder = 0
                    }
                )
                assetTypes = @()
                flags = 914
            } | ConvertTo-Json -Depth 8

            $response = Invoke-RestMethod `
                -Uri 'https://marketplace.visualstudio.com/_apis/public/gallery/extensionquery' `
                -Method Post `
                -Headers @{
                    Accept = 'application/json;api-version=7.2-preview.1'
                } `
                -ContentType 'application/json' `
                -Body $queryBody

            $resolvedVersion = $response.results[0].extensions[0].versions[0].version
        } catch {
            $resolvedVersion = '0.1.9'
        }
    }

    [pscustomobject]@{
        Publisher = $publisher
        ExtensionName = $extensionName
        Version = $resolvedVersion
        Platform = $Platform
        DownloadUrl = "https://marketplace.visualstudio.com/_apis/public/gallery/publishers/$publisher/vsextensions/$extensionName/$resolvedVersion/vspackage?targetPlatform=$Platform"
    }
}

function Find-PowerBIModelingMcpExecutable {
    param(
        [Parameter(Mandatory = $true)]
        [string]$ProjectRoot,

        [string]$InstallRootRelative = 'data-local\tools\powerbi-modeling-mcp'
    )

    $candidateFiles = New-Object System.Collections.Generic.List[object]
    $rootsToSearch = @(
        (Join-Path $ProjectRoot $InstallRootRelative),
        (Join-Path $env:USERPROFILE '.vscode\extensions'),
        (Join-Path $env:USERPROFILE '.vscode-insiders\extensions')
    )

    foreach ($root in $rootsToSearch) {
        if (-not (Test-Path $root)) {
            continue
        }

        Get-ChildItem -Path $root -Recurse -File -Filter 'powerbi-modeling-mcp.exe' -ErrorAction SilentlyContinue | ForEach-Object {
            $candidateFiles.Add($_)
        }
    }

    if ($candidateFiles.Count -eq 0) {
        return $null
    }

    $selected = $candidateFiles |
        Sort-Object @{
            Expression = {
                if ($_.FullName -match 'powerbi-modeling-mcp[\\\/]([0-9]+\.[0-9]+\.[0-9]+)') {
                    try {
                        return [version]$matches[1]
                    } catch {
                        return [version]'0.0.0'
                    }
                }
                return [version]'0.0.0'
            }
        }, @{
            Expression = 'LastWriteTimeUtc'
            Descending = $true
        } -Descending |
        Select-Object -First 1

    return $selected.FullName
}

function Install-PowerBIModelingMcp {
    param(
        [Parameter(Mandatory = $true)]
        [string]$ProjectRoot,

        [string]$Version = 'latest',
        [string]$Platform = 'win32-x64',
        [string]$InstallRootRelative = 'data-local\tools\powerbi-modeling-mcp',
        [switch]$Force
    )

    $marketplaceInfo = Get-PowerBIModelingMcpMarketplaceInfo -Version $Version -Platform $Platform
    $installRoot = Join-Path $ProjectRoot $InstallRootRelative
    $targetRoot = Join-Path $installRoot $marketplaceInfo.Version
    $exePath = Join-Path $targetRoot 'extension\server\powerbi-modeling-mcp.exe'

    if ((Test-Path $exePath) -and -not $Force) {
        return $exePath
    }

    New-Item -ItemType Directory -Force -Path $installRoot | Out-Null

    $downloadRoot = Join-Path $installRoot '_downloads'
    New-Item -ItemType Directory -Force -Path $downloadRoot | Out-Null
    $downloadPath = Join-Path $downloadRoot "powerbi-modeling-mcp-$($marketplaceInfo.Version).zip"

    Invoke-WebRequest -Uri $marketplaceInfo.DownloadUrl -OutFile $downloadPath

    if (Test-Path $targetRoot) {
        Remove-Item $targetRoot -Recurse -Force
    }

    Expand-Archive -Path $downloadPath -DestinationPath $targetRoot -Force

    if (-not (Test-Path $exePath)) {
        throw "The downloaded package did not contain extension\\server\\powerbi-modeling-mcp.exe under $targetRoot"
    }

    return $exePath
}
