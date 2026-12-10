# 部署机：扫描坚果云发布目录，校验签名与哈希，在维护窗口内生成升级任务交给 Harness。
#
# 手动运行一次：
#   powershell -ExecutionPolicy Bypass -File Receive-Release.ps1 -Config D:\ENTTI_Handoff\receiver.json
# 演练（不复制、不通知，只输出判断）：
#   ... -DryRun -Now "2026-12-11 03:00"

param(
    [Parameter(Mandatory = $true)][string]$Config,
    [switch]$DryRun,
    [datetime]$Now,
    [string]$HealthOverride
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. "$PSScriptRoot/Handoff-Common.ps1"

function ConvertTo-PlainData($Value) {
    if ($null -eq $Value) { return $null }
    if ($Value -is [string] -or $Value -is [ValueType]) { return $Value }
    if ($Value -is [System.Management.Automation.PSCustomObject]) {
        $result = @{}
        foreach ($property in $Value.PSObject.Properties) {
            $result[$property.Name] = ConvertTo-PlainData $property.Value
        }
        return $result
    }
    if ($Value -is [System.Collections.IDictionary]) {
        $result = @{}
        foreach ($key in @($Value.Keys)) { $result[$key] = ConvertTo-PlainData $Value[$key] }
        return $result
    }
    if ($Value -is [System.Collections.IEnumerable]) {
        return , @($Value | ForEach-Object { ConvertTo-PlainData $_ })
    }
    return $Value
}

function Get-DataValue($Data, [string]$Name) {
    if ($null -eq $Data) { return $null }
    if ($Data -is [System.Collections.IDictionary]) {
        if ($Data.Contains($Name)) { return $Data[$Name] }
        return $null
    }
    if ($Data.PSObject.Properties.Name -contains $Name) { return $Data.$Name }
    return $null
}

function New-ArtifactState($Artifact) {
    return @{
        kind         = [string]$Artifact.kind
        version      = [string]$Artifact.version
        form_version = [string]$Artifact.form_version
        file         = [string]$Artifact.file
        sha256       = [string]$Artifact.sha256
        state        = 'new'
        attempts     = 0
        submitted_at = $null
        applied_at   = $null
        last_error   = $null
    }
}

function Invoke-NotifyCommand($Command, [string]$RequestPath) {
    $parts = @($Command)
    if ($parts.Count -eq 0 -or [string]::IsNullOrWhiteSpace([string]$parts[0])) { return $false }
    $executable = [string]$parts[0]
    $rest = @($parts | Select-Object -Skip 1)
    # 丢弃通知程序的输出，避免与布尔返回值混在同一个管道里；stderr 也不应打断接收器。
    $previous = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $null = & $executable @rest $RequestPath 2>&1
    }
    finally {
        $ErrorActionPreference = $previous
    }
    return ($LASTEXITCODE -eq 0)
}

function Get-HealthForKind([string]$Kind, $Override) {
    if ($null -ne $Override -and $Override.Contains($Kind)) { return $Override[$Kind] }
    $section = Get-DataValue $script:Settings $Kind
    $url = [string](Get-DataValue $section 'health_url')
    return Get-Health $url
}

function Get-PortalCurrentRelease {
    $portalConfig = Get-DataValue $script:Settings 'portal'
    $runtimeRoot = [string](Get-DataValue $portalConfig 'runtime_root')
    if ([string]::IsNullOrWhiteSpace($runtimeRoot)) { return $null }
    $currentPath = Join-Path $runtimeRoot 'current.json'
    if (-not (Test-Path -LiteralPath $currentPath -PathType Leaf)) { return $null }
    try {
        $current = ConvertFrom-Json -InputObject (Read-TextUtf8 $currentPath)
        return [string]$current.release
    }
    catch {
        return $null
    }
}

function Get-AppliedState([string]$Kind, $Artifact, $Health) {
    if ($null -eq $Health) { return $false }
    $ok = Get-DataValue $Health 'ok'
    if ($Kind -eq 'app') {
        $version = Get-DataValue $Health 'version'
        $form = Get-DataValue $Health 'form_version'
        return ($version -eq [string]$Artifact.version -and $form -eq [string]$Artifact.form_version)
    }
    if ($Kind -eq 'portal') {
        # 外网填写站的 /health 不含发布版本，优先看本机 current.json（与运行目录同机）。
        $currentRelease = Get-PortalCurrentRelease
        if ($null -ne $currentRelease) {
            return ($currentRelease -eq ('entti-forms-v' + [string]$Artifact.version))
        }
        $form = Get-DataValue $Health 'form_version'
        $service = Get-DataValue $Health 'service'
        if ($ok -ne $true -and $service -ne 'entti-forms') { return $false }
        return ($form -eq [string]$Artifact.form_version)
    }
    return $false
}

$script:Settings = ConvertTo-PlainData (ConvertFrom-Json -InputObject (Read-TextUtf8 $Config))
$syncRoot = [string](Get-DataValue $script:Settings 'sync_root')
$keyFile = [string](Get-DataValue $script:Settings 'key_file')
if ([string]::IsNullOrWhiteSpace($syncRoot)) { throw '配置文件缺少 sync_root。' }
if ([string]::IsNullOrWhiteSpace($keyFile)) { throw '配置文件缺少 key_file。' }

$releaseRoot = Join-Path $syncRoot 'releases'
$statusRoot = Join-Path $syncRoot '_status'
$stateRoot = [string](Get-DataValue $script:Settings 'state')
$inboxRoot = [string](Get-DataValue $script:Settings 'inbox')
$logsRoot = [string](Get-DataValue $script:Settings 'logs')
$logPath = if ($logsRoot) { Join-Path $logsRoot 'receiver.log' } else { $null }
$graceSetting = Get-DataValue $script:Settings 'sync_grace_minutes'
$graceMinutes = if ($graceSetting) { [double]$graceSetting } else { 45 }
$maxAgeSetting = Get-DataValue $script:Settings 'max_notify_age_hours'
$maxNotifyAgeHours = if ($maxAgeSetting) { [double]$maxAgeSetting } else { 24 }
$notifyConfig = Get-DataValue $script:Settings 'notify'
$notifyModeValue = [string](Get-DataValue $notifyConfig 'mode')
$notifyMode = if ($notifyModeValue) { $notifyModeValue } else { 'queue' }
$notifyCommand = Get-DataValue $notifyConfig 'command'

# 未传入 -Now 时，[datetime] 参数并不会自动取 [datetime]::MinValue，而是 $null；
# 二者都要兜住，否则后面的 $Now.ToString('o') 会抛 InvokeMethodOnNull。
if ($null -eq $Now -or $Now -eq [datetime]::MinValue) { $Now = Get-Date }
if (-not $DryRun) {
    foreach ($dir in @($stateRoot, $inboxRoot)) {
        if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    }
    if (-not (Test-Path -LiteralPath $statusRoot)) { New-Item -ItemType Directory -Path $statusRoot -Force | Out-Null }
}

$key = Read-HandoffKey $keyFile

$healthOverrideData = $null
if ($HealthOverride) {
    $healthOverrideData = ConvertTo-PlainData (ConvertFrom-Json -InputObject (Read-TextUtf8 $HealthOverride))
}

# 单实例锁：计划任务已设置 IgnoreNew，这里再兜一层。
$lock = $null
if (-not $DryRun) {
    $lockPath = Join-Path $stateRoot 'receiver.lock'
    try {
        $lock = [IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'None')
    }
    catch {
        Write-HandoffLog $logPath '另一个接收器实例正在运行，本次跳过。'
        return
    }
}

$kindOrder = @{ app = 0; portal = 1 }

try {
    if (-not (Test-Path -LiteralPath $releaseRoot)) {
        Write-HandoffLog $logPath "同步目录尚未出现：$releaseRoot"
        return
    }

    foreach ($releaseDir in (Get-ChildItem -LiteralPath $releaseRoot -Directory | Sort-Object Name)) {
        if (-not (Test-Path -LiteralPath (Join-Path $releaseDir.FullName 'READY'))) { continue }

        $id = $releaseDir.Name
        $releasePath = Join-Path $releaseDir.FullName 'release.json'
        $signaturePath = "$releasePath.sig"
        $statePath = Join-Path $stateRoot "$id.json"
        $statusPath = Join-Path $statusRoot "$id.json"

        $status = [ordered]@{
            id         = $id
            state      = 'new'
            updated_at = $Now.ToString('o')
            message    = ''
            dry_run    = [bool]$DryRun
            artifacts  = @()
        }

        if (-not (Test-Path -LiteralPath $releasePath -PathType Leaf) -or
            -not (Test-Path -LiteralPath $signaturePath -PathType Leaf)) {
            $status.state = 'rejected'
            $status.message = '缺少 release.json 或签名文件'
            Write-JsonAtomic $statusPath $status
            continue
        }

        $expectedSignature = (Read-TextUtf8 $signaturePath).Trim()
        $actualSignature = Get-HmacSha256Hex $key $releasePath
        if (-not (Test-HexEqual $expectedSignature $actualSignature)) {
            $status.state = 'rejected'
            $status.message = '签名不匹配，拒绝处理'
            Write-JsonAtomic $statusPath $status
            Write-HandoffLog $logPath "$id 签名不匹配，已拒绝。"
            continue
        }

        $release = ConvertTo-PlainData (ConvertFrom-Json -InputObject (Read-TextUtf8 $releasePath))
        $releaseHash = Get-Sha256Hex $releasePath

        $state = $null
        if (Test-Path -LiteralPath $statePath -PathType Leaf) {
            $state = ConvertTo-PlainData (ConvertFrom-Json -InputObject (Read-TextUtf8 $statePath))
        }
        if ($null -eq $state -or (Get-DataValue $state 'release_sha256') -ne $releaseHash) {
            $state = @{
                id             = $id
                release_sha256 = $releaseHash
                state          = 'new'
                artifacts      = @{}
                notified_at    = $null
                last_error     = $null
                updated_at     = $Now.ToString('o')
            }
        }

        $artifacts = @((Get-DataValue $release 'artifacts') | Sort-Object { $kindOrder[[string]$_.kind] })
        if ($artifacts.Count -eq 0) {
            $status.state = 'rejected'
            $status.message = '发布清单没有产物'
            Write-JsonAtomic $statusPath $status
            continue
        }

        # --- 校验同步完整性与哈希 ---
        $syncing = $false
        $broken = $null
        foreach ($artifact in $artifacts) {
            $fileName = [string]$artifact.file
            $filePath = Join-Path $releaseDir.FullName $fileName
            if (-not (Test-Path -LiteralPath $filePath -PathType Leaf)) {
                $syncing = $true
                break
            }
            $size = (Get-Item -LiteralPath $filePath).Length
            $sameSize = ($size -eq [long]$artifact.bytes)
            $sameHash = $false
            if ($sameSize) { $sameHash = Test-HexEqual (Get-Sha256Hex $filePath) ([string]$artifact.sha256) }
            if (-not $sameSize -or -not $sameHash) {
                $ageMinutes = ($Now - (Get-Item -LiteralPath $filePath).LastWriteTime).TotalMinutes
                if ($ageMinutes -lt $graceMinutes) { $syncing = $true; break }
                $broken = "文件校验失败：$fileName"
                break
            }
        }
        if ($syncing) {
            $status.state = 'syncing'
            $status.message = '发布包仍在同步，等待下一轮'
            if ($state.state -ne 'syncing') { $state.state = 'syncing' }
        }
        elseif ($null -ne $broken) {
            $status.state = 'rejected'
            $status.message = $broken
            $state.state = 'rejected'
            $state.last_error = $broken
        }
        else {
            if ($state.state -in @('new', 'syncing')) { $state.state = 'verified' }
        }

        if ($status.state -in @('syncing', 'rejected')) {
            Write-JsonAtomic $statusPath $status
            if (-not $DryRun) {
                $state.updated_at = $Now.ToString('o')
                Write-JsonAtomic $statePath $state
            }
            continue
        }

        # --- 逐产物判断提交 ---
        $appHealth = Get-HealthForKind 'app' $healthOverrideData
        $portalHealth = Get-HealthForKind 'portal' $healthOverrideData
        $waitingWindow = $false
        $waitingDependency = $false
        $wouldSubmit = $false
        $submittedNow = $false

        foreach ($artifact in $artifacts) {
            $kind = [string]$artifact.kind
            if (-not $state.artifacts.ContainsKey($kind)) {
                $state.artifacts[$kind] = New-ArtifactState $artifact
            }
            $artifactState = $state.artifacts[$kind]

            $health = if ($kind -eq 'app') { $appHealth } else { $portalHealth }
            # 目标版本可能在上一次运行、人工操作或状态文件丢失后已经生效，先核对再决定是否提交。
            if ($artifactState.state -notin @('applied', 'failed') -and (Get-AppliedState $kind $artifact $health)) {
                $artifactState.state = 'applied'
                $artifactState.applied_at = $Now.ToString('o')
            }

            if ($artifactState.state -in @('submitted', 'queued', 'applied', 'failed')) { continue }

            $requires = Get-DataValue $artifact 'requires'
            if ($null -ne $requires) {
                $dependencyMet = $true
                foreach ($depKind in @($requires.Keys)) {
                    $neededVersion = [string]$requires[$depKind]
                    $depHealth = Get-HealthForKind ([string]$depKind) $healthOverrideData
                    $actualVersion = Get-DataValue $depHealth 'version'
                    if ($actualVersion -ne $neededVersion) { $dependencyMet = $false }
                }
                if (-not $dependencyMet) {
                    $waitingDependency = $true
                    continue
                }
            }

            if (-not (Test-InWindow (Get-DataValue $release 'window') $Now)) {
                $waitingWindow = $true
                continue
            }

            if ($DryRun) {
                $wouldSubmit = $true
                $artifactState.state = 'would_submit'
                $status.artifacts += [ordered]@{
                    kind = $kind; version = [string]$artifact.version; file = [string]$artifact.file
                    state = 'would_submit'
                }
                continue
            }

            # --- 暂存与通知 ---
            $stageDir = Join-Path $inboxRoot $id
            if (-not (Test-Path -LiteralPath $stageDir)) { New-Item -ItemType Directory -Path $stageDir -Force | Out-Null }
            $stagedPath = Join-Path $stageDir ([string]$artifact.file)
            if (-not (Test-Path -LiteralPath $stagedPath -PathType Leaf) -or
                -not (Test-HexEqual (Get-Sha256Hex $stagedPath) ([string]$artifact.sha256))) {
                Copy-Item -LiteralPath (Join-Path $releaseDir.FullName ([string]$artifact.file)) -Destination $stagedPath -Force
                if (-not (Test-HexEqual (Get-Sha256Hex $stagedPath) ([string]$artifact.sha256))) {
                    throw "暂存后校验失败：$stagedPath"
                }
            }

            # 包内自带执行脚本（ops\*.ps1）时优先用包内的，安装时布下的副本作为回退。
            $scriptName = if ($kind -eq 'app') { 'Upgrade-App.ps1' } else { 'Upgrade-Portal.ps1' }
            $opsDir = Join-Path $stageDir 'ops'
            if (-not (Test-Path -LiteralPath (Join-Path $opsDir $scriptName))) {
                New-Item -ItemType Directory -Path $opsDir -Force | Out-Null
                Expand-ZipSubset $stagedPath '(^|/)ops/[^/]+\.ps1$' $opsDir
            }
            $packagedScript = Join-Path $opsDir $scriptName
            $upgradeScript = if (Test-Path -LiteralPath $packagedScript -PathType Leaf) {
                $packagedScript
            }
            elseif ($kind -eq 'app') {
                $packagedScript
            }
            else {
                $portalSection = Get-DataValue $script:Settings 'portal'
                [string](Get-DataValue $portalSection 'upgrade_script')
            }
            if ([string]::IsNullOrWhiteSpace($upgradeScript) -or -not (Test-Path -LiteralPath $upgradeScript -PathType Leaf)) {
                throw "找不到升级脚本：$upgradeScript"
            }

            $command = if ($kind -eq 'app') {
                "powershell -NoProfile -ExecutionPolicy Bypass -File `"$upgradeScript`" -PackageZip `"$stagedPath`" -Version $($artifact.version)"
            }
            else {
                "powershell -NoProfile -ExecutionPolicy Bypass -File `"$upgradeScript`" -PackageZip `"$stagedPath`" -Version $($artifact.version)"
            }

            $request = [ordered]@{
                format           = 'entti-upgrade-request/1'
                release_id       = $id
                artifact         = $kind
                version          = [string]$artifact.version
                form_version     = [string]$artifact.form_version
                window           = Get-DataValue $release 'window'
                staged_package   = $stagedPath
                package_sha256   = [string]$artifact.sha256
                package_bytes    = [long]$artifact.bytes
                upgrade_script   = $upgradeScript
                command          = $command
                requires         = Get-DataValue $artifact 'requires'
                verify           = [string](Get-DataValue (Get-DataValue $script:Settings $kind) 'health_url')
                created_at       = $Now.ToString('o')
            }
            Write-JsonAtomic (Join-Path $stageDir "$kind.request.json") $request
            $requestMarkdown = @(
                "# ENT-TI 自动升级任务 · $kind v$($artifact.version)",
                '',
                "- 发布编号：$id",
                "- 目标表单版本：$($artifact.form_version)",
                "- 升级包：``$stagedPath``",
                "- 维护窗口：$((Get-DataValue $release 'window').start) - $((Get-DataValue $release 'window').end)",
                '',
                '## 执行命令',
                '',
                '```powershell',
                $command,
                '```',
                '',
                '## 验收',
                '',
                "- 请求健康接口：``$($request.verify)``",
                "- 应用应返回 version=$($artifact.version)、form_version=$($artifact.form_version)；外网填写站应返回 form_version=$($artifact.form_version)。",
                '',
                '执行前请确认 Docker Desktop 与 ENT-TI 容器正常；脚本会自行停写、备份、切换并回滚。',
                '完成后请在任务目录写入 result.json（例如 {"state":"applied","message":"..."} ）。',
                ''
            ) -join "`n"
            Write-TextAtomic (Join-Path $stageDir "$kind.request.md") $requestMarkdown

            if ($notifyMode -eq 'command') {
                try {
                    $ok = Invoke-NotifyCommand $notifyCommand (Join-Path $stageDir "$kind.request.md")
                }
                catch {
                    $ok = $false
                    $artifactState.last_error = $_.Exception.Message
                }
                if ($ok) {
                    $artifactState.state = 'submitted'
                    $artifactState.submitted_at = $Now.ToString('o')
                    $artifactState.attempts = 0
                    $submittedNow = $true
                    Write-HandoffLog $logPath "$id $kind v$($artifact.version) 已通知 Harness。"
                }
                else {
                    $artifactState.attempts = [int]$artifactState.attempts + 1
                    $artifactState.last_error = '通知 Harness 失败'
                    $firstFailure = Get-DataValue $state 'first_failure_at'
                    if ($null -eq $firstFailure) { $state.first_failure_at = $Now.ToString('o') }
                    else {
                        $failedAge = ($Now - [datetime]::Parse([string]$firstFailure)).TotalHours
                        if ($failedAge -gt $maxNotifyAgeHours) { $artifactState.state = 'failed' }
                        else { $artifactState.state = 'notify_failed' }
                    }
                    if ($artifactState.state -ne 'failed') { $artifactState.state = 'notify_failed' }
                    Write-HandoffLog $logPath "$id $kind 通知失败（第 $($artifactState.attempts) 次）。"
                }
            }
            else {
                $artifactState.state = 'queued'
                $artifactState.submitted_at = $Now.ToString('o')
                Write-HandoffLog $logPath "$id $kind v$($artifact.version) 已放入 Inbox，等待 Harness 轮询。"
            }
        }

        # --- 汇总状态 ---
        $allArtifactStates = @($artifacts | ForEach-Object { $state.artifacts[[string]$_.kind].state })
        if (@($allArtifactStates | Where-Object { $_ -eq 'failed' }).Count -gt 0) {
            $state.state = 'failed'
            $status.message = '通知连续失败，已停止重试'
        }
        elseif (@($allArtifactStates | Where-Object { $_ -ne 'applied' }).Count -eq 0) {
            $state.state = 'applied'
            $status.message = '全部产物已生效'
        }
        elseif (@($allArtifactStates | Where-Object { $_ -in @('submitted', 'queued') }).Count -gt 0) {
            $state.state = 'submitted'
            $status.message = '已提交，等待健康检查确认'
        }
        elseif (@($allArtifactStates | Where-Object { $_ -eq 'notify_failed' }).Count -gt 0) {
            $state.state = 'notify_failed'
            $status.message = '通知 Harness 失败，下一轮重试'
        }
        elseif ($waitingDependency) {
            $state.state = 'waiting_dependency'
            $status.message = '等待前置版本生效'
        }
        elseif ($wouldSubmit) {
            $state.state = 'would_submit'
            $status.message = '演练：窗口内将提交'
        }
        elseif ($waitingWindow) {
            $state.state = 'waiting_window'
            $status.message = '已校验，等待维护窗口'
        }
        else {
            $state.state = 'verified'
        }

        $status.state = $state.state
        $status.artifacts = @($artifacts | ForEach-Object {
                $artifactState = $state.artifacts[[string]$_.kind]
                [ordered]@{
                    kind         = [string]$_.kind
                    version      = [string]$_.version
                    form_version = [string]$_.form_version
                    state        = $artifactState.state
                    submitted_at = $artifactState.submitted_at
                    applied_at   = $artifactState.applied_at
                    attempts     = $artifactState.attempts
                    error        = $artifactState.last_error
                }
            })
        $state.updated_at = $Now.ToString('o')
        Write-JsonAtomic $statusPath $status
        if (-not $DryRun) { Write-JsonAtomic $statePath $state }
        Write-HandoffLog $logPath "$id => $($state.state) $($status.message)"
    }
}
finally {
    if ($null -ne $lock) { $lock.Dispose() }
}
