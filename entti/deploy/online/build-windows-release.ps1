# 生成 Windows 应用升级包 entti-win-vX.Y.Z.zip。
# 在仓库的 entti/ 目录或任意位置执行：
#   powershell -ExecutionPolicy Bypass -File deploy\online\build-windows-release.ps1 -Version 0.1.41
#
# 默认复用 deploy\build_release.ps1 已导出的镜像：
#   release\entti-v<版本>\entti-api-<版本>.tar.gz
#   release\entti-v<版本>\entti-web-<版本>.tar.gz

param(
    [ValidatePattern('^\d+\.\d+\.\d+$')]
    [string]$Version = "0.1.41",
    [string]$ImageDir,
    [string]$OutDir,
    [string]$Notes = "",
    [string]$FormVersion,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. "$PSScriptRoot/Handoff-Common.ps1"

$enttiRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not $OutDir) { $OutDir = Join-Path $enttiRoot 'release' }
if (-not $ImageDir) { $ImageDir = Join-Path $OutDir "entti-v$Version" }

$apiImage = Join-Path $ImageDir "entti-api-$Version.tar.gz"
$webImage = Join-Path $ImageDir "entti-web-$Version.tar.gz"
foreach ($image in @($apiImage, $webImage)) {
    if (-not (Test-Path -LiteralPath $image -PathType Leaf)) {
        throw "缺少镜像文件：$image。请先运行 deploy\build_release.ps1 -Version $Version 导出镜像。"
    }
}

if (-not $FormVersion) {
    $schemaPath = Join-Path $enttiRoot 'form-schema\form_v9.16.json'
    if (-not (Test-Path -LiteralPath $schemaPath -PathType Leaf)) {
        throw "找不到表单定义：$schemaPath"
    }
    $FormVersion = (ConvertFrom-Json -InputObject (Read-TextUtf8 $schemaPath)).version
}
if ($FormVersion -notmatch '^9\.16-r\d+$') {
    throw "表单版本不符合预期格式：$FormVersion"
}

$stageName = "entti-win-v$Version"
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

$imagesDir = Join-Path $stage 'images'
$opsDir = Join-Path $stage 'ops'
New-Item -ItemType Directory -Path $imagesDir -Force | Out-Null
New-Item -ItemType Directory -Path $opsDir -Force | Out-Null

Write-Host "=== 组装 $stageName ===" -ForegroundColor Cyan
Copy-Item -LiteralPath $apiImage -Destination (Join-Path $imagesDir (Split-Path -Leaf $apiImage))
Copy-Item -LiteralPath $webImage -Destination (Join-Path $imagesDir (Split-Path -Leaf $webImage))
foreach ($script in @('Upgrade-App.ps1', 'Handoff-Common.ps1')) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $script) -Destination (Join-Path $opsDir $script)
}

$packageManifest = [ordered]@{
    format       = 'entti-win-package/1'
    kind         = 'app'
    version      = $Version
    form_version = $FormVersion
    notes        = $Notes
    created_at   = (Get-Date).ToString('o')
}
Write-JsonAtomic (Join-Path $stage 'release.json') $packageManifest

$upgradeNotes = @(
    "# ENT-TI Windows 应用升级包 v$Version",
    '',
    '包内包含 `entti-api` 与 `entti-web` 两个 linux/amd64 镜像，以及确定性升级脚本。',
    '',
    '## 执行方式',
    '',
    '```powershell',
    "powershell -NoProfile -ExecutionPolicy Bypass -File .\ops\Upgrade-App.ps1 ``",
    "  -PackageZip <本包绝对路径> -Version $Version",
    '```',
    '',
    "目标表单版本：$FormVersion。",
    '',
    '脚本会依次执行：校验包 → 停止容器 → 备份数据库与编排 → 导入镜像 → 切换标签 → 启动 →',
    '健康检查（版本与表单版本）→ 失败自动回滚。升级期间请勿录入。',
    ''
) -join "`n"
Write-TextAtomic (Join-Path $stage 'UPGRADE.md') $upgradeNotes

# SHA256SUMS：LF + 无 BOM，与既有发布包保持一致。
$lines = Get-ChildItem -LiteralPath $stage -Recurse -File | Sort-Object FullName | ForEach-Object {
    $relative = $_.FullName.Substring($stage.Length + 1).Replace('\', '/')
    "$(Get-Sha256Hex $_.FullName)  $relative"
}
Write-TextAtomic (Join-Path $stage 'SHA256SUMS.txt') (($lines -join "`n") + "`n")

Write-Host "=== 压缩 $stageName.zip ===" -ForegroundColor Cyan
# 条目使用正斜杠并保留顶层版本目录（entti-win-v<版本>/）。
New-ZipFromDirectory $stage $zipPath -IncludeBaseDirectory

$zipHash = Get-Sha256Hex $zipPath
$zipSize = (Get-Item -LiteralPath $zipPath).Length
Write-TextAtomic "$zipPath.sha256" ("$zipHash  $(Split-Path -Leaf $zipPath)`n")

Write-Host ''
Write-Host "发布包: $zipPath" -ForegroundColor Green
Write-Host ("大小:   {0:N1} MB" -f ($zipSize / 1MB))
Write-Host "SHA-256: $zipHash"
Write-Host "表单版本: $FormVersion"
