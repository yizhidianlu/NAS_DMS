# ENT-TI 外网填写站升级：校验包 → 停止监督进程 → SQLite 一致性备份 → 解包 → 原子切换 current.json → 启动 → 健康检查 → 失败回退。
# 按 portal/AGENT-HANDOFF.md 的生产切换步骤实现，必须管理员身份运行。
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File Upgrade-Portal.ps1 `
#     -PackageZip D:\ENTTI_Handoff\Inbox\<id>\entti-forms-v0.1.13.zip -Version 0.1.13

param(
    [Parameter(Mandatory = $true)][string]$PackageZip,
    [Parameter(Mandatory = $true)][string]$Version,
    [string]$RuntimeRoot = 'D:\ENTTI_Form_Runtime',
    [string]$TaskName = 'ENTTI_Forms_Supervisor',
    [string]$LocalHealthUrl = 'http://127.0.0.1:18087/portal-api/health',
    [string]$PublicHealthUrl = 'https://eentdms.team/portal-api/health',
    [string]$BackupDir,
    [int]$TimeoutSeconds = 180,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. "$PSScriptRoot/Handoff-Common.ps1"

$Version = $Version.Trim().TrimStart('v')
if ($Version -notmatch '^\d+\.\d+\.\d+$') { throw "版本号格式不正确：$Version" }
if (-not (Test-Path -LiteralPath $PackageZip -PathType Leaf)) { throw "升级包不存在：$PackageZip" }
$PackageZip = (Resolve-Path -LiteralPath $PackageZip).Path
$RuntimeRoot = [IO.Path]::GetFullPath($RuntimeRoot).TrimEnd('\')

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw '升级外网填写站需要管理员权限（启动 SYSTEM 计划任务）。请在管理员 PowerShell 中重新执行。'
}

$currentPath = Join-Path $RuntimeRoot 'current.json'
$sharedDir = Join-Path $RuntimeRoot 'shared'
$releasesDir = Join-Path $RuntimeRoot 'releases'
$pythonExe = Join-Path $RuntimeRoot 'python\python.exe'
$venvDir = Join-Path $RuntimeRoot 'venv\Lib\site-packages'
$stopRequest = Join-Path $sharedDir 'stop.request'
$statusPath = Join-Path $sharedDir 'runtime-status.json'
$configPath = Join-Path $sharedDir 'portal.json'
$releaseName = "entti-forms-v$Version"
$targetRelease = Join-Path $releasesDir $releaseName

foreach ($required in @($currentPath, $configPath, $pythonExe, $releasesDir)) {
    if (-not (Test-Path -LiteralPath $required)) { throw "运行目录不完整，缺少：$required" }
}

$current = ConvertFrom-Json -InputObject (Read-TextUtf8 $currentPath)
$oldReleaseName = [string]$current.release
$oldReleaseDir = Join-Path $releasesDir $oldReleaseName
if (-not (Test-Path -LiteralPath $oldReleaseDir -PathType Container)) {
    throw "current.json 指向的版本目录不存在：$oldReleaseDir"
}

Write-Host "=== ENT-TI 外网填写站升级 $oldReleaseName -> $releaseName ===" -ForegroundColor Cyan
Write-Host "运行目录：$RuntimeRoot"

# --- 1. 校验升级包 ---
$work = Join-Path $env:TEMP ('entti-portal-upgrade-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work -Force | Out-Null
$stopped = $false
$switched = $false
try {
    [IO.Compression.ZipFile]::ExtractToDirectory($PackageZip, $work)
    # 顶层目录名随打包脚本而定（entti-forms-v<版本> / entti-forms-win-v<版本>），按 SHA256SUMS.txt 定位。
    $packageRoot = Join-Path $work $releaseName
    if (-not (Test-Path -LiteralPath (Join-Path $packageRoot 'SHA256SUMS.txt') -PathType Leaf)) {
        $candidates = @(Get-ChildItem -LiteralPath $work -Directory -Force |
                Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'SHA256SUMS.txt') -PathType Leaf })
        if ($candidates.Count -eq 1) { $packageRoot = $candidates[0].FullName }
        else { throw "升级包结构异常：未找到唯一的顶层目录（含 SHA256SUMS.txt）：$PackageZip" }
    }

    $sumsPath = Join-Path $packageRoot 'SHA256SUMS.txt'
    if (-not (Test-Path -LiteralPath $sumsPath -PathType Leaf)) { throw '升级包缺少 SHA256SUMS.txt。' }
    foreach ($line in ((Read-TextUtf8 $sumsPath) -split "`n")) {
        $line = $line.TrimEnd("`r")
        if ([string]::IsNullOrWhiteSpace($line)) { continue }
        if ($line -notmatch '^([0-9a-f]{64})  (.+)$') { throw "校验清单格式不正确：$line" }
        $expected = $Matches[1]
        $relative = $Matches[2]
        $filePath = Resolve-ChildPath $packageRoot $relative
        if (-not (Test-Path -LiteralPath $filePath -PathType Leaf)) { throw "升级包缺少文件：$relative" }
        if (-not (Test-HexEqual (Get-Sha256Hex $filePath) $expected)) { throw "升级包文件校验失败：$relative" }
    }

    $schemaPath = Join-Path $packageRoot 'form-schema\form_v9.16.json'
    if (-not (Test-Path -LiteralPath $schemaPath -PathType Leaf)) { throw '升级包缺少表单定义。' }
    $formVersion = [string](ConvertFrom-Json -InputObject (Read-TextUtf8 $schemaPath)).version
    Write-Host "目标表单版本：$formVersion"

    if ($oldReleaseName -eq $releaseName) {
        Write-Host '目标版本已是当前版本，无需切换。' -ForegroundColor Green
        Write-Host 'RESULT: success'
        Write-Host "VERSION: $Version"
        Write-Host "FORM_VERSION: $formVersion"
        return
    }

    $localHealth = Get-Health $LocalHealthUrl
    if ($null -eq $localHealth) { throw "外网填写站本机健康接口无响应：$LocalHealthUrl" }
    Write-Host "当前表单版本：$(Get-HealthValue $localHealth 'form_version')"

    if (Test-Path -LiteralPath $stopRequest) { throw "已存在维护标记 $stopRequest，可能有其他切换正在进行，取消本次升级。" }
    if (Test-Path -LiteralPath $targetRelease) {
        throw "目标版本目录已存在：$targetRelease。请先确认来源后人工处理，脚本不覆盖。"
    }

    $backupPath = if ($BackupDir) { [IO.Path]::GetFullPath($BackupDir) }
    else { Join-Path $RuntimeRoot ('backups\portal-before-' + (Get-Date).ToString('yyyyMMdd-HHmmss') + '.sqlite3') }
    if (Test-Path -LiteralPath $backupPath) { throw "备份文件已存在，拒绝覆盖：$backupPath" }

    if ($DryRun) {
        Write-Host '演练模式：将执行以下步骤，未做任何改动。' -ForegroundColor Yellow
        Write-Host "  1. 写入维护标记并等待监督进程退出"
        Write-Host "  2. 备份数据库到 $backupPath"
        Write-Host "  3. 解包到 $targetRelease"
        Write-Host "  4. 原子切换 current.json 并启动 $TaskName"
        Write-Host "  5. 等待本机/公网健康检查 form_version=$formVersion"
        Write-Host 'RESULT: dry-run'
        return
    }

    # --- 2. 停止监督进程 ---
    Write-Host '停止外网填写站监督进程……'
    Write-TextAtomic $stopRequest ("stop requested by ENT-TI upgrade " + (Get-Date).ToString('o') + "`n")
    $stopped = $true

    $supervisorPid = $null
    if (Test-Path -LiteralPath $statusPath -PathType Leaf) {
        try {
            $runtimeStatus = ConvertFrom-Json -InputObject (Read-TextUtf8 $statusPath)
            if ($runtimeStatus.PSObject.Properties.Name -contains 'supervisor_pid') { $supervisorPid = [int]$runtimeStatus.supervisor_pid }
        }
        catch { }
    }

    $deadline = (Get-Date).AddSeconds(120)
    $exited = $false
    while ((Get-Date) -lt $deadline) {
        $alive = $false
        if ($supervisorPid) {
            $alive = $null -ne (Get-Process -Id $supervisorPid -ErrorAction SilentlyContinue)
        }
        else {
            $alive = @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
                    Where-Object { $_.CommandLine -like '*supervisor.py*' -and $_.CommandLine -like "*$RuntimeRoot*" }).Count -gt 0
        }
        if (-not $alive) { $exited = $true; break }
        Start-Sleep -Seconds 2
    }
    if (-not $exited) {
        Remove-Item -LiteralPath $stopRequest -Force -ErrorAction SilentlyContinue
        throw '监督进程未在 120 秒内退出，已移除维护标记，升级取消。'
    }
    Write-Host '监督进程已退出。'

    # --- 3. 一致性备份 ---
    Write-Host "备份数据库到：$backupPath"
    $backupParent = Split-Path -Parent $backupPath
    if (-not (Test-Path -LiteralPath $backupParent)) { New-Item -ItemType Directory -Path $backupParent -Force | Out-Null }
    $previousPythonPath = $env:PYTHONPATH
    $env:PYTHONPATH = "$venvDir;$oldReleaseDir\backend;$oldReleaseDir"
    try {
        Push-Location $oldReleaseDir
        & $pythonExe -s -m portal.run --config $configPath --backup $backupPath
        $backupExit = $LASTEXITCODE
    }
    finally {
        Pop-Location
        $env:PYTHONPATH = $previousPythonPath
    }
    if ($backupExit -ne 0 -or -not (Test-Path -LiteralPath $backupPath -PathType Leaf)) {
        throw "SQLite 备份失败（退出码 $backupExit），已停止，未切换版本。"
    }
    Write-Host ("备份完成：{0:N0} bytes" -f (Get-Item -LiteralPath $backupPath).Length)

    # --- 4. 解包并切换到新版本 ---
    New-Item -ItemType Directory -Path $releasesDir -Force | Out-Null
    Move-Item -LiteralPath $packageRoot -Destination $targetRelease
    Write-Host "已解包到：$targetRelease"

    Write-TextAtomic $currentPath ((ConvertTo-Json -InputObject ([ordered]@{ release = $releaseName }) -Depth 3) + "`n")
    $switched = $true
    Remove-Item -LiteralPath $stopRequest -Force -ErrorAction SilentlyContinue
    Start-ScheduledTask -TaskName $TaskName
    Write-Host "已启动计划任务：$TaskName"

    # --- 5. 验收 ---
    $verified = $null
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        $health = Get-Health $LocalHealthUrl
        if ($null -ne $health -and (Get-HealthValue $health 'form_version') -eq $formVersion) { $verified = $health; break }
        Start-Sleep -Seconds 3
    }
    if ($null -eq $verified) { throw "本机健康检查未在 $TimeoutSeconds 秒内返回 form_version=$formVersion。" }

    $publicHealth = Get-Health $PublicHealthUrl
    if ($null -ne $publicHealth -and (Get-HealthValue $publicHealth 'form_version') -eq $formVersion) {
        Write-Host '公网健康检查通过。' -ForegroundColor Green
    }
    else {
        Write-Warning "公网健康检查暂未确认（$PublicHealthUrl），请稍后在浏览器核对。"
    }

    Write-Host 'RESULT: success'
    Write-Host "VERSION: $Version"
    Write-Host "FORM_VERSION: $formVersion"
    Write-Host "PREVIOUS: $oldReleaseName"
    Write-Host "BACKUP: $backupPath"
}
catch {
    $message = $_.Exception.Message
    Write-Host "升级失败：$message" -ForegroundColor Red
    if ($switched) {
        try {
            Write-TextAtomic $currentPath ((ConvertTo-Json -InputObject ([ordered]@{ release = $oldReleaseName }) -Depth 3) + "`n")
            Remove-Item -LiteralPath $stopRequest -Force -ErrorAction SilentlyContinue
            Start-ScheduledTask -TaskName $TaskName
            Write-Host "已回退到 $oldReleaseName 并重启监督任务。" -ForegroundColor Yellow
        }
        catch {
            Write-Host "自动回退未完成，请人工处理：$($_.Exception.Message)" -ForegroundColor Red
        }
    }
    elseif ($stopped) {
        Remove-Item -LiteralPath $stopRequest -Force -ErrorAction SilentlyContinue
        try { Start-ScheduledTask -TaskName $TaskName } catch { }
        Write-Host '已移除维护标记并尝试恢复原服务。' -ForegroundColor Yellow
    }
    Write-Host 'RESULT: failed'
    exit 1
}
finally {
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
