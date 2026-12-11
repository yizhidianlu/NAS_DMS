# 自动发布通道的离线测试：不需要 Docker、不需要管理员、不访问网络。
#   powershell -ExecutionPolicy Bypass -File deploy\online\tests\Run-Tests.ps1
# 加 -Keep 可保留临时目录以便排查。

param([switch]$Keep)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. "$PSScriptRoot/../Handoff-Common.ps1"

$deployDir = Split-Path -Parent $PSScriptRoot
$receiverScript = Join-Path $deployDir 'Receive-Release.ps1'
$publisherScript = Join-Path $deployDir 'Publish-Release.ps1'
$harnessScript = Join-Path $deployDir 'Invoke-Harness.ps1'
$appUpgradeScript = Join-Path $deployDir 'Upgrade-App.ps1'
$portalUpgradeScript = Join-Path $deployDir 'Upgrade-Portal.ps1'
$portalBuildScript = Join-Path $deployDir 'build-portal-release.ps1'

$work = Join-Path $env:TEMP ('entti-online-tests-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work -Force | Out-Null
$keyPath = Join-Path $work 'signing.key'
Write-TextAtomic $keyPath ((New-HandoffKey) + "`n")

$script:passed = 0
$script:failed = 0
$script:failures = New-Object 'System.Collections.Generic.List[string]'

function Test-Case([string]$Name, [scriptblock]$Body) {
    try {
        & $Body
        $script:passed++
        Write-Host "  [PASS] $Name" -ForegroundColor Green
    }
    catch {
        $script:failed++
        $script:failures.Add("$Name -> $($_.Exception.Message)")
        Write-Host "  [FAIL] $Name -> $($_.Exception.Message)" -ForegroundColor Red
    }
}

function Assert-True($Condition, [string]$Message) {
    if (-not $Condition) { throw $Message }
}

function Assert-Equal($Expected, $Actual, [string]$Message) {
    if ("$Expected" -ne "$Actual") { throw "$Message（期望「$Expected」，实际「$Actual」）" }
}

function Invoke-Child([string]$FilePath, [string[]]$Arguments, [switch]$AllowFailure) {
    # 子进程的 stderr 会以 ErrorRecord 形式进入成功流；脚本级 Stop 会把它升级为终止错误，先临时放宽。
    $previous = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $output = & powershell -NoProfile -ExecutionPolicy Bypass -File $FilePath @Arguments 2>&1
        $code = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previous
    }
    if (-not $AllowFailure -and $code -ne 0) {
        throw "子进程 $([IO.Path]::GetFileName($FilePath)) 退出码 $code：`n$($output -join "`n")"
    }
    return [pscustomobject]@{ code = $code; output = @($output) }
}

function New-SyncDir {
    $dir = Join-Path $work ('sync-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
    New-Item -ItemType Directory -Path (Join-Path $dir 'releases') -Force | Out-Null
    return $dir
}

function New-FakePackage([string]$Kind, [string]$Version, [string]$FormVersion, [switch]$WithOps) {
    $stageName = if ($Kind -eq 'app') { "entti-win-v$Version" } else { "entti-forms-v$Version" }
    $stage = Join-Path $work ('pkg-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
    $root = Join-Path $stage $stageName
    New-Item -ItemType Directory -Path (Join-Path $root 'images') -Force | Out-Null
    [IO.File]::WriteAllBytes((Join-Path $root "images\$Kind-$Version.bin"), [byte[]](1..64))
    if ($WithOps) {
        New-Item -ItemType Directory -Path (Join-Path $root 'ops') -Force | Out-Null
        $scriptName = if ($Kind -eq 'app') { 'Upgrade-App.ps1' } else { 'Upgrade-Portal.ps1' }
        Write-TextAtomic (Join-Path $root "ops\$scriptName") "# fake upgrade script`n"
    }
    Write-JsonAtomic (Join-Path $root 'release.json') ([ordered]@{
            format       = 'entti-win-package/1'
            kind         = $Kind
            version      = $Version
            form_version = $FormVersion
            notes        = 'test'
            created_at   = (Get-Date).ToString('o')
        })
    $zip = Join-Path $work ("package-$Kind-$Version-$( [guid]::NewGuid().ToString('N').Substring(0,6) ).zip")
    New-ZipFromDirectory $root $zip -IncludeBaseDirectory
    return $zip
}

function Invoke-Publish([string]$SyncRoot, [string]$Id, [string]$AppPath, [string]$PortalPath, [switch]$AllowFailure) {
    $arguments = @('-SyncRoot', $SyncRoot, '-KeyFile', $keyPath, '-Id', $Id, '-WindowStart', '02:00', '-WindowEnd', '05:00')
    if ($AppPath) { $arguments += @('-AppPackage', $AppPath) }
    if ($PortalPath) { $arguments += @('-PortalPackage', $PortalPath) }
    return Invoke-Child $publisherScript $arguments -AllowFailure:$AllowFailure
}

function New-ReceiverConfig([string]$Name, [string]$SyncRoot, [switch]$Queue, [string[]]$Command) {
    $dir = Join-Path $work ("cfg-$Name")
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    $notify = if ($Queue) {
        [ordered]@{ mode = 'queue' }
    }
    else {
        [ordered]@{ mode = 'command'; command = $Command }
    }
    $config = [ordered]@{
        sync_root            = $SyncRoot
        key_file             = $keyPath
        state                = (Join-Path $dir 'state')
        inbox                = (Join-Path $dir 'Inbox')
        logs                 = (Join-Path $dir 'logs')
        sync_grace_minutes   = 45
        max_notify_age_hours = 24
        notify               = $notify
        app                  = [ordered]@{ health_url = 'http://127.0.0.1:9/api/health' }
        portal               = [ordered]@{
            health_url     = 'http://127.0.0.1:9/portal-api/health'
            runtime_root   = $script:portalRuntime
            upgrade_script = $portalUpgradeScript
        }
    }
    $path = Join-Path $dir 'receiver.json'
    Write-JsonAtomic $path $config
    return $path
}

function Invoke-Receiver([string]$Config, [string]$Now, $Health, [switch]$DryRun, [switch]$AllowFailure) {
    $healthFile = Join-Path $work ('health-' + [guid]::NewGuid().ToString('N').Substring(0, 8) + '.json')
    Write-JsonAtomic $healthFile $Health
    $arguments = @('-Config', $Config, '-Now', $Now, '-HealthOverride', $healthFile)
    if ($DryRun) { $arguments += '-DryRun' }
    return Invoke-Child $receiverScript $arguments -AllowFailure:$AllowFailure
}

function Get-Status([string]$SyncRoot, [string]$Id) {
    $path = Join-Path $SyncRoot ("_status\$Id.json")
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "缺少状态文件：$path" }
    return ConvertFrom-Json -InputObject (Read-TextUtf8 $path)
}

function Set-PortalRelease([string]$Version) {
    Write-JsonAtomic (Join-Path $script:portalRuntime 'current.json') ([ordered]@{ release = "entti-forms-v$Version" })
}

function New-Health([string]$AppVersion, [string]$FormVersion, [string]$PortalFormVersion) {
    return [ordered]@{
        app    = [ordered]@{ ok = $true; version = $AppVersion; form_version = $FormVersion }
        portal = [ordered]@{ ok = $true; service = 'entti-forms'; form_version = $PortalFormVersion }
    }
}

$script:portalRuntime = Join-Path $work 'portal-runtime'
New-Item -ItemType Directory -Path $script:portalRuntime -Force | Out-Null
Set-PortalRelease '0.1.12'

$appPackage = New-FakePackage 'app' '0.1.41' '9.16-r10' -WithOps
$portalPackage = New-FakePackage 'portal' '0.1.13' '9.16-r10'
$formVersion = '9.16-r10'

Write-Host "=== 公共函数 ===" -ForegroundColor Cyan

Test-Case '维护窗口：普通窗口边界' {
    $window = @{ start = '02:00'; end = '05:00' }
    Assert-True (-not (Test-InWindow $window ([datetime]'2026-12-11T01:30:00'))) '01:30 不应在窗口内'
    Assert-True (Test-InWindow $window ([datetime]'2026-12-11T02:00:00')) '02:00 应在窗口内'
    Assert-True (Test-InWindow $window ([datetime]'2026-12-11T04:59:00')) '04:59 应在窗口内'
    Assert-True (-not (Test-InWindow $window ([datetime]'2026-12-11T05:00:00'))) '05:00 不应在窗口内'
    Assert-True (Test-InWindow $null ([datetime]'2026-12-11T12:00:00')) '没有窗口限制时应放行'
}

Test-Case '维护窗口：跨零点窗口' {
    $window = @{ start = '22:00'; end = '02:00' }
    Assert-True (Test-InWindow $window ([datetime]'2026-12-11T23:30:00')) '23:30 应在窗口内'
    Assert-True (Test-InWindow $window ([datetime]'2026-12-11T01:30:00')) '01:30 应在窗口内'
    Assert-True (-not (Test-InWindow $window ([datetime]'2026-12-11T03:00:00'))) '03:00 不应在窗口内'
}

Test-Case 'compose 镜像标签改写' {
    $text = @(
        'services:',
        '  api:',
        '    image: entti-api:0.1.40',
        '  web:',
        '    image: entti-web:0.1.40  # pinned',
        ''
    ) -join "`n"
    $updated = Update-ComposeImageTags $text '0.1.41'
    Assert-True ($updated -match '(?m)^\s*image:\s*entti-api:0\.1\.41\s*$') 'api 标签未切换'
    Assert-True ($updated -match '(?m)^\s*image:\s*entti-web:0\.1\.41\s+# pinned$') 'web 标签未切换或注释被破坏'
    Assert-True (-not ($updated -match '0\.1\.40')) '仍残留旧版本号'
    $threw = $false
    try { Update-ComposeImageTags "services:`n  api:`n    image: entti-api:0.1.40`n" '0.1.41' } catch { $threw = $true }
    Assert-True $threw '缺失 entti-web 时应拒绝改写'
}

Test-Case 'HMAC 签名与密钥格式' {
    $sample = Join-Path $work 'signed.json'
    Write-TextAtomic $sample '{"a":1}'
    $key = New-HandoffKey
    $signature = Get-HmacSha256Hex $key $sample
    Assert-Equal 64 $signature.Length '签名长度应为 64'
    Assert-True (Test-HexEqual $signature (Get-HmacSha256Hex $key $sample)) '同一内容签名应稳定'
    Write-TextAtomic $sample '{"a":2}'
    Assert-True (-not (Test-HexEqual $signature (Get-HmacSha256Hex $key $sample))) '内容变化后签名应不同'
    Assert-True (-not (Test-HexEqual $signature 'abc')) '长度不同应判为不等'
    $badKey = Join-Path $work 'bad.key'
    Write-TextAtomic $badKey 'not-a-key'
    $threw = $false
    try { Read-HandoffKey $badKey } catch { $threw = $true }
    Assert-True $threw '非法密钥应被拒绝'
    Assert-Equal (Read-HandoffKey $keyPath) ((Read-TextUtf8 $keyPath).Trim().ToLowerInvariant()) '密钥读取应规范化'
}

Write-Host '=== 发布端 ===' -ForegroundColor Cyan

Test-Case '发布：生成签名清单与 READY 标记' {
    $sync = New-SyncDir
    $script:publishSync = $sync
    Invoke-Publish $sync 'rel-main' $appPackage $portalPackage | Out-Null
    $releaseDir = Join-Path $sync 'releases\rel-main'
    foreach ($name in @('READY', 'release.json', 'release.json.sig')) {
        Assert-True (Test-Path -LiteralPath (Join-Path $releaseDir $name)) "缺少 $name"
    }
    $manifest = ConvertFrom-Json -InputObject (Read-TextUtf8 (Join-Path $releaseDir 'release.json'))
    Assert-Equal 'entti-release/1' $manifest.format '清单格式'
    Assert-Equal 2 $manifest.artifacts.Count '产物数量'
    Assert-Equal 'app' $manifest.artifacts[0].kind '应用应排在前面'
    Assert-Equal 'portal' $manifest.artifacts[1].kind '外网填写站应排在后面'
    Assert-Equal '0.1.41' $manifest.artifacts[1].requires.app '外网填写站应依赖应用版本'
    Assert-Equal '02:00' $manifest.window.start '窗口开始'
    Assert-Equal '05:00' $manifest.window.end '窗口结束'
    Assert-True (Test-HexEqual (Get-HmacSha256Hex (Read-HandoffKey $keyPath) (Join-Path $releaseDir 'release.json')) ((Read-TextUtf8 (Join-Path $releaseDir 'release.json.sig')).Trim())) '签名应可验证'
    foreach ($artifact in $manifest.artifacts) {
        $filePath = Join-Path $releaseDir $artifact.file
        Assert-Equal $artifact.bytes (Get-Item -LiteralPath $filePath).Length "字节数不符：$($artifact.file)"
        Assert-Equal $artifact.sha256 (Get-Sha256Hex $filePath) "哈希不符：$($artifact.file)"
    }
}

Test-Case '发布：重复编号默认拒绝覆盖' {
    $result = Invoke-Publish $script:publishSync 'rel-main' $appPackage $portalPackage -AllowFailure
    Assert-True ($result.code -ne 0) '重复发布编号应失败'
    Assert-True (($result.output -join "`n") -match '已存在') '应提示编号已存在'
}

Test-Case '打包：外网填写站补清单与执行脚本' {
    # 旧格式外网包（只有 SHA256SUMS.txt）不能被发布，先确认这道闸，再确认打包脚本能补齐。
    $legacyRoot = Join-Path $work 'legacy-portal\entti-forms-v0.1.14'
    foreach ($relative in @('portal\run.py', 'portal\supervisor.py', 'backend\app\__init__.py', 'frontend\dist-portal\portal.html')) {
        $target = Join-Path $legacyRoot $relative
        New-Item -ItemType Directory -Path (Split-Path -Parent $target) -Force | Out-Null
        Write-TextAtomic $target "# $relative`n"
    }
    New-Item -ItemType Directory -Path (Join-Path $legacyRoot 'form-schema') -Force | Out-Null
    Write-JsonAtomic (Join-Path $legacyRoot 'form-schema\form_v9.16.json') ([ordered]@{ version = '9.16-r11' })
    Write-TextAtomic (Join-Path $legacyRoot 'SHA256SUMS.txt') ''
    $legacyZip = Join-Path $work 'legacy-portal-v0.1.14.zip'
    New-ZipFromDirectory $legacyRoot $legacyZip -IncludeBaseDirectory

    $sync = New-SyncDir
    $rejected = Invoke-Publish $sync 'rel-legacy' $appPackage $legacyZip -AllowFailure
    Assert-True ($rejected.code -ne 0) '缺少 release.json 的旧包应被发布端拒绝'
    Assert-True (($rejected.output -join "`n") -match 'release\.json') '应提示缺少 release.json'

    $outDir = Join-Path $work 'portal-build'
    $built = Invoke-Child $portalBuildScript @('-Version', '0.1.14', '-Source', (Join-Path $work 'legacy-portal'), '-OutDir', $outDir)
    $zipPath = Join-Path $outDir 'entti-forms-win-v0.1.14.zip'
    Assert-True (Test-Path -LiteralPath $zipPath) '应生成外网填写站包'
    Assert-True (($built.output -join "`n") -match '9\.16-r11') '输出应包含表单版本'

    $entries = @(Find-ZipEntry $zipPath '.*')
    foreach ($expected in @('entti-forms-win-v0.1.14/release.json', 'entti-forms-win-v0.1.14/SHA256SUMS.txt', 'entti-forms-win-v0.1.14/ops/Upgrade-Portal.ps1', 'entti-forms-win-v0.1.14/ops/Handoff-Common.ps1', 'entti-forms-win-v0.1.14/portal/run.py')) {
        Assert-True (@($entries | Where-Object { $_.FullName -eq $expected }).Count -eq 1) "缺少条目：$expected"
    }
    $manifest = ConvertFrom-Json -InputObject (Read-ZipText $zipPath 'entti-forms-win-v0.1.14/release.json')
    Assert-Equal 'portal' $manifest.kind '包类型'
    Assert-Equal '0.1.14' $manifest.version '版本'
    Assert-Equal '9.16-r11' $manifest.form_version '表单版本'

    # 打包后的包可以直接发布，且外网填写站仍依赖应用版本。
    Invoke-Publish $sync 'rel-built' $appPackage $zipPath | Out-Null
    $release = ConvertFrom-Json -InputObject (Read-TextUtf8 (Join-Path $sync 'releases\rel-built\release.json'))
    Assert-Equal '0.1.14' $release.artifacts[1].version '发布清单里的外网版本'
    Assert-Equal '0.1.41' $release.artifacts[1].requires.app '外网填写站应依赖应用版本'
}

Write-Host '=== 接收端 ===' -ForegroundColor Cyan

Test-Case '接收：维护窗口外只等待' {
    $sync = New-SyncDir
    Invoke-Publish $sync 'rel-window' $appPackage $null | Out-Null
    $config = New-ReceiverConfig 'window' $sync -Queue
    Invoke-Receiver $config '2026-12-11T01:30:00' (New-Health '0.1.40' $formVersion $formVersion) -DryRun | Out-Null
    Assert-Equal 'waiting_window' (Get-Status $sync 'rel-window').state '窗口外应标记 waiting_window'
}

Test-Case '接收：不传 -Now 时取当前时间' {
    $sync = New-SyncDir
    Invoke-Publish $sync 'rel-now' $appPackage $null | Out-Null
    $config = New-ReceiverConfig 'now' $sync -Queue
    # 计划任务调用时不带 -Now、不带 -HealthOverride：PS 5.1 里未绑定的 [datetime] 参数是 $null，
    # 早先的兜底写法只判了 [datetime]::MinValue，会一路走到 $Now.ToString('o') 抛 InvokeMethodOnNull。
    Invoke-Child $receiverScript @('-Config', $config, '-DryRun') | Out-Null
    $status = Get-Status $sync 'rel-now'
    $text = [string]$status.updated_at
    Assert-True ($text -match '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}') "updated_at 应为可解析的时间（实际「$text」）"
    $parsed = [datetime]::Parse($text)
    Assert-True ($parsed -gt (Get-Date).AddDays(-1) -and $parsed -lt (Get-Date).AddMinutes(5)) 'updated_at 应接近当前时间'
}

Test-Case '接收：窗口内标记为将提交' {
    $sync = New-SyncDir
    Invoke-Publish $sync 'rel-window' $appPackage $null | Out-Null
    $config = New-ReceiverConfig 'window' $sync -Queue
    Invoke-Receiver $config '2026-12-11T03:00:00' (New-Health '0.1.40' $formVersion $formVersion) -DryRun | Out-Null
    $status = Get-Status $sync 'rel-window'
    Assert-Equal 'would_submit' $status.state '窗口内演练应标记 would_submit'
    Assert-Equal 'would_submit' $status.artifacts[0].state '产物状态'
}

Test-Case '接收：外网填写站等待应用版本' {
    $sync = New-SyncDir
    Invoke-Publish $sync 'rel-dep' $appPackage $portalPackage | Out-Null
    $config = New-ReceiverConfig 'dep' $sync -Queue
    Set-PortalRelease '0.1.12'
    Invoke-Receiver $config '2026-12-11T03:00:00' (New-Health '0.1.40' $formVersion $formVersion) -DryRun | Out-Null
    Assert-Equal 'waiting_dependency' (Get-Status $sync 'rel-dep').state '应用未生效时外网填写站应等待'
}

Test-Case '接收：应用已生效时提交外网填写站' {
    $sync = New-SyncDir
    Invoke-Publish $sync 'rel-ready' $appPackage $portalPackage | Out-Null
    $config = New-ReceiverConfig 'ready' $sync -Queue
    Set-PortalRelease '0.1.12'
    Invoke-Receiver $config '2026-12-11T03:00:00' (New-Health '0.1.41' $formVersion $formVersion) -DryRun | Out-Null
    $status = Get-Status $sync 'rel-ready'
    Assert-Equal 'would_submit' $status.state '应可提交'
    Assert-Equal 'applied' $status.artifacts[0].state '应用应判为已生效'
}

Test-Case '接收：全部已生效时标记 applied' {
    $sync = New-SyncDir
    Invoke-Publish $sync 'rel-applied' $appPackage $portalPackage | Out-Null
    $config = New-ReceiverConfig 'applied' $sync -Queue
    Set-PortalRelease '0.1.13'
    Invoke-Receiver $config '2026-12-11T03:00:00' (New-Health '0.1.41' $formVersion $formVersion) -DryRun | Out-Null
    $status = Get-Status $sync 'rel-applied'
    Assert-Equal 'applied' $status.state '应整体标记 applied'
}

Test-Case '接收：签名被篡改时拒绝' {
    $sync = New-SyncDir
    Invoke-Publish $sync 'rel-sig' $appPackage $null | Out-Null
    $releasePath = Join-Path $sync 'releases\rel-sig\release.json'
    [IO.File]::AppendAllText($releasePath, ' ')
    $config = New-ReceiverConfig 'sig' $sync -Queue
    Invoke-Receiver $config '2026-12-11T03:00:00' (New-Health '0.1.40' $formVersion $formVersion) | Out-Null
    $status = Get-Status $sync 'rel-sig'
    Assert-Equal 'rejected' $status.state '篡改后应拒绝'
    Assert-True ($status.message -match '签名') '消息应说明签名问题'
}

Test-Case '接收：同步中的包先等待、超时后拒绝' {
    $sync = New-SyncDir
    Invoke-Publish $sync 'rel-sync' $appPackage $null | Out-Null
    $artifactName = (ConvertFrom-Json -InputObject (Read-TextUtf8 (Join-Path $sync 'releases\rel-sync\release.json'))).artifacts[0].file
    $artifactPath = Join-Path $sync "releases\rel-sync\$artifactName"
    $stream = [IO.File]::Open($artifactPath, 'Open', 'ReadWrite')
    try { $stream.SetLength($stream.Length - 1) } finally { $stream.Dispose() }
    # 接收器的“现在”是注入的模拟时间，文件时间必须相对它来设。
    (Get-Item -LiteralPath $artifactPath).LastWriteTime = [datetime]'2026-12-11T02:55:00'

    $config = New-ReceiverConfig 'sync' $sync -Queue
    Invoke-Receiver $config '2026-12-11T03:00:00' (New-Health '0.1.40' $formVersion $formVersion) | Out-Null
    Assert-Equal 'syncing' (Get-Status $sync 'rel-sync').state '刚变化的文件应判为同步中'

    (Get-Item -LiteralPath $artifactPath).LastWriteTime = [datetime]'2026-12-11T00:00:00'
    Invoke-Receiver $config '2026-12-11T03:00:00' (New-Health '0.1.40' $formVersion $formVersion) | Out-Null
    $status = Get-Status $sync 'rel-sync'
    Assert-Equal 'rejected' $status.state '超过宽限期应拒绝'
    Assert-True ($status.message -match '校验失败') '消息应说明校验失败'
}

Test-Case '接收：队列模式暂存并逐步推进到 applied' {
    $sync = New-SyncDir
    Invoke-Publish $sync 'rel-queue' $appPackage $portalPackage | Out-Null
    $config = New-ReceiverConfig 'queue' $sync -Queue
    $inbox = Join-Path (Split-Path -Parent $config) 'Inbox'
    Set-PortalRelease '0.1.12'

    Invoke-Receiver $config '2026-12-11T03:00:00' (New-Health '0.1.40' $formVersion $formVersion) | Out-Null
    $status = Get-Status $sync 'rel-queue'
    Assert-Equal 'submitted' $status.state '第一轮应有产物入队'
    Assert-True (Test-Path -LiteralPath (Join-Path $inbox 'rel-queue\app.request.json')) '缺少应用请求'
    Assert-True (Test-Path -LiteralPath (Join-Path $inbox 'rel-queue\app.request.md')) '缺少应用请求说明'
    Assert-True (-not (Test-Path -LiteralPath (Join-Path $inbox 'rel-queue\portal.request.json'))) '依赖未满足时不应生成外网请求'
    $request = ConvertFrom-Json -InputObject (Read-TextUtf8 (Join-Path $inbox 'rel-queue\app.request.json'))
    Assert-Equal 'entti-upgrade-request/1' $request.format '请求格式'
    Assert-Equal $formVersion $request.form_version '请求表单版本'
    Assert-Equal (Get-Sha256Hex $request.staged_package) $request.package_sha256 '暂存包哈希'
    Assert-True (Test-Path -LiteralPath $request.upgrade_script) '应用升级脚本应已从包内解出'

    Invoke-Receiver $config '2026-12-11T03:00:00' (New-Health '0.1.41' $formVersion $formVersion) | Out-Null
    $status = Get-Status $sync 'rel-queue'
    Assert-Equal 'applied' $status.artifacts[0].state '应用应判为已生效'
    Assert-Equal 'queued' $status.artifacts[1].state '外网填写站应入队'
    Assert-True (Test-Path -LiteralPath (Join-Path $inbox 'rel-queue\portal.request.json')) '缺少外网请求'

    Set-PortalRelease '0.1.13'
    Invoke-Receiver $config '2026-12-11T03:00:00' (New-Health '0.1.41' $formVersion $formVersion) | Out-Null
    $status = Get-Status $sync 'rel-queue'
    Assert-Equal 'applied' $status.state '两轮后应整体 applied'
    Assert-Equal 2 @($status.artifacts | Where-Object { $_.state -eq 'applied' }).Count '两个产物都应为 applied'
}

Test-Case '接收：外网请求优先使用包内执行脚本' {
    # 外网包携带 ops\Upgrade-Portal.ps1 时，用它而不是安装时布下的旧副本。
    $sync = New-SyncDir
    $portalWithOps = New-FakePackage 'portal' '0.1.13' $formVersion -WithOps
    Invoke-Publish $sync 'rel-portal-ops' $appPackage $portalWithOps | Out-Null
    $config = New-ReceiverConfig 'portal-ops' $sync -Queue
    $inbox = Join-Path (Split-Path -Parent $config) 'Inbox'
    Set-PortalRelease '0.1.12'

    Invoke-Receiver $config '2026-12-11T03:00:00' (New-Health '0.1.41' $formVersion $formVersion) | Out-Null
    $requestPath = Join-Path $inbox 'rel-portal-ops\portal.request.json'
    Assert-True (Test-Path -LiteralPath $requestPath) '缺少外网请求'
    $request = ConvertFrom-Json -InputObject (Read-TextUtf8 $requestPath)
    Assert-True (Test-Path -LiteralPath $request.upgrade_script) '外网升级脚本应存在'
    Assert-True ($request.upgrade_script -like '*Inbox*') "外网升级脚本应来自暂存包：$($request.upgrade_script)"
    Assert-Equal (Join-Path $inbox 'rel-portal-ops\ops\Upgrade-Portal.ps1') $request.upgrade_script '应使用包内脚本'
}

$notifyOk = Join-Path $work 'notify-ok.ps1'
Write-TextAtomic $notifyOk (@(
        'param([Parameter(Position = 0)][string]$Request)',
        'Write-Host "notified: $Request"',
        'exit 0',
        ''
    ) -join "`n")
$notifyFail = Join-Path $work 'notify-fail.ps1'
Write-TextAtomic $notifyFail (@(
        'param([Parameter(Position = 0)][string]$Request)',
        'Write-Host "notify failed: $Request"',
        'exit 3',
        ''
    ) -join "`n")

Test-Case '接收：通知成功时标记 submitted' {
    $sync = New-SyncDir
    Invoke-Publish $sync 'rel-notify-ok' $appPackage $null | Out-Null
    $config = New-ReceiverConfig 'notify-ok' $sync -Command @('powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $notifyOk)
    Invoke-Receiver $config '2026-12-11T03:00:00' (New-Health '0.1.40' $formVersion $formVersion) | Out-Null
    $status = Get-Status $sync 'rel-notify-ok'
    Assert-Equal 'submitted' $status.state '通知成功后应标记 submitted'
    Assert-Equal 'submitted' $status.artifacts[0].state '产物状态'
    Assert-Equal 0 $status.artifacts[0].attempts '成功时不应累计失败次数'
}

Test-Case '接收：通知失败时重试并累计次数' {
    $sync = New-SyncDir
    Invoke-Publish $sync 'rel-notify-fail' $appPackage $null | Out-Null
    $config = New-ReceiverConfig 'notify-fail' $sync -Command @('powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $notifyFail)
    Invoke-Receiver $config '2026-12-11T03:00:00' (New-Health '0.1.40' $formVersion $formVersion) | Out-Null
    $status = Get-Status $sync 'rel-notify-fail'
    Assert-Equal 'notify_failed' $status.state '首次失败应标记 notify_failed'
    Assert-Equal 1 $status.artifacts[0].attempts '失败次数'

    Invoke-Receiver $config '2026-12-11T03:05:00' (New-Health '0.1.40' $formVersion $formVersion) | Out-Null
    $status = Get-Status $sync 'rel-notify-fail'
    Assert-Equal 2 $status.artifacts[0].attempts '第二轮应继续累计'
}

Write-Host '=== 执行器 ===' -ForegroundColor Cyan

function New-UpgradeRequest([string]$DirName, [string]$ScriptBody, [string]$PackageHash, [string]$Version = '0.1.41') {
    $dir = Join-Path $work $DirName
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    $package = Join-Path $dir 'package.zip'
    Write-TextAtomic $package 'fake package content'
    $scriptPath = Join-Path $dir 'upgrade.ps1'
    Write-TextAtomic $scriptPath $ScriptBody
    $request = [ordered]@{
        format         = 'entti-upgrade-request/1'
        release_id     = $DirName
        artifact       = 'app'
        version        = $Version
        form_version   = '9.16-r10'
        window         = [ordered]@{ start = '00:00'; end = '23:59' }
        staged_package = $package
        package_sha256 = if ($PackageHash) { $PackageHash } else { Get-Sha256Hex $package }
        package_bytes  = (Get-Item -LiteralPath $package).Length
        upgrade_script = $scriptPath
        command        = "powershell -File $scriptPath"
    }
    $path = Join-Path $dir 'app.request.json'
    Write-JsonAtomic $path $request
    return $path
}

$successScript = @(
    'param([string]$PackageZip, [string]$Version, [switch]$DryRun)',
    'Write-Host "RESULT: success"',
    'Write-Host "VERSION: $Version"',
    'Write-Host "FORM_VERSION: 9.16-r10"',
    'Write-Host "BACKUP: C:\fake-backup"',
    'exit 0',
    ''
) -join "`n"
$failureScript = @(
    'param([string]$PackageZip, [string]$Version, [switch]$DryRun)',
    'Write-Host "boom"',
    'Write-Host "RESULT: failed"',
    'exit 1',
    ''
) -join "`n"

Test-Case '执行器：成功执行并回写结果' {
    $request = New-UpgradeRequest 'req-ok' $successScript $null
    $result = Invoke-Child $harnessScript @($request)
    Assert-Equal 0 $result.code '退出码'
    $response = ConvertFrom-Json -InputObject (Read-TextUtf8 (Join-Path (Split-Path -Parent $request) 'result.json'))
    Assert-Equal 'applied' $response.state '结果状态'
    Assert-Equal 0 $response.exit_code '记录退出码'
    Assert-Equal 'C:\fake-backup' $response.backup '记录备份路径'
}

Test-Case '执行器：重复执行同一请求直接跳过' {
    $request = New-UpgradeRequest 'req-ok' $successScript $null
    $result = Invoke-Child $harnessScript @($request)
    Assert-Equal 0 $result.code '跳过时应返回成功'
    Assert-True (($result.output -join "`n") -match '已执行成功') '应输出跳过提示'
}

Test-Case '执行器：脚本失败时记录失败' {
    $request = New-UpgradeRequest 'req-fail' $failureScript $null
    $result = Invoke-Child $harnessScript @($request) -AllowFailure
    Assert-Equal 1 $result.code '失败应返回 1'
    $response = ConvertFrom-Json -InputObject (Read-TextUtf8 (Join-Path (Split-Path -Parent $request) 'result.json'))
    Assert-Equal 'failed' $response.state '结果状态'
    Assert-True ($response.message -match 'failed') '消息应包含脚本结果'
}

Test-Case '执行器：暂存包哈希不符时拒绝' {
    $request = New-UpgradeRequest 'req-hash' $successScript ((('0') * 64) -join '')
    $result = Invoke-Child $harnessScript @($request) -AllowFailure
    Assert-Equal 1 $result.code '应返回 1'
    $response = ConvertFrom-Json -InputObject (Read-TextUtf8 (Join-Path (Split-Path -Parent $request) 'result.json'))
    Assert-Equal 'failed' $response.state '结果状态'
    Assert-True ($response.message -match '哈希') '消息应说明哈希问题'
}

Write-Host '=== 脚本守卫 ===' -ForegroundColor Cyan

Test-Case '安装器：部署脚本、写配置、重复安装保留配置' {
    $installRoot = Join-Path $work 'install-root'
    $installSync = Join-Path $work 'sync-for-install'
    New-Item -ItemType Directory -Path $installSync -Force | Out-Null
    $installArgs = @('-InstallRoot', $installRoot, '-SyncRoot', $installSync, '-KeyFile', $keyPath, '-SkipTask')

    $first = Invoke-Child (Join-Path $deployDir 'Install-Receiver.ps1') $installArgs -AllowFailure
    Assert-Equal 0 $first.code ("首次安装失败：" + ($first.output -join ' | '))
    foreach ($name in @('Handoff-Common.ps1', 'Receive-Release.ps1', 'Invoke-Harness.ps1', 'Upgrade-App.ps1', 'Upgrade-Portal.ps1')) {
        Assert-True (Test-Path -LiteralPath (Join-Path $installRoot "ops\$name")) "缺少已部署脚本：$name"
    }
    Assert-True (Test-Path -LiteralPath (Join-Path $installRoot 'keys\signing.key')) '缺少写入的密钥'
    $config = ConvertFrom-Json -InputObject (Read-TextUtf8 (Join-Path $installRoot 'receiver.json'))
    Assert-Equal $installSync $config.sync_root 'sync_root 应写入配置'
    Assert-Equal (Join-Path $installRoot 'ops\Invoke-Harness.ps1') $config.notify.command[-1] '通知命令应指向已部署的执行器'
    Assert-Equal 45 $config.sync_grace_minutes '同步宽限期默认值'
    Assert-Equal 'command' $config.notify.mode '默认通知模式'

    $second = Invoke-Child (Join-Path $deployDir 'Install-Receiver.ps1') $installArgs -AllowFailure
    Assert-Equal 0 $second.code ("重复安装失败：" + ($second.output -join ' | '))
    Assert-True (($second.output -join "`n") -match '保留原有设置') '重复安装应保留原配置'

    # 已有配置时传入不同 -SyncRoot 只告警、不覆盖
    $otherSync = Join-Path $work 'sync-other'
    New-Item -ItemType Directory -Path $otherSync -Force | Out-Null
    $third = Invoke-Child (Join-Path $deployDir 'Install-Receiver.ps1') @('-InstallRoot', $installRoot, '-SyncRoot', $otherSync, '-KeyFile', $keyPath, '-SkipTask') -AllowFailure
    Assert-Equal 0 $third.code '传入不同同步目录时应成功但保留原配置'
    Assert-True (($third.output -join "`n") -match '不同') '应提示同步目录与现有配置不同'
    $unchanged = ConvertFrom-Json -InputObject (Read-TextUtf8 (Join-Path $installRoot 'receiver.json'))
    Assert-Equal $installSync $unchanged.sync_root '未加 -Force 时不应改写 sync_root'
}

Test-Case '所有脚本语法可解析' {
    $parserErrors = @()
    foreach ($script in @($receiverScript, $publisherScript, $harnessScript, $appUpgradeScript, $portalUpgradeScript, $portalBuildScript, (Join-Path $deployDir 'Install-Receiver.ps1'), (Join-Path $deployDir 'Disable-Receiver.ps1'), (Join-Path $deployDir 'build-windows-release.ps1'))) {
        $tokens = $null
        $errors = $null
        [void][System.Management.Automation.Language.Parser]::ParseFile($script, [ref]$tokens, [ref]$errors)
        foreach ($error in @($errors)) { $parserErrors += "$([IO.Path]::GetFileName($script)): $($error.Message)" }
    }
    Assert-Equal 0 $parserErrors.Count ($parserErrors -join '; ')
}

Test-Case '升级脚本：安装目录缺失时拒绝执行' {
    $emptyRoot = Join-Path $work 'empty-root'
    New-Item -ItemType Directory -Path $emptyRoot -Force | Out-Null
    $appResult = Invoke-Child $appUpgradeScript @('-PackageZip', $appPackage, '-Version', '0.1.41', '-Root', $emptyRoot) -AllowFailure
    Assert-True ($appResult.code -ne 0) '应用升级应失败'
    Assert-True (($appResult.output -join "`n") -match '不完整') '应提示目录不完整'

    $portalResult = Invoke-Child $portalUpgradeScript @('-PackageZip', $portalPackage, '-Version', '0.1.13', '-RuntimeRoot', $emptyRoot) -AllowFailure
    Assert-True ($portalResult.code -ne 0) '外网填写站升级应失败'
}

Write-Host ''
Write-Host "通过：$script:passed    失败：$script:failed" -ForegroundColor ($(if ($script:failed -eq 0) { 'Green' } else { 'Red' }))
if ($script:failed -gt 0) {
    Write-Host '失败明细：' -ForegroundColor Red
    foreach ($failure in $script:failures) { Write-Host "  - $failure" -ForegroundColor Red }
}

if ($Keep) {
    Write-Host "临时目录已保留：$work"
}
else {
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}

if ($script:failed -gt 0) { exit 1 }
exit 0
