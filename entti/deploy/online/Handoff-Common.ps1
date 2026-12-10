# ENT-TI 自动发布通道 · 公共函数
# 兼容 Windows PowerShell 5.1。发布端与接收端共用，保证哈希、签名与写盘语义一致。

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

Add-Type -AssemblyName System.IO.Compression | Out-Null
Add-Type -AssemblyName System.IO.Compression.FileSystem | Out-Null

function Get-Sha256Hex([string]$Path) {
    (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Read-TextUtf8([string]$Path) {
    [IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8)
}

function Write-TextAtomic([string]$Path, [string]$Text) {
    $full = [IO.Path]::GetFullPath($Path)
    $dir = [IO.Path]::GetDirectoryName($full)
    if (-not (Test-Path -LiteralPath $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
    $temporary = Join-Path $dir ('.' + [IO.Path]::GetFileName($full) + '.' + [guid]::NewGuid().ToString('N') + '.tmp')
    [IO.File]::WriteAllText($temporary, $Text, (New-Object Text.UTF8Encoding($false)))
    try {
        # 同卷重命名是原子覆盖；不用 [IO.File]::Replace（PowerShell 会把 $null 绑定成空字符串）。
        Move-Item -LiteralPath $temporary -Destination $full -Force
    }
    finally {
        if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Force -ErrorAction SilentlyContinue }
    }
}

function Write-JsonAtomic([string]$Path, $Object, [int]$Depth = 10) {
    Write-TextAtomic $Path ((ConvertTo-Json -InputObject $Object -Depth $Depth) + "`n")
}

function ConvertFrom-Hex([string]$Hex) {
    if ($Hex -notmatch '^[0-9a-fA-F]+$' -or ($Hex.Length % 2) -ne 0) {
        throw '密钥必须是偶数长度的十六进制字符串。'
    }
    $bytes = New-Object byte[] ($Hex.Length / 2)
    for ($i = 0; $i -lt $bytes.Length; $i++) {
        $bytes[$i] = [Convert]::ToByte($Hex.Substring($i * 2, 2), 16)
    }
    return , $bytes
}

function Get-HmacSha256Hex([string]$KeyHex, [string]$Path) {
    $key = ConvertFrom-Hex $KeyHex
    $hmac = [System.Security.Cryptography.HMACSHA256]::new($key)
    $stream = [IO.File]::OpenRead($Path)
    try {
        $hash = $hmac.ComputeHash($stream)
    }
    finally {
        $stream.Dispose()
        $hmac.Dispose()
    }
    return ([BitConverter]::ToString($hash) -replace '-', '').ToLowerInvariant()
}

function Test-HexEqual([string]$Left, [string]$Right) {
    if ($null -eq $Left -or $null -eq $Right -or $Left.Length -ne $Right.Length) { return $false }
    $difference = 0
    for ($i = 0; $i -lt $Left.Length; $i++) {
        $difference = $difference -bor ([int][char]$Left[$i] -bxor [int][char]$Right[$i])
    }
    return ($difference -eq 0)
}

function Read-HandoffKey([string]$KeyFile) {
    if (-not (Test-Path -LiteralPath $KeyFile -PathType Leaf)) {
        throw "缺少签名密钥文件：$KeyFile"
    }
    $key = (Read-TextUtf8 $KeyFile).Trim()
    if ($key -notmatch '^[0-9a-fA-F]{64}$') {
        throw "签名密钥格式不正确（应为 64 位十六进制）：$KeyFile"
    }
    return $key.ToLowerInvariant()
}

function New-HandoffKey {
    $bytes = New-Object byte[] 32
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return ([BitConverter]::ToString($bytes) -replace '-', '').ToLowerInvariant()
}

function Get-Health([string]$Url, [int]$TimeoutSec = 6) {
    if ([string]::IsNullOrWhiteSpace($Url)) { return $null }
    try {
        return Invoke-RestMethod -Uri $Url -TimeoutSec $TimeoutSec -UseBasicParsing
    }
    catch {
        return $null
    }
}

function Get-HealthValue($Health, [string]$Name) {
    if ($null -eq $Health) { return $null }
    if ($Health.PSObject.Properties.Name -contains $Name) { return $Health.$Name }
    return $null
}

function Test-InWindow($Window, [datetime]$Now) {
    if ($null -eq $Window) { return $true }
    $startText = [string]$Window.start
    $endText = [string]$Window.end
    if ([string]::IsNullOrWhiteSpace($startText) -or [string]::IsNullOrWhiteSpace($endText)) { return $true }
    $start = [TimeSpan]::Parse($startText)
    $end = [TimeSpan]::Parse($endText)
    $time = $Now.TimeOfDay
    if ($start -le $end) { return ($time -ge $start -and $time -lt $end) }
    return ($time -ge $start -or $time -lt $end)
}

function Resolve-ChildPath([string]$Root, [string]$Relative) {
    $full = [IO.Path]::GetFullPath((Join-Path $Root $Relative))
    $rootFull = [IO.Path]::GetFullPath($Root).TrimEnd('\') + '\'
    if (-not $full.StartsWith($rootFull, [StringComparison]::OrdinalIgnoreCase)) {
        throw "路径越界，拒绝处理：$Relative"
    }
    return $full
}

function Read-ZipText([string]$ZipPath, [string]$EntryName) {
    $zip = [IO.Compression.ZipFile]::OpenRead($ZipPath)
    try {
        $entry = $zip.Entries | Where-Object { $_.FullName -eq $EntryName } | Select-Object -First 1
        if ($null -eq $entry) { return $null }
        $reader = New-Object IO.StreamReader($entry.Open(), [Text.Encoding]::UTF8)
        try { return $reader.ReadToEnd() } finally { $reader.Dispose() }
    }
    finally {
        $zip.Dispose()
    }
}

function Find-ZipEntry([string]$ZipPath, [string]$Pattern) {
    $zip = [IO.Compression.ZipFile]::OpenRead($ZipPath)
    try {
        # 前置逗号防止单元素数组被展开成标量（调用方依赖 .Count）。
        return , @($zip.Entries | Where-Object { $_.FullName -match $Pattern })
    }
    finally {
        $zip.Dispose()
    }
}

function New-ZipFromDirectory([string]$SourceDir, [string]$ZipPath, [switch]$IncludeBaseDirectory) {
    $source = [IO.Path]::GetFullPath($SourceDir).TrimEnd('\')
    $root = if ($IncludeBaseDirectory) { [IO.Path]::GetDirectoryName($source) } else { $source }
    if (Test-Path -LiteralPath $ZipPath) { Remove-Item -LiteralPath $ZipPath -Force }
    $zip = [IO.Compression.ZipFile]::Open($ZipPath, [IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($file in @(Get-ChildItem -LiteralPath $source -Recurse -File | Sort-Object FullName)) {
            # ZIP 规范要求正斜杠；.NET Framework 的 CreateFromDirectory 会写入反斜杠。
            $relative = $file.FullName.Substring($root.Length + 1).Replace('\', '/')
            $entry = $zip.CreateEntry($relative, [IO.Compression.CompressionLevel]::NoCompression)
            $output = $entry.Open()
            try {
                $input = [IO.File]::OpenRead($file.FullName)
                try { $input.CopyTo($output) } finally { $input.Dispose() }
            }
            finally { $output.Dispose() }
        }
    }
    finally {
        $zip.Dispose()
    }
}

function Expand-ZipSubset([string]$ZipPath, [string]$Pattern, [string]$Destination) {
    $zip = [IO.Compression.ZipFile]::OpenRead($ZipPath)
    try {
        foreach ($entry in @($zip.Entries | Where-Object { $_.FullName -match $Pattern })) {
            $name = ($entry.FullName -split '[\\/]')[-1]
            if ([string]::IsNullOrWhiteSpace($name)) { continue }
            $target = Join-Path $Destination $name
            $stream = $entry.Open()
            try {
                $output = [IO.File]::Create($target)
                try { $stream.CopyTo($output) } finally { $output.Dispose() }
            }
            finally {
                $stream.Dispose()
            }
        }
    }
    finally {
        $zip.Dispose()
    }
}

function Write-HandoffLog([string]$LogPath, [string]$Message) {
    if ([string]::IsNullOrWhiteSpace($LogPath)) { return }
    $line = '{0} {1}' -f (Get-Date).ToString('yyyy-MM-dd HH:mm:ss'), $Message
    $dir = [IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($LogPath))
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    Add-Content -LiteralPath $LogPath -Value $line -Encoding UTF8
}

function Update-ComposeImageTags([string]$Text, [string]$Tag) {
    if ($Tag -notmatch '^\d+\.\d+\.\d+$') { throw "镜像标签格式不正确：$Tag" }
    $evaluator = [System.Text.RegularExpressions.MatchEvaluator] {
        param($match)
        return $match.Groups[1].Value + $Tag
    }
    $result = [regex]::Replace($Text, '(?m)^(\s*image:\s*entti-api:)[^\s#]+', $evaluator)
    $result = [regex]::Replace($result, '(?m)^(\s*image:\s*entti-web:)[^\s#]+', $evaluator)
    foreach ($name in @('entti-api', 'entti-web')) {
        $pattern = "(?m)^\s*image:\s*$name`:$([regex]::Escape($Tag))(\s|#|$)"
        if ($result -notmatch $pattern) {
            throw "未能正确改写 compose.yml 中的 $name 镜像标签，已停止。"
        }
    }
    return $result
}

function Invoke-DockerChecked([string[]]$Arguments) {
    & docker @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Docker 操作失败（退出码 $LASTEXITCODE）：docker $($Arguments -join ' ')"
    }
}

function Wait-ServiceVersion([string]$Url, [string]$Version, [string]$FormVersion, [int]$TimeoutSeconds = 180) {
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $last = $null
    while ((Get-Date) -lt $deadline) {
        $last = Get-Health $Url
        $currentVersion = Get-HealthValue $last 'version'
        $currentForm = Get-HealthValue $last 'form_version'
        if ($currentVersion -eq $Version) {
            if ([string]::IsNullOrWhiteSpace($FormVersion) -or $currentForm -eq $FormVersion) { return $last }
        }
        Start-Sleep -Seconds 3
    }
    $shown = if ($null -eq $last) { '无响应' } else { "version=$((Get-HealthValue $last 'version')) form_version=$((Get-HealthValue $last 'form_version'))" }
    throw "服务未在 $TimeoutSeconds 秒内达到目标版本 $Version / $FormVersion（当前：$shown）。"
}

function Wait-ServiceVersionChangedFrom([string]$Url, [string]$OldVersion, [int]$TimeoutSeconds = 120) {
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        $health = Get-Health $Url
        if ($null -ne $health -and (Get-HealthValue $health 'version') -ne $OldVersion) { return $health }
        Start-Sleep -Seconds 3
    }
    return $null
}
