# ENT-TI Windows 应用升级：校验包 → 停止写入 → 备份 → 导入镜像 → 切换标签 → 启动 → 健康检查 → 失败回滚。
#
# 由接收器生成的任务调用，也可手动执行：
#   powershell -NoProfile -ExecutionPolicy Bypass -File Upgrade-App.ps1 `
#     -PackageZip D:\ENTTI_Handoff\Inbox\<id>\entti-win-v0.1.41.zip -Version 0.1.41

param(
    [Parameter(Mandatory = $true)][string]$PackageZip,
    [Parameter(Mandatory = $true)][string]$Version,
    [string]$Root = 'D:\ENTTI_Server',
    [string]$BackupRoot,
    [string]$HealthUrl,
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
$Root = [IO.Path]::GetFullPath($Root).TrimEnd('\')

$migrationPath = Join-Path $Root 'migration.json'
$composePath = Join-Path $Root 'compose.yml'
$envPath = Join-Path $Root '.env.nas'
foreach ($required in @($migrationPath, $composePath, $envPath)) {
    if (-not (Test-Path -LiteralPath $required -PathType Leaf)) { throw "安装目录不完整，缺少：$required" }
}

$migration = ConvertFrom-Json -InputObject (Read-TextUtf8 $migrationPath)
if ($migration.status -ne 'verified-local') { throw "该实例状态为 $($migration.status)，未通过验证，拒绝升级。" }
if ([string]::IsNullOrWhiteSpace([string]$migration.project)) { throw 'migration.json 缺少项目名。' }

if (-not $HealthUrl) {
    $HealthUrl = "http://$($migration.bindIP):$($migration.port)/api/health"
}

$composeArgs = @(
    'compose', '--project-name', [string]$migration.project,
    '--project-directory', $Root,
    '--env-file', $envPath,
    '-f', $composePath
)

function Invoke-Compose([string[]]$Arguments) {
    & docker @composeArgs @Arguments
    if ($LASTEXITCODE -ne 0) { throw "docker compose $($Arguments -join ' ') 失败（退出码 $LASTEXITCODE）" }
}

Write-Host "=== ENT-TI 应用升级 v$($migration.version) -> v$Version ===" -ForegroundColor Cyan
Write-Host "安装目录：$Root"
Write-Host "健康接口：$HealthUrl"

# --- 1. 校验升级包 ---
$work = Join-Path $env:TEMP ('entti-upgrade-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work -Force | Out-Null
$stopped = $false
$composeBackup = $null
$oldVersion = $null
try {
    [IO.Compression.ZipFile]::ExtractToDirectory($PackageZip, $work)
    $packageRoot = @(Get-ChildItem -LiteralPath $work -Directory)
    if ($packageRoot.Count -ne 1) { throw '升级包结构异常：顶层应只有一个版本目录。' }
    $packageRoot = $packageRoot[0].FullName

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

    $packageManifest = ConvertFrom-Json -InputObject (Read-TextUtf8 (Join-Path $packageRoot 'release.json'))
    if ($packageManifest.kind -ne 'app') { throw "包类型不是应用包：$($packageManifest.kind)" }
    if ([string]$packageManifest.version -ne $Version) { throw "包版本 $($packageManifest.version) 与目标 $Version 不一致。" }
    $formVersion = [string]$packageManifest.form_version

    $apiImage = Join-Path $packageRoot "images\entti-api-$Version.tar.gz"
    $webImage = Join-Path $packageRoot "images\entti-web-$Version.tar.gz"
    foreach ($image in @($apiImage, $webImage)) {
        if (-not (Test-Path -LiteralPath $image -PathType Leaf)) { throw "缺少镜像文件：$image" }
    }

    # --- 2. 升级前检查 ---
    & docker info --format '{{.OSType}}' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Docker Desktop 未运行或不可用。' }

    $health = Get-Health $HealthUrl
    if ($null -eq $health) { throw "服务未响应：$HealthUrl。请先确认 Docker Desktop 与 ENT-TI 容器正常。" }
    $oldVersion = [string](Get-HealthValue $health 'version')
    $oldForm = [string](Get-HealthValue $health 'form_version')
    Write-Host "当前版本：v$oldVersion / $oldForm"

    if ($oldVersion -eq $Version -and $oldForm -eq $formVersion) {
        Write-Host "目标版本已生效，无需升级。" -ForegroundColor Green
        Write-Host 'RESULT: success'
        Write-Host "VERSION: $Version"
        Write-Host "FORM_VERSION: $formVersion"
        return
    }

    $effectiveBackup = if ($BackupRoot) { [IO.Path]::GetFullPath($BackupRoot).TrimEnd('\') }
    else { Join-Path $Root ('backups\' + (Get-Date).ToString('yyyyMMdd-HHmmss') + "-pre-v$Version") }
    if (Test-Path -LiteralPath $effectiveBackup) { throw "备份目录已存在，拒绝覆盖：$effectiveBackup" }

    if ($DryRun) {
        Write-Host '演练模式：将执行以下步骤，未做任何改动。' -ForegroundColor Yellow
        Write-Host "  1. 停止项目 $($migration.project)"
        Write-Host "  2. 备份数据库与配置到 $effectiveBackup"
        Write-Host "  3. 导入 entti-api:$Version / entti-web:$Version"
        Write-Host "  4. 将 compose.yml 中两个镜像标签切换为 $Version"
        Write-Host "  5. 启动并等待 version=$Version form_version=$formVersion"
        Write-Host 'RESULT: dry-run'
        return
    }

    # --- 3. 停止写入并备份 ---
    Write-Host '停止容器……'
    Invoke-Compose @('stop')
    $stopped = $true

    New-Item -ItemType Directory -Path $effectiveBackup -Force | Out-Null
    $backupFiles = @()
    foreach ($name in @('entti.db', 'entti.db-wal', 'entti.db-shm')) {
        $source = Join-Path $Root "storage\data\$name"
        if (Test-Path -LiteralPath $source -PathType Leaf) {
            $target = Join-Path $effectiveBackup $name
            Copy-Item -LiteralPath $source -Destination $target
            $backupFiles += [ordered]@{ file = $name; bytes = (Get-Item $target).Length; sha256 = (Get-Sha256Hex $target) }
        }
    }
    foreach ($name in @('compose.yml', '.env.nas', 'migration.json')) {
        $source = Join-Path $Root $name
        $target = Join-Path $effectiveBackup $name
        Copy-Item -LiteralPath $source -Destination $target
        $backupFiles += [ordered]@{ file = $name; bytes = (Get-Item $target).Length; sha256 = (Get-Sha256Hex $target) }
    }
    Write-JsonAtomic (Join-Path $effectiveBackup 'backup-manifest.json') ([ordered]@{
            version      = $Version
            previous     = $oldVersion
            created_at   = (Get-Date).ToString('o')
            files        = $backupFiles
        })
    Write-Host "已备份到：$effectiveBackup"

    # --- 4. 导入镜像 ---
    Write-Host "导入 entti-api:$Version ……"
    Invoke-DockerChecked @('load', '--input', $apiImage)
    Write-Host "导入 entti-web:$Version ……"
    Invoke-DockerChecked @('load', '--input', $webImage)

    # --- 5. 切换 compose 标签 ---
    $composeText = Read-TextUtf8 $composePath
    $newCompose = Update-ComposeImageTags $composeText $Version
    $composeBackup = Join-Path $Root ("compose.yml.bak-v$oldVersion-" + (Get-Date).ToString('yyyyMMdd-HHmmss'))
    Copy-Item -LiteralPath $composePath -Destination $composeBackup
    Write-TextAtomic $composePath $newCompose

    # --- 6. 启动并验收 ---
    Write-Host '启动新版本……'
    Invoke-Compose @('up', '-d', '--pull', 'never')
    $verified = Wait-ServiceVersion $HealthUrl $Version $formVersion $TimeoutSeconds
    Write-Host ("健康检查通过：version={0} form_version={1}" -f (Get-HealthValue $verified 'version'), (Get-HealthValue $verified 'form_version')) -ForegroundColor Green

    # --- 7. 更新本机状态 ---
    $migration.version = $Version
    $migration | Add-Member -NotePropertyName updatedUtc -NotePropertyValue (Get-Date).ToString('o') -Force
    $migration | Add-Member -NotePropertyName previousVersion -NotePropertyValue $oldVersion -Force
    Write-JsonAtomic $migrationPath $migration

    Write-Host 'RESULT: success'
    Write-Host "VERSION: $Version"
    Write-Host "FORM_VERSION: $formVersion"
    Write-Host "BACKUP: $effectiveBackup"
}
catch {
    $message = $_.Exception.Message
    Write-Host "升级失败：$message" -ForegroundColor Red
    if ($stopped) {
        try {
            if ($composeBackup -and (Test-Path -LiteralPath $composeBackup -PathType Leaf)) {
                Copy-Item -LiteralPath $composeBackup -Destination $composePath -Force
                Write-Host '已恢复原 compose.yml。'
            }
            Invoke-Compose @('up', '-d', '--pull', 'never')
            if ($oldVersion) {
                $restored = Wait-ServiceVersionChangedFrom $HealthUrl $Version 120
                if ($null -ne $restored) {
                    Write-Host ("已回退到 v{0}。" -f (Get-HealthValue $restored 'version')) -ForegroundColor Yellow
                }
            }
        }
        catch {
            Write-Host "自动回退未完成，请人工处理：$($_.Exception.Message)" -ForegroundColor Red
        }
    }
    Write-Host 'RESULT: failed'
    exit 1
}
finally {
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
