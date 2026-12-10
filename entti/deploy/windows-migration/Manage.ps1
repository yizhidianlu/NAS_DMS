param([ValidateSet('Start','Stop','Check')][string]$Action='Check',[string]$Root)
. "$PSScriptRoot/Common.ps1"
try {
    if (-not $Root) { $Root=Split-Path -Parent $PSScriptRoot }
    $state=Set-ComposeContext $Root
    if ($state.status -ne 'verified-local') { throw '部署尚未通过验证，不能启动；请先排查迁移失败原因。' }
    Assert-Docker
    if ($Action -eq 'Stop') { Invoke-Compose @('stop'); exit 0 }
    if ($Action -eq 'Start') { Invoke-Compose @('up','-d','--pull','never') }
    Wait-Health $state.port $state.bindIP
    Write-Host "服务正常：http://$($state.bindIP):$($state.port)" -ForegroundColor Green
    Invoke-Compose @('ps')
} catch { Write-Host $_.Exception.Message -ForegroundColor Red; exit 1 }
