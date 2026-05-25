$token = az account get-access-token --resource "https://analysis.windows.net/powerbi/api" --query accessToken -o tsv
$workspace_id = "8c594253-020c-423a-b4b4-d57c9c2906d5"
$body = '{"identifier":"ce17342a-2249-4626-ac10-b9bb57fa493a","groupUserAccessRight":"Contributor","principalType":"App"}'
$headers = @{
    Authorization = "Bearer $token"
    "Content-Type" = "application/json"
}
try {
    Invoke-RestMethod -Uri "https://api.powerbi.com/v1.0/myorg/groups/$workspace_id/users" -Method Post -Headers $headers -Body $body
    Write-Host "SP added successfully to workspace"
} catch {
    Write-Host "Error: $($_.Exception.Message)"
    Write-Host "Status: $($_.Exception.Response.StatusCode)"
}
