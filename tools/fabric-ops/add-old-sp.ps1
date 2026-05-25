$token = az account get-access-token --resource "https://analysis.windows.net/powerbi/api" --query accessToken -o tsv
$workspace_id = "8c594253-020c-423a-b4b4-d57c9c2906d5"
# Old bot SP object ID
$body = '{"identifier":"708d0ff3-a0d1-45bb-bd16-569d99f1fbe5","groupUserAccessRight":"Contributor","principalType":"App"}'
$headers = @{
    Authorization = "Bearer $token"
    "Content-Type" = "application/json"
}
try {
    Invoke-RestMethod -Uri "https://api.powerbi.com/v1.0/myorg/groups/$workspace_id/users" -Method Post -Headers $headers -Body $body
    Write-Host "Old SP (391e27e1) added to workspace"
} catch {
    Write-Host "Error: $($_.Exception.Message)"
}
