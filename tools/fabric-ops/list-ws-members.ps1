$token = az account get-access-token --resource "https://analysis.windows.net/powerbi/api" --query accessToken -o tsv
$h = @{ Authorization = "Bearer $token" }
$r = Invoke-RestMethod -Uri "https://api.powerbi.com/v1.0/myorg/groups/8c594253-020c-423a-b4b4-d57c9c2906d5/users" -Headers $h
foreach ($u in $r.value) {
    Write-Host "$($u.displayName) | $($u.identifier) | $($u.principalType) | $($u.groupUserAccessRight)"
}
