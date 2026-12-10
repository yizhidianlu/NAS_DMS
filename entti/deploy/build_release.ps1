# 打发布包。在仓库根目录（entti/）执行：
#   powershell -ExecutionPolicy Bypass -File deploy\build_release.ps1 -Version 0.1.0
#
# 产物落在 release\entti-v<版本>\，可直接整目录拷到 U 盘或经 QuickConnect 上传。

param(
  [ValidatePattern('^\d+\.\d+\.\d+$')]
  [string]$Version = "0.1.41",
  [switch]$SkipBuild
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$outDir = Join-Path $root "release\entti-v$Version"
Write-Host "=== 输出目录: $outDir ===" -ForegroundColor Cyan
if (Test-Path -LiteralPath $outDir) { throw "输出目录已存在，拒绝覆盖已有发布包：$outDir" }
New-Item -ItemType Directory -Path $outDir -Force | Out-Null

# --- 1. 构建镜像 ---------------------------------------------------------
if (-not $SkipBuild) {
Write-Host "=== 构建 entti-api:$Version ===" -ForegroundColor Cyan
docker build --platform linux/amd64 -f backend/Dockerfile -t "entti-api:$Version" .
if ($LASTEXITCODE -ne 0) { throw "api 镜像构建失败" }

Write-Host "=== 构建 entti-web:$Version ===" -ForegroundColor Cyan
docker build --platform linux/amd64 -f frontend/Dockerfile -t "entti-web:$Version" .
if ($LASTEXITCODE -ne 0) { throw "web 镜像构建失败" }
}
foreach ($img in @("api", "web")) {
  $imagePlatform = docker image inspect "entti-${img}:$Version" --format '{{.Os}}/{{.Architecture}}'
  if ($LASTEXITCODE -ne 0 -or $imagePlatform -ne 'linux/amd64') { throw "镜像缺失或平台不符合 NAS：entti-${img}:$Version" }
}

# --- 2. 导出镜像 ---------------------------------------------------------
# 用 -o 写文件，不要走管道：PowerShell 的管道会破坏二进制流
foreach ($img in @("api", "web")) {
  [string]$tarPath = Join-Path $outDir ("entti-" + $img + "-" + $Version + ".tar")
  Write-Host "=== 导出 entti-$img -> $(Split-Path -Leaf $tarPath) ===" -ForegroundColor Cyan
  docker save --platform linux/amd64 "entti-${img}:$Version" -o $tarPath
  if ($LASTEXITCODE -ne 0) { throw "entti-$img 导出失败" }

  # gzip。变量显式拼接并校验非空——曾经在这里踩过一次空路径的坑，
  # 与其猜插值行为，不如加一道断言，出错时能立刻看出是哪个变量空了。
  [string]$gzPath = $tarPath + ".gz"
  if ([string]::IsNullOrWhiteSpace($tarPath)) { throw "内部错误：tar 路径为空" }
  if ([string]::IsNullOrWhiteSpace($gzPath))  { throw "内部错误：gz 路径为空" }

  $src = $null; $dst = $null; $zip = $null
  try {
    $src = [System.IO.File]::OpenRead($tarPath)
    $dst = [System.IO.File]::Create($gzPath)
    $zip = New-Object System.IO.Compression.GZipStream($dst, [System.IO.Compression.CompressionLevel]::Optimal)
    $src.CopyTo($zip)
  } finally {
    if ($zip) { $zip.Dispose() }
    if ($dst) { $dst.Dispose() }
    if ($src) { $src.Dispose() }
  }
  Remove-Item $tarPath
  $mb = [math]::Round((Get-Item $gzPath).Length / 1MB, 1)
  Write-Host "    $mb MB" -ForegroundColor DarkGray
}

# --- 3. 附带文件 ---------------------------------------------------------
Copy-Item "deploy\docker-compose.yml" $outDir
Copy-Item "deploy\.env.example"       $outDir
Copy-Item "deploy\DEPLOY.md"          $outDir
Copy-Item "deploy\PREOP-BASICS-UPGRADE.md" $outDir
Copy-Item "deploy\IMAGE-UPGRADE.md"   $outDir
if (Test-Path "deploy\DASHBOARD-UPGRADE.md") { Copy-Item "deploy\DASHBOARD-UPGRADE.md" $outDir }
if (Test-Path "deploy\TRACHEAL-RUPTURE-UPGRADE.md") { Copy-Item "deploy\TRACHEAL-RUPTURE-UPGRADE.md" $outDir }
if (Test-Path "deploy\SUBGLOTTIC-UPGRADE.md") { Copy-Item "deploy\SUBGLOTTIC-UPGRADE.md" $outDir }
if (Test-Path "deploy\AUTO-HANDOFF-UPGRADE.md") { Copy-Item "deploy\AUTO-HANDOFF-UPGRADE.md" $outDir }
if (Test-Path "deploy\PENDING-LIST-UPGRADE.md") { Copy-Item "deploy\PENDING-LIST-UPGRADE.md" $outDir }
if (Test-Path "deploy\PORTAL-UPGRADE.md") { Copy-Item "deploy\PORTAL-UPGRADE.md" $outDir }
if (Test-Path "deploy\IDENTIFIER-UPGRADE.md") {
  Copy-Item "deploy\IDENTIFIER-UPGRADE.md" $outDir
}
if (Test-Path "deploy\SELECTION-UPGRADE.md") {
  Copy-Item "deploy\SELECTION-UPGRADE.md" $outDir
}
if (Test-Path "deploy\VALIDATION-v$Version.md") {
  Copy-Item "deploy\VALIDATION-v$Version.md" $outDir
}

# --- 4. 校验和 -----------------------------------------------------------
Write-Host "=== 生成校验和 ===" -ForegroundColor Cyan
$lines = Get-ChildItem $outDir -File | Where-Object { $_.Name -ne "SHA256SUMS.txt" } |
  Sort-Object Name | ForEach-Object {
    "$((Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower())  $($_.Name)"
  }
# 必须是 LF + 无 BOM：这个文件要在 NAS（Linux）上用 sha256sum -c 校验。
# PowerShell 默认的 CRLF 会让每个文件名尾部多出一个回车符，校验时全部报
# No such file；UTF-8 BOM 还会让第一行解析失败。Set-Content -Encoding utf8
# 这两样都占，所以这里改用 WriteAllText 显式控制。
$text = ($lines -join "`n") + "`n"
[System.IO.File]::WriteAllText(
  (Join-Path $outDir "SHA256SUMS.txt"), $text,
  (New-Object System.Text.UTF8Encoding($false)))

# --- 5. 汇总 -------------------------------------------------------------
Write-Host "`n=== 发布包 entti-v$Version ===" -ForegroundColor Green
Get-ChildItem $outDir -File | Sort-Object Name | ForEach-Object {
  "{0,-34} {1,8:N1} MB" -f $_.Name, ($_.Length / 1MB)
}
$total = (Get-ChildItem $outDir -File | Measure-Object Length -Sum).Sum / 1MB
Write-Host ("合计 {0:N1} MB" -f $total) -ForegroundColor Green
Write-Host "`n路径: $outDir"
