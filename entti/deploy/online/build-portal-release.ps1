# 生成 Windows 外网填写站升级包 entti-forms-win-vX.Y.Z.zip。
# 输入是已经验收过的外网填写站包（旧格式 entti-forms-vX.Y.Z.zip）或其解包目录，
# 输出在原包结构上补 release.json、ops\ 与 SHA256SUMS.txt，供自动发布通道使用。
#
#   powershell -ExecutionPolicy Bypass -File deploy\online\build-portal-release.ps1 `
#     -Version 0.1.13 -Source release\entti-forms-v0.1.13.zip
#
# 旧包必须已经包含 backend\、frontend\dist-portal\、form-schema\form_v9.16.json、portal\。

param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^\d+\.\d+\.\d+$')]
    [string]$Version,
    [Parameter(Mandatory = $true)]
    [string]$Source,
    [string]$OutDir,
    [string]$Notes = "",
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. "$PSScriptRoot/Handoff-Common.ps1"

Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

$enttiRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not $OutDir) { $OutDir = Join-Path $enttiRoot 'release' }
if (-not (Test-Path -LiteralPath $OutDir -PathType Container)) {
    New-Item -ItemType Directory -Path $OutDir -Force | Out-Null
}

if (-not (Test-Path -LiteralPath $Source)) { throw "源包不存在：$Source" }
$Source = (Resolve-Path -LiteralPath $Source).Path

$stageName = "entti-forms-win-v$Version"
$stage = Join-Path $OutDir $stageName
$zipPath = Join-Path $OutDir "$stageName.zip"
if (Test-Path -LiteralPath $stage) {
    if (-not $Force) { throw "打包目录已存在，拒绝覆盖：$stage（需要重建请加 -Force）" }
    Remove-Item -LiteralPath $stage -Recurse -Force
}
if (Test-Path -LiteralPath $zipPath) {
    if (-not $Force) { throw "发布包已存在，拒绝覆盖：$zipPath（需要重建请加 -Force）" }
    Remove-Item -LiteralPath $zipPath -Force
}

# --- 1. 取源目录 ---
$work = Join-Path $env:TEMP ('entti-portal-build-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work -Force | Out-Null
try {
    if (Test-Path -LiteralPath $Source -PathType Leaf) {
        [IO.Compression.ZipFile]::ExtractToDirectory($Source, $work)
        $candidates = @(Get-ChildItem -LiteralPath $work -Directory |
                Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'portal\run.py') })
        if ($candidates.Count -eq 1) { $sourceRoot = $candidates[0].FullName }
        elseif (Test-Path -LiteralPath (Join-Path $work 'portal\run.py')) { $sourceRoot = $work }
        else { throw "源包结构异常：未找到唯一的外网填写站目录（含 portal\run.py）：$Source" }
    }
    else {
        # 目录可以是包根，也可以是包含版本目录的上一级。
        if (Test-Path -LiteralPath (Join-Path $Source 'portal\run.py') -PathType Leaf) { $sourceRoot = $Source }
        else {
            $candidates = @(Get-ChildItem -LiteralPath $Source -Directory |
                    Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'portal\run.py') -PathType Leaf })
            if ($candidates.Count -eq 1) { $sourceRoot = $candidates[0].FullName }
            else { throw "源目录结构异常：未找到唯一的外网填写站目录（含 portal\run.py）：$Source" }
        }
    }

    foreach ($required in @('portal\run.py', 'portal\supervisor.py', 'backend\app', 'frontend\dist-portal\portal.html', 'form-schema\form_v9.16.json')) {
        if (-not (Test-Path -LiteralPath (Join-Path $sourceRoot $required))) {
            throw "源包缺少必需路径：$required（$sourceRoot）"
        }
    }

    $formVersion = [string](ConvertFrom-Json -InputObject (Read-TextUtf8 (Join-Path $sourceRoot 'form-schema\form_v9.16.json'))).version
    if ($formVersion -notmatch '^9\.16-r\d+$') { throw "表单版本不符合预期格式：$formVersion" }

    # --- 2. 组装暂存目录 ---
    Write-Host "=== 组装 $stageName ===" -ForegroundColor Cyan
    New-Item -ItemType Directory -Path $stage -Force | Out-Null
    Copy-Item -Path (Join-Path $sourceRoot '*') -Destination $stage -Recurse -Force
    foreach ($stale in @('release.json', 'SHA256SUMS.txt', 'ops')) {
        $path = Join-Path $stage $stale
        if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Recurse -Force }
    }
    Get-ChildItem -LiteralPath $stage -Recurse -Directory -Force |
        Where-Object { $_.Name -eq '__pycache__' } |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force }
    Get-ChildItem -LiteralPath $stage -Recurse -File -Force -Filter '*.pyc' |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force }

    $opsDir = Join-Path $stage 'ops'
    New-Item -ItemType Directory -Path $opsDir -Force | Out-Null
    foreach ($script in @('Upgrade-Portal.ps1', 'Handoff-Common.ps1')) {
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot $script) -Destination (Join-Path $opsDir $script)
    }

    # --- 3. 清单；发布通道据此识别发布包 ---
    $packageManifest = [ordered]@{
        format       = 'entti-win-package/1'
        kind         = 'portal'
        version      = $Version
        form_version = $formVersion
        notes        = $Notes
        created_at   = (Get-Date).ToString('o')
    }
    Write-JsonAtomic (Join-Path $stage 'release.json') $packageManifest

    $upgradeNotes = @(
        "# ENT-TI 外网填写站升级包 v$Version",
        '',
        '包内包含后端、前端 dist、表单定义与运行目录，以及确定性升级脚本。',
        '',
        '## 执行方式（管理员 PowerShell）',
        '',
        '```powershell',
        "powershell -NoProfile -ExecutionPolicy Bypass -File .\ops\Upgrade-Portal.ps1 ``",
        "  -PackageZip <本包绝对路径> -Version $Version",
        '```',
        '',
        "目标表单版本：$formVersion。",
        '',
        '脚本会依次执行：校验包 → 停止监督进程 → SQLite 一致性备份 → 解包 → 原子切换 current.json →',
        '启动监督任务 → 本机与公网健康检查 → 失败自动回退。升级期间外网填写站不可用。',
        ''
    ) -join "`n"
    Write-TextAtomic (Join-Path $stage 'UPGRADE.md') $upgradeNotes

    # SHA256SUMS 覆盖除自身以外的全部文件，Upgrade-Portal.ps1 逐条核对。
    $lines = Get-ChildItem -LiteralPath $stage -Recurse -File -Force | Sort-Object FullName | ForEach-Object {
        $relative = $_.FullName.Substring($stage.Length + 1).Replace('\', '/')
        "$(Get-Sha256Hex $_.FullName)  $relative"
    }
    Write-TextAtomic (Join-Path $stage 'SHA256SUMS.txt') (($lines -join "`n") + "`n")

    Write-Host "=== 压缩 $stageName.zip ===" -ForegroundColor Cyan
    New-ZipFromDirectory $stage $zipPath -IncludeBaseDirectory

    $zipHash = Get-Sha256Hex $zipPath
    $zipSize = (Get-Item -LiteralPath $zipPath).Length
    Write-TextAtomic "$zipPath.sha256" ("$zipHash  $(Split-Path -Leaf $zipPath)`n")

    Write-Host ''
    Write-Host "发布包: $zipPath" -ForegroundColor Green
    Write-Host ("大小:   {0:N2} MB" -f ($zipSize / 1MB))
    Write-Host "SHA-256: $zipHash"
    Write-Host "表单版本: $formVersion"
}
finally {
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
