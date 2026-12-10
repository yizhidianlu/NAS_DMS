# 部署机：执行一条升级请求（接收器生成的 <kind>.request.json），并把结果写回同目录 result.json。
#
# 接收器默认以 notify.mode = command 调用本脚本，因此整条链路无需人工介入：
#   Invoke-Harness.ps1 <Inbox>\<id>\app.request.json
#
# 人工/DeepSeek Harness 也可用同样的方式触发单次升级：
#   powershell -NoProfile -ExecutionPolicy Bypass -File Invoke-Harness.ps1 `
#     D:\ENTTI_Handoff\Inbox\<id>\portal.request.json
#
# 外网填写站升级需要管理员权限；请让接收器计划任务以管理员账户、最高权限运行。

param(
    [Parameter(Position = 0, Mandatory = $true)][string]$Request,
    [switch]$DryRunOnly,
    [switch]$Force,
    [int]$MaxOutputLines = 60
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. "$PSScriptRoot/Handoff-Common.ps1"

if (-not (Test-Path -LiteralPath $Request -PathType Leaf)) { throw "升级请求不存在：$Request" }
$Request = (Resolve-Path -LiteralPath $Request).Path

$requestPath = if ($Request.EndsWith('.json', [StringComparison]::OrdinalIgnoreCase)) {
    $Request
}
else { [IO.Path]::ChangeExtension($Request, '.json') }
if (-not (Test-Path -LiteralPath $requestPath -PathType Leaf)) { throw "找不到请求清单：$requestPath" }

$requestDir = Split-Path -Parent $requestPath
$resultPath = Join-Path $requestDir 'result.json'
$response = ConvertFrom-Json -InputObject (Read-TextUtf8 $requestPath)

if ($response.format -ne 'entti-upgrade-request/1') { throw "未知的请求格式：$($response.format)" }
$kind = [string]$response.artifact
$version = [string]$response.version
$formVersion = [string]$response.form_version
$stagedPackage = [string]$response.staged_package
$upgradeScript = [string]$response.upgrade_script
if ($kind -notin @('app', 'portal')) { throw "未知的升级目标：$kind" }
if ($version -notmatch '^\d+\.\d+\.\d+$') { throw "版本号格式不正确：$version" }
foreach ($path in @($stagedPackage, $upgradeScript)) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "请求引用的文件不存在：$path" }
}

$startedAt = (Get-Date).ToString('o')
$result = [ordered]@{
    format       = 'entti-upgrade-result/1'
    release_id   = [string]$response.release_id
    artifact     = $kind
    version      = $version
    form_version = $formVersion
    state        = 'failed'
    exit_code    = $null
    message      = ''
    backup       = $null
    started_at   = $startedAt
    finished_at  = $null
    output_tail  = @()
}

function Write-Result {
    $script:result.finished_at = (Get-Date).ToString('o')
    Write-JsonAtomic $script:resultPath $script:result
}

# 已经成功执行过的请求直接复用结果，避免重复停写。
if (-not $Force -and (Test-Path -LiteralPath $resultPath -PathType Leaf)) {
    try {
        $previous = ConvertFrom-Json -InputObject (Read-TextUtf8 $resultPath)
        if ($previous.state -eq 'applied' -and [string]$previous.version -eq $version) {
            Write-Host "该请求已执行成功（$version），跳过。" -ForegroundColor Green
            return
        }
    }
    catch { }
}

function Get-RequestValue([string]$Name) {
    if ($response.PSObject.Properties.Name -contains $Name) { return $response.$Name }
    return $null
}

# 校验暂存包，防止同步工具复制到一半或文件被替换。
$expectedHash = [string](Get-RequestValue 'package_sha256')
if ($expectedHash) {
    $actualHash = Get-Sha256Hex $stagedPackage
    if (-not (Test-HexEqual $actualHash $expectedHash.ToLowerInvariant())) {
        $result.message = '暂存包哈希与清单不一致，拒绝执行'
        Write-Result
        Write-Host $result.message -ForegroundColor Red
        exit 1
    }
}

if (-not $Force -and -not (Test-InWindow (Get-RequestValue 'window') (Get-Date))) {
    $result.state = 'skipped'
    $result.message = '当前不在维护窗口内，未执行'
    Write-Result
    Write-Host $result.message -ForegroundColor Yellow
    return
}

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
$isAdmin = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($kind -eq 'portal' -and -not $isAdmin) {
    $result.message = '升级外网填写站需要管理员权限，请以管理员身份运行接收器计划任务'
    Write-Result
    Write-Host $result.message -ForegroundColor Red
    exit 1
}

# 同一时刻只允许一个升级进程。
$lockStream = $null
try {
    try {
        $lockStream = [IO.File]::Open((Join-Path $requestDir 'upgrade.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
    }
    catch {
        $result.message = '已有升级进程在执行，本次跳过'
        Write-Result
        Write-Host $result.message -ForegroundColor Yellow
        return
    }

    $arguments = @(
        '-NoProfile', '-ExecutionPolicy', 'Bypass',
        '-File', "`"$upgradeScript`"",
        '-PackageZip', "`"$stagedPackage`"",
        '-Version', $version
    )
    if ($DryRunOnly) { $arguments += '-DryRun' }

    Write-Host "=== 执行 $kind 升级 v$version（表单 $formVersion）===" -ForegroundColor Cyan
    $lines = New-Object 'System.Collections.Generic.List[string]'
    & powershell @arguments 2>&1 | ForEach-Object {
        $line = $_.ToString()
        $lines.Add($line)
        Write-Host $line
    }
    $exitCode = $LASTEXITCODE
    $result.exit_code = $exitCode

    $tailCount = [Math]::Min($MaxOutputLines, $lines.Count)
    if ($tailCount -gt 0) { $result.output_tail = @($lines.GetRange($lines.Count - $tailCount, $tailCount)) }

    $parsed = @{}
    foreach ($line in $lines) {
        if ($line -match '^(RESULT|VERSION|FORM_VERSION|BACKUP|PREVIOUS):\s*(.+)$') {
            $parsed[$Matches[1]] = $Matches[2].Trim()
        }
    }

    if ($parsed.ContainsKey('BACKUP')) { $result.backup = $parsed['BACKUP'] }

    if ($DryRunOnly) {
        $result.state = 'dry-run'
        $result.message = '演练完成'
    }
    elseif ($exitCode -eq 0 -and $parsed['RESULT'] -in @('success', 'dry-run')) {
        $result.state = 'applied'
        $result.message = "已切换到 v$version（表单 $formVersion）"
    }
    else {
        $result.state = 'failed'
        $result.message = if ($parsed.ContainsKey('RESULT')) { "升级脚本返回 $($parsed['RESULT'])" } else { "升级脚本退出码 $exitCode" }
    }

    Write-Result
    if ($result.state -eq 'applied') {
        Write-Host $result.message -ForegroundColor Green
        exit 0
    }
    Write-Host $result.message -ForegroundColor Red
    exit 1
}
catch {
    $result.state = 'failed'
    $result.message = $_.Exception.Message
    Write-Result
    Write-Host "执行失败：$($result.message)" -ForegroundColor Red
    exit 1
}
finally {
    if ($null -ne $lockStream) { $lockStream.Dispose() }
    Remove-Item -LiteralPath (Join-Path $requestDir 'upgrade.lock') -Force -ErrorAction SilentlyContinue
}
