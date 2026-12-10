param([string]$Root,[string]$BackupRoot)
. "$PSScriptRoot/Common.ps1"
$restart=$false
try {
    if (-not $Root) { $Root=Split-Path -Parent $PSScriptRoot }
    $Root=(Resolve-Path -LiteralPath $Root).Path.TrimEnd('\')
    $state=Set-ComposeContext $Root
    if ($state.status -ne 'verified-local') { throw '仅备份已验证的 Windows 实例。' }
    Assert-Docker
    if (-not $BackupRoot) { $BackupRoot=Read-Host '输入新的备份目录（可放 NAS 或移动硬盘；不要填旧生产目录）' }
    $BackupRoot=[IO.Path]::GetFullPath($BackupRoot).TrimEnd('\')
    if ((Test-Path -LiteralPath $BackupRoot) -or $BackupRoot.StartsWith($Root+'\',[StringComparison]::OrdinalIgnoreCase) -or $Root.StartsWith($BackupRoot+'\',[StringComparison]::OrdinalIgnoreCase)) { throw '备份位置必须是安装目录以外的新目录，不能覆盖已有备份或生产数据。' }
    Assert-PlainPath (Split-Path -Parent $BackupRoot)
    $running=@(& docker @script:ComposeArgs ps --status running --quiet)
    if ($LASTEXITCODE -ne 0) { throw '读取运行状态失败。' }
    $restart=($running.Count -eq 2)
    Invoke-Compose @('stop')
    $before=@(Get-TreeManifest "$Root/storage")
    New-Item -ItemType Directory -Path $BackupRoot | Out-Null
    foreach ($dir in @('data','videos','inbox','export')) { Copy-Tree "$Root/storage/$dir" "$BackupRoot/$dir" "$BackupRoot/copy-$dir.log" }
    Compare-Tree $before @(Get-TreeManifest $BackupRoot)
    Compare-Tree $before @(Get-TreeManifest "$Root/storage")
    Copy-Item -LiteralPath "$Root/.env.nas" -Destination "$BackupRoot/.env"
    if ((Get-FileHash -LiteralPath "$Root/.env.nas").Hash -ne (Get-FileHash -LiteralPath "$BackupRoot/.env").Hash) { throw '备份配置校验失败。' }
    Write-Utf8 "$BackupRoot/backup-verified.json" (@{version=$state.version;utc=[DateTime]::UtcNow.ToString('o');sha256Matched=$true} | ConvertTo-Json)
    Write-Host '备份通过，可作为一键迁移的源目录。请妥善保管完整备份及 .env。' -ForegroundColor Green
} catch { Write-Host $_.Exception.Message -ForegroundColor Red; exit 1 }
finally { if ($restart) { Invoke-Compose @('up','-d','--pull','never') } }
