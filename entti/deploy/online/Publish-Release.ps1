# 开发机：把一个或多个已验证的发布包写入坚果云同步目录，并生成签名清单。
#
# 首次初始化密钥：
#   powershell -ExecutionPolicy Bypass -File Publish-Release.ps1 -InitKey -KeyFile "$env:USERPROFILE\.entti-release\signing.key"
#
# 日常发布：
#   powershell -ExecutionPolicy Bypass -File Publish-Release.ps1 `
#     -SyncRoot "C:\Users\jielu\Nutstore\2\我的坚果云\ENTTI-Release" `
#     -KeyFile "$env:USERPROFILE\.entti-release\signing.key" `
#     -AppPackage "..\release\entti-win-v0.1.41.zip" `
#     -PortalPackage "..\release\entti-forms-v0.1.13.zip" `
#     -Notes "十六、人为因素"

param(
    [string]$SyncRoot,
    [string]$KeyFile,
    [string]$AppPackage,
    [string]$PortalPackage,
    [string]$Notes = "",
    [string]$Id,
    [string]$WindowStart = "02:00",
    [string]$WindowEnd = "05:00",
    [switch]$InitKey,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. "$PSScriptRoot/Handoff-Common.ps1"

if (-not $KeyFile) {
    $KeyFile = Join-Path $env:USERPROFILE '.entti-release\signing.key'
}

if ($InitKey) {
    if (Test-Path -LiteralPath $KeyFile) {
        Write-Host "密钥已存在，未覆盖：$KeyFile" -ForegroundColor Yellow
    }
    else {
        $keyDir = Split-Path -Parent $KeyFile
        if (-not (Test-Path -LiteralPath $keyDir)) { New-Item -ItemType Directory -Path $keyDir -Force | Out-Null }
        Write-TextAtomic $KeyFile ((New-HandoffKey) + "`n")
        Write-Host "已生成签名密钥：$KeyFile" -ForegroundColor Green
    }
    $key = Read-HandoffKey $KeyFile
    Write-Host ''
    Write-Host '请把下面这行密钥一次性录入部署机（Install-Receiver.ps1 -KeyHex ...），不要放进坚果云或仓库：' -ForegroundColor Cyan
    Write-Host $key
    if (-not $AppPackage -and -not $PortalPackage) { return }
}

if (-not $SyncRoot) { throw '缺少 -SyncRoot（坚果云中的发布目录）。' }
if (-not $AppPackage -and -not $PortalPackage) { throw '至少需要 -AppPackage 或 -PortalPackage 之一。' }

function Get-PackageManifest([string]$ZipPath, [string]$ExpectedKind) {
    if (-not (Test-Path -LiteralPath $ZipPath -PathType Leaf)) { throw "发布包不存在：$ZipPath" }
    $entries = Find-ZipEntry $ZipPath '(^|[\\/])release\.json$'
    if ($entries.Count -ne 1) { throw "发布包内应恰好有一个 release.json：$ZipPath" }
    $text = Read-ZipText $ZipPath $entries[0].FullName
    $manifest = ConvertFrom-Json -InputObject $text
    if ($manifest.format -ne 'entti-win-package/1') { throw "未知的包格式：$($manifest.format)" }
    if ($manifest.kind -ne $ExpectedKind) { throw "包类型不符：期望 $ExpectedKind，实际 $($manifest.kind)" }
    foreach ($field in @('version', 'form_version')) {
        if ([string]::IsNullOrWhiteSpace([string]$manifest.$field)) { throw "包清单缺少字段 $field：$ZipPath" }
    }
    return $manifest
}

$key = Read-HandoffKey $KeyFile
$artifacts = New-Object 'System.Collections.Generic.List[object]'

$appManifest = $null
if ($AppPackage) {
    $AppPackage = (Resolve-Path -LiteralPath $AppPackage).Path
    $appManifest = Get-PackageManifest $AppPackage 'app'
    $artifacts.Add([ordered]@{
            kind         = 'app'
            version      = [string]$appManifest.version
            form_version = [string]$appManifest.form_version
            file         = (Split-Path -Leaf $AppPackage)
            bytes        = (Get-Item -LiteralPath $AppPackage).Length
            sha256       = (Get-Sha256Hex $AppPackage)
        })
}

if ($PortalPackage) {
    $PortalPackage = (Resolve-Path -LiteralPath $PortalPackage).Path
    $portalManifest = Get-PackageManifest $PortalPackage 'portal'
    $portalArtifact = [ordered]@{
        kind         = 'portal'
        version      = [string]$portalManifest.version
        form_version = [string]$portalManifest.form_version
        file         = (Split-Path -Leaf $PortalPackage)
        bytes        = (Get-Item -LiteralPath $PortalPackage).Length
        sha256       = (Get-Sha256Hex $PortalPackage)
    }
    if ($appManifest) {
        $portalArtifact.requires = [ordered]@{ app = [string]$appManifest.version }
    }
    $artifacts.Add($portalArtifact)
}

if (-not $Id) {
    $versionPart = ($artifacts | ForEach-Object { 'v' + $_.version }) -join '+'
    $Id = '{0}-{1}' -f (Get-Date).ToString('yyyyMMdd-HHmm'), $versionPart
}
if ($Id -notmatch '^[0-9A-Za-z._+-]+$') { throw "发布编号只能包含字母、数字、点、下划线、加号和横线：$Id" }

$release = [ordered]@{
    format     = 'entti-release/1'
    id         = $Id
    created_at = (Get-Date).ToString('o')
    window     = [ordered]@{ start = $WindowStart; end = $WindowEnd }
    artifacts  = $artifacts.ToArray()
    notes      = $Notes
}

$releaseDir = Join-Path $SyncRoot ('releases\' + $Id)
if (Test-Path -LiteralPath $releaseDir) {
    if (-not $Force) { throw "发布编号已存在：$Id（换一个编号，或确认后加 -Force 覆盖）" }
    Remove-Item -LiteralPath $releaseDir -Recurse -Force
}
New-Item -ItemType Directory -Path $releaseDir -Force | Out-Null

Write-Host "=== 写入同步目录：$releaseDir ===" -ForegroundColor Cyan

# 1. 先复制大文件并核对哈希，避免同步工具看到半个包。
foreach ($artifact in $artifacts) {
    $source = if ($artifact.kind -eq 'app') { $AppPackage } else { $PortalPackage }
    $target = Join-Path $releaseDir $artifact.file
    Copy-Item -LiteralPath $source -Destination $target
    $copied = Get-Sha256Hex $target
    if (-not (Test-HexEqual $copied $artifact.sha256)) {
        throw "复制后校验失败：$($artifact.file)"
    }
    Write-Host ("  {0}  {1:N1} MB  {2}" -f $artifact.file, ($artifact.bytes / 1MB), $artifact.sha256)
}

# 2. 清单与签名（签名覆盖 release.json 的原始字节）。
$releasePath = Join-Path $releaseDir 'release.json'
Write-JsonAtomic $releasePath $release
$signature = Get-HmacSha256Hex $key $releasePath
Write-TextAtomic (Join-Path $releaseDir 'release.json.sig') ($signature + "`n")

# 3. READY 标记必须最后写：接收端只处理带该标记的目录。
Write-TextAtomic (Join-Path $releaseDir 'READY') ($Id + "`n")

Write-Host ''
Write-Host "发布完成：$Id" -ForegroundColor Green
Write-Host "  应用：$(if ($appManifest) { 'v' + $appManifest.version + ' / ' + $appManifest.form_version } else { '无' })"
Write-Host "  外网：$(if ($PortalPackage) { 'v' + $portalManifest.version + ' / ' + $portalManifest.form_version } else { '无' })"
Write-Host "  窗口：$WindowStart - $WindowEnd"
Write-Host "  签名：$signature"
