# 关闭 ENT-TI 自动发布接收器：删除计划任务；可选清空安装目录。
#
# 部署机管理员 PowerShell 中运行：
#   powershell -ExecutionPolicy Bypass -File Disable-Receiver.ps1
#   powershell -ExecutionPolicy Bypass -File Disable-Receiver.ps1 -Purge
#
# 不加 -Purge：只停掉并删除计划任务，脚本、密钥、状态全部保留，随时可用 Install-Receiver.ps1 恢复。
# 加 -Purge：连 D:\ENTTI_Handoff 一起删除（签名密钥、状态、暂存包都清空），需要输入 YES 确认。

param(
    [string]$InstallRoot = 'D:\ENTTI_Handoff',
    [string]$TaskName = 'ENTTI_Release_Receiver',
    [switch]$Purge,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw '关闭接收器需要管理员权限（删除计划任务）。请以管理员身份重新打开 PowerShell。'
}

Write-Host '=== 关闭 ENT-TI 自动发布接收器 ===' -ForegroundColor Cyan

$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($null -eq $task) {
    Write-Host "计划任务 $TaskName 不存在，可能已经关闭。" -ForegroundColor Yellow
}
else {
    if ($task.State -eq 'Running') {
        Stop-ScheduledTask -TaskName $TaskName
        Start-Sleep -Seconds 3
        Write-Host '已停止正在运行的一轮检查。'
    }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "已删除计划任务：$TaskName" -ForegroundColor Green
}

if ($Purge) {
    if (-not (Test-Path -LiteralPath $InstallRoot)) {
        Write-Host "安装目录不存在：$InstallRoot" -ForegroundColor Yellow
    }
    else {
        if (-not $Force) {
            $answer = Read-Host "将删除 $InstallRoot（含签名密钥、状态、暂存包）。输入 YES 继续"
            if ($answer -ne 'YES') {
                Write-Host '已取消删除；计划任务已关闭，其余保持原样。' -ForegroundColor Yellow
                return
            }
        }
        Remove-Item -LiteralPath $InstallRoot -Recurse -Force
        Write-Host "已删除安装目录：$InstallRoot" -ForegroundColor Green
    }
}
else {
    Write-Host "保留安装目录：$InstallRoot（脚本、密钥、状态都在，可随时恢复）"
}

Write-Host ''
Write-Host '自动升级已关闭：计划任务不会再跑，坚果云里剩下的发布包也不会被处理。' -ForegroundColor Cyan
Write-Host '验证：Get-ScheduledTask -TaskName ENTTI_Release_Receiver 应报「不存在」'
Write-Host '恢复：用 Install-Receiver.ps1 重新安装即可（保留的密钥会直接复用）。'
