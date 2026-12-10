param([string]$SourceRoot,[string]$TargetRoot,[string]$EnvFile,[string]$SourceVersion,
      [ValidateRange(1024,65535)][int]$Port=8080,[switch]$StoppedConfirmed)
. "$PSScriptRoot/Common.ps1"
$started=$false
try {
    $package=Split-Path -Parent $PSScriptRoot
    Write-Host 'ENT-TI Windows 迁移 v0.1.34-r1。只读取 NAS 源文件，不删除、不回写源目录。'
    Assert-Package $package
    if (-not [Environment]::Is64BitOperatingSystem) { throw '需要 64 位 Windows。' }
    $os=Get-CimInstance Win32_OperatingSystem
    if ($os.ProductType -ne 1) { throw '此包面向 Windows 10/11 工作站；Windows Server 请另用 Linux 虚拟机方案。' }
    Assert-Docker
    if (-not $SourceVersion) { $SourceVersion=Read-Host 'NAS 页面左下角版本号（如 0.1.34）' }
    $SourceVersion=$SourceVersion.Trim().TrimStart('v')
    if ($SourceVersion -notmatch '^0\.1\.(32|33|34)$') { throw '此包自动验证支持从 v0.1.32～v0.1.34 迁移。更旧/更新版本请先联系维护者，不要猜版本。' }
    if (-not $SourceRoot) { $SourceRoot=Read-Host '输入停机快照或 NAS 共享的 ENT-TI 根目录（含 data/videos/inbox/export）' }
    if (-not $EnvFile) { $EnvFile=Read-Host '输入原 NAS 项目 .env 文件的完整路径' }
    if (-not $TargetRoot) { $TargetRoot=Read-Host '输入 Windows 安装目录（必须未存在，直接回车使用 F:\ENTTI_Server）' }
    if (-not $TargetRoot) { $TargetRoot='F:\ENTTI_Server' }
    $SourceRoot=$SourceRoot.Trim().Trim('"'); $EnvFile=$EnvFile.Trim().Trim('"'); $TargetRoot=$TargetRoot.Trim().Trim('"')
    $SourceRoot=(Resolve-Path -LiteralPath $SourceRoot).Path.TrimEnd('\')
    $EnvFile=(Resolve-Path -LiteralPath $EnvFile).Path
    $TargetRoot=[IO.Path]::GetFullPath($TargetRoot).TrimEnd('\')
    if ($TargetRoot -notmatch '^[A-Za-z]:\\[^,\r\n]+$') { throw '目标必须是本机磁盘上的新目录，不支持网络盘、逗号或磁盘根目录。' }
    if (Test-Path -LiteralPath $TargetRoot) { throw '目标目录已存在，拒绝覆盖。已部署请用 02-Start；失败副本先保留，另选新目录。' }
    if ($TargetRoot.StartsWith($SourceRoot+'\',[StringComparison]::OrdinalIgnoreCase) -or $SourceRoot.StartsWith($TargetRoot+'\',[StringComparison]::OrdinalIgnoreCase)) { throw '源和目标不能互相包含。' }
    $parent=Split-Path -Parent $TargetRoot
    if (-not (Test-Path -LiteralPath $parent -PathType Container)) { throw '请先创建目标的父目录，迁移根目录本身应不存在。' }
    Assert-PlainPath $parent
    Assert-PlainPath $SourceRoot
    if (-not (Test-Path -LiteralPath "$SourceRoot/data/entti.db" -PathType Leaf)) { throw '未找到 data/entti.db，拒绝创建空系统。' }
    $drive=New-Object IO.DriveInfo([IO.Path]::GetPathRoot($TargetRoot))
    if ($drive.DriveType -ne 'Fixed' -or $drive.DriveFormat -ne 'NTFS') { throw '运行目录必须放在本机 NTFS 固定磁盘，不能放移动硬盘、网盘或 NAS 映射盘。' }
    if ([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains $Port) { throw "端口 $Port 已占用。请使用 -Port 指定其他端口。" }
    Write-Host '请先在 NAS 停止 ENT-TI 项目、停止向 inbox 复制文件，并做共享文件夹快照；整个复制和校验期间保持停机。'
    if (-not $StoppedConfirmed -and (Read-Host '已完成后输入 STOPPED 继续') -cne 'STOPPED') { throw '未确认 NAS 停机，未执行迁移。' }
    Write-Host '1/6 检查源目录、读取全部文件校验值。'
    $before=@(Get-TreeManifest $SourceRoot)
    Compare-Tree $before $before
    $bytes=($before | Measure-Object -Property size -Sum).Sum
    $dataBytes=($before | Where-Object { $_.path -like 'data/*' } | Measure-Object -Property size -Sum).Sum
    if ($drive.AvailableFreeSpace -lt ($bytes+$dataBytes+25GB)) { throw '目标盘空间不足：需要完整数据 + 额外一份 data 备份 + 至少 25 GB 余量。' }
    New-Item -ItemType Directory -Path $TargetRoot | Out-Null
    foreach ($dir in @('ops','reports','storage','before-start')) { New-Item -ItemType Directory -Path (Join-Path $TargetRoot $dir) | Out-Null }
    $project='entti-win-'+[guid]::NewGuid().ToString('N').Substring(0,10)
    $state=[ordered]@{version='0.1.34';sourceVersion=$SourceVersion;project=$project;port=$Port;bindIP='127.0.0.1';status='copying';createdUtc=[DateTime]::UtcNow.ToString('o')}
    Write-Utf8 "$TargetRoot/migration.json" ($state | ConvertTo-Json)
    Write-Utf8 "$TargetRoot/reports/source.json" (ConvertTo-Json -InputObject $before -Depth 4)
    Copy-Item -LiteralPath $EnvFile -Destination "$TargetRoot/.env.nas"
    Get-ChildItem -LiteralPath $PSScriptRoot -File | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination "$TargetRoot/ops" }
    Get-ChildItem -LiteralPath $package -Filter '*.cmd' -File | Where-Object Name -ne '01-Migrate.cmd' | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $TargetRoot }
    Copy-Item -LiteralPath "$package/操作手册.html" -Destination $TargetRoot
    $compose=(Get-Content -LiteralPath "$PSScriptRoot/compose.template.yml" -Raw -Encoding UTF8).Replace('__BIND_IP__','127.0.0.1').Replace('__PORT__',[string]$Port)
    Write-Utf8 "$TargetRoot/compose.yml" $compose
    Write-Host '2/6 复制全部四个目录（包括表单、图片、待登记池、回收目录及隐藏文件）。'
    foreach ($dir in @('data','videos','inbox','export')) { Copy-Tree "$SourceRoot/$dir" "$TargetRoot/storage/$dir" "$TargetRoot/reports/copy-$dir.log" }
    Write-Host '3/6 对比源文件与目标文件；重新读取源目录以检测复制期间的写入。'
    $after=@(Get-TreeManifest "$TargetRoot/storage")
    Compare-Tree $before $after
    Compare-Tree $before @(Get-TreeManifest $SourceRoot)
    if ((Get-FileHash -LiteralPath $EnvFile).Hash -ne (Get-FileHash -LiteralPath "$TargetRoot/.env.nas").Hash) { throw '.env 复制校验失败。' }
    Write-Utf8 "$TargetRoot/reports/copy-verified.json" (@{fileCount=@($before | Where-Object kind -eq 'file').Count;bytes=$bytes;sha256Matched=$true;sourceStable=$true} | ConvertTo-Json)
    Copy-Tree "$TargetRoot/storage/data" "$TargetRoot/before-start/data" "$TargetRoot/reports/backup-data.log"
    Copy-Item -LiteralPath "$TargetRoot/.env.nas" -Destination "$TargetRoot/before-start/.env.nas"
    Write-Host '4/6 导入离线镜像并检查配置。'
    foreach ($kind in @('api','web')) { Invoke-Docker @('load','--input',"$package/images/entti-$kind-0.1.34.tar.gz") }
    $null=Set-ComposeContext $TargetRoot
    Invoke-Compose @('config','--quiet')
    Write-Host '5/6 检查数据库、所有媒体记录及文件 SHA256。'
    Invoke-StoreAudit $TargetRoot 'before.json'
    Write-Host '6/6 本机启动、健康检查，然后停机核对业务数据未改变。'
    $started=$true
    Invoke-Compose @('up','-d','--pull','never')
    Wait-Health $Port
    Invoke-Compose @('stop')
    Invoke-StoreAudit $TargetRoot 'after.json' -Compare -Quick
    Invoke-Compose @('up','-d','--pull','never')
    Wait-Health $Port
    $state.status='verified-local'
    Write-Utf8 "$TargetRoot/migration.json" ($state | ConvertTo-Json)
    Write-Host "迁移校验通过。本机访问 http://127.0.0.1:$Port；请先验收，再运行 04-Enable-LAN。" -ForegroundColor Green
    Write-Host 'NAS 旧服务继续停止。安装目录、.env、reports 和 before-start 含敏感数据，请限制访问并定期备份。'
} catch {
    if ($started) { try { Invoke-Compose @('stop') } catch { Write-Warning '请在 Docker Desktop 手动停止本次 entti-win 项目。' } }
    Write-Host ('未完成迁移：'+$_.Exception.Message) -ForegroundColor Red
    Write-Host '未删除 NAS 原件。保留目标副本和日志，不要让新旧两套同时录入。'
    exit 1
}
