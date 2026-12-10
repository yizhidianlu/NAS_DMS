# 部署机一次性安装：部署接收脚本、录入签名密钥、生成配置、注册定时任务。
#
# 管理员 PowerShell 中执行（首次）：
#   powershell -ExecutionPolicy Bypass -File Install-Receiver.ps1 `
#     -SyncRoot "C:\Users\deploy\Nutstore\我的坚果云\ENTTI-Release" `
#     -KeyHex <Publish-Release.ps1 -InitKey 打印的 64 位密钥>
#
# 重新执行可更新脚本与配置；已存在的密钥不会被覆盖，除非显式传入 -KeyHex。

param(
    [string]$InstallRoot = 'D:\ENTTI_Handoff',
    [Parameter(Mandatory = $true)][string]$SyncRoot,
    [string]$KeyHex,
    [string]$KeyFile,
    [string]$AppHealthUrl = 'http://172.18.204.96:8080/api/health',
    [string]$PortalHealthUrl = 'http://127.0.0.1:18087/portal-api/health',
    [string]$PortalRuntimeRoot = 'D:\ENTTI_Form_Runtime',
    [string]$TaskName = 'ENTTI_Release_Receiver',
    [int]$IntervalMinutes = 5,
    [int]$SyncGraceMinutes = 45,
    [int]$MaxNotifyAgeHours = 24,
    [switch]$QueueMode,
    [switch]$SkipTask,
    [switch]$RunAsSystem,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. "$PSScriptRoot/Handoff-Common.ps1"

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
$isAdmin = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

$InstallRoot = [IO.Path]::GetFullPath($InstallRoot).TrimEnd('\')
$opsDir = Join-Path $InstallRoot 'ops'
$keysDir = Join-Path $InstallRoot 'keys'
$stateDir = Join-Path $InstallRoot 'state'
$inboxDir = Join-Path $InstallRoot 'Inbox'
$logsDir = Join-Path $InstallRoot 'logs'
$configPath = Join-Path $InstallRoot 'receiver.json'
$installedKey = Join-Path $keysDir 'signing.key'

if (-not $isAdmin -and -not $SkipTask) {
    throw '安装接收器需要管理员权限（注册计划任务）。请以管理员身份重新打开 PowerShell。'
}
if (-not (Test-Path -LiteralPath $SyncRoot -PathType Container)) {
    throw "同步目录不存在：$SyncRoot。请先在坚果云中同步 ENTti 发布目录。"
}
$SyncRoot = (Resolve-Path -LiteralPath $SyncRoot).Path

foreach ($dir in @($InstallRoot, $opsDir, $keysDir, $stateDir, $inboxDir, $logsDir)) {
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
}

Write-Host "=== 安装 ENT-TI 自动发布接收器 ===" -ForegroundColor Cyan
Write-Host "安装目录：$InstallRoot"
Write-Host "同步目录：$SyncRoot"

# --- 1. 脚本 ---
$scripts = @('Handoff-Common.ps1', 'Receive-Release.ps1', 'Invoke-Harness.ps1', 'Upgrade-App.ps1', 'Upgrade-Portal.ps1')
foreach ($script in $scripts) {
    $source = Join-Path $PSScriptRoot $script
    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw "缺少发布脚本：$source" }
    Copy-Item -LiteralPath $source -Destination (Join-Path $opsDir $script) -Force
}
Write-Host "已部署 $($scripts.Count) 个脚本到 $opsDir"

# --- 2. 密钥 ---
if ($KeyHex) {
    $KeyHex = $KeyHex.Trim()
    if ($KeyHex -notmatch '^[0-9a-fA-F]{64}$') { throw '密钥必须是 64 位十六进制字符串（Publish-Release.ps1 -InitKey 输出）。' }
    Write-TextAtomic $installedKey ($KeyHex.ToLowerInvariant() + "`n")
    Write-Host '已录入签名密钥。' -ForegroundColor Green
}
elseif ($KeyFile) {
    if (-not (Test-Path -LiteralPath $KeyFile -PathType Leaf)) { throw "密钥文件不存在：$KeyFile" }
    $keyText = (Read-TextUtf8 $KeyFile).Trim()
    if ($keyText -notmatch '^[0-9a-fA-F]{64}$') { throw "密钥文件格式不正确：$KeyFile" }
    Write-TextAtomic $installedKey ($keyText.ToLowerInvariant() + "`n")
    Write-Host '已录入签名密钥。' -ForegroundColor Green
}
elseif (-not (Test-Path -LiteralPath $installedKey -PathType Leaf)) {
    throw '缺少签名密钥。请传入 -KeyHex（开发机 Publish-Release.ps1 -InitKey 输出的 64 位密钥）。'
}

# 密钥目录只允许本机管理员、SYSTEM 与运行账户读取。
if ($isAdmin) {
    $userSid = $identity.User.Value
    & icacls $keysDir /inheritance:r /grant:r "*${userSid}:(OI)(CI)F" '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Warning "未能收紧密钥目录权限：$keysDir，请人工确认。" }
}
Read-HandoffKey $installedKey | Out-Null

# --- 3. 配置 ---
$config = [ordered]@{
    sync_root            = $SyncRoot
    key_file             = $installedKey
    state                = $stateDir
    inbox                = $inboxDir
    logs                 = $logsDir
    sync_grace_minutes   = $SyncGraceMinutes
    max_notify_age_hours = $MaxNotifyAgeHours
    notify               = if ($QueueMode) {
        [ordered]@{ mode = 'queue' }
    }
    else {
        [ordered]@{
            mode    = 'command'
            command = @('powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $opsDir 'Invoke-Harness.ps1'))
        }
    }
    app                  = [ordered]@{ health_url = $AppHealthUrl }
    portal               = [ordered]@{
        health_url     = $PortalHealthUrl
        runtime_root   = $PortalRuntimeRoot
        upgrade_script = (Join-Path $opsDir 'Upgrade-Portal.ps1')
    }
}
if ((Test-Path -LiteralPath $configPath -PathType Leaf) -and -not $Force) {
    $existing = ConvertFrom-Json -InputObject (Read-TextUtf8 $configPath)
    Write-Host "配置已存在，保留原有设置：$configPath" -ForegroundColor Yellow
    Write-Host "（如需按当前参数重建，请加 -Force）"
    if ([string]$existing.sync_root -ne $SyncRoot) {
        Write-Warning "注意：现有 sync_root 为 $($existing.sync_root)，与本次传入的 $SyncRoot 不同。"
    }
}
else {
    Write-JsonAtomic $configPath $config
    Write-Host "已写入配置：$configPath"
}

# --- 4. 定时任务 ---
if ($SkipTask) {
    Write-Host '已跳过计划任务注册（-SkipTask）。' -ForegroundColor Yellow
}
else {
    $receiver = Join-Path $opsDir 'Receive-Release.ps1'
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' `
        -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$receiver`" -Config `"$configPath`"" `
        -WorkingDirectory $InstallRoot

    $startAt = (Get-Date).AddMinutes(2)
    try {
        $trigger = New-ScheduledTaskTrigger -Once -At $startAt -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes)
    }
    catch {
        $trigger = New-ScheduledTaskTrigger -Once -At $startAt `
            -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes) `
            -RepetitionDuration (New-TimeSpan -Days 3650)
    }

    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 2)

    if ($RunAsSystem) {
        $taskPrincipal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
    }
    else {
        $taskPrincipal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType S4U -RunLevel Highest
    }

    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    }
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
        -Settings $settings -Principal $taskPrincipal `
        -Description 'ENT-TI 自动发布接收器：每几分钟检查坚果云发布目录，在维护窗口内执行升级。' | Out-Null

    Write-Host "已注册计划任务：$TaskName（每 $IntervalMinutes 分钟，最高权限）" -ForegroundColor Green
    if (-not $RunAsSystem) {
        Write-Host "运行账户：$env:USERDOMAIN\$env:USERNAME（S4U，无密码）。若运行账户访问不到 Docker，请改用 -RunAsSystem 重新安装。"
    }
}

Write-Host ''
Write-Host '安装完成。建议按顺序验证：' -ForegroundColor Cyan
Write-Host "  1. 演练：powershell -ExecutionPolicy Bypass -File `"$opsDir\Receive-Release.ps1`" -Config `"$configPath`" -DryRun"
Write-Host "  2. 首次真实发布前，先让开发机执行 Publish-Release.ps1，再运行一次上面的命令（不加 -DryRun）"
Write-Host "  3. 观察日志：$logsDir\receiver.log"
Write-Host "  4. 手动触发计划任务：Start-ScheduledTask -TaskName $TaskName"
