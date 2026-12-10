$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
function Write-Utf8([string]$Path, [string]$Text) {
    [IO.File]::WriteAllText($Path, $Text, (New-Object Text.UTF8Encoding($false)))
}
function Invoke-Docker([string[]]$Arguments) {
    & docker @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Docker 操作失败（退出码 $LASTEXITCODE）。请检查 Docker Desktop 状态。" }
}
function Assert-Docker {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw '请先安装并启动 Docker Desktop（WSL 2 / Linux 容器），然后重新双击本脚本。详见操作手册。' }
    if ($env:DOCKER_HOST) { throw '请清除 DOCKER_HOST 覆盖设置，避免误操作远程 Docker。' }
    $endpoint=& docker context inspect --format '{{.Endpoints.docker.Host}}'
    if ($LASTEXITCODE -ne 0 -or $endpoint -notlike 'npipe:////./pipe/*') { throw '只能连接本机 Windows Docker Desktop，拒绝远程 Docker 上下文。' }
    $info = & docker info --format '{{.OSType}}/{{.Architecture}}' 2>$null
    if ($LASTEXITCODE -ne 0 -or $info -notin @('linux/x86_64','linux/amd64')) { throw 'Docker 必须已启动且运行 x64 Linux 容器。' }
    $v = & docker compose version --short
    if ($LASTEXITCODE -ne 0 -or [version]($v.TrimStart('v').Split('-')[0]) -lt [version]'2.20.0') { throw '需要 Docker Compose 2.20 或更新版本。' }
}
function Assert-Package([string]$Root) {
    $manifest = Join-Path $Root 'SHA256SUMS.txt'
    foreach ($line in Get-Content -LiteralPath $manifest -Encoding UTF8) {
        if ($line -notmatch '^([0-9a-f]{64})  (.+)$') { throw '包校验清单格式不正确。' }
        $digest=$Matches[1]; $rel=$Matches[2]
        $p=[IO.Path]::GetFullPath((Join-Path $Root $rel))
        if (-not $p.StartsWith($Root.TrimEnd('\')+'\',[StringComparison]::OrdinalIgnoreCase)) { throw '包清单含越界路径。' }
        if ((Get-FileHash -LiteralPath $p -Algorithm SHA256).Hash.ToLower() -ne $digest) { throw "迁移包文件校验失败：$rel" }
    }
}
function Assert-PlainPath([string]$Path) {
    $p = Get-Item -LiteralPath $Path -Force
    while ($null -ne $p) {
        if ($p.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw '源或目标含链接/联接目录，请使用真实本地目录或普通 NAS 共享目录。' }
        $p = $p.Parent
    }
}
function Get-TreeManifest([string]$Root) {
    Assert-PlainPath $Root
    $records = New-Object 'System.Collections.Generic.List[object]'
    foreach ($group in @('data','videos','inbox','export')) {
        $dir=Join-Path $Root $group
        if (-not (Test-Path -LiteralPath $dir -PathType Container)) { throw "缺少 $group 目录。请选择包含四个子目录的 ENT-TI 根目录。" }
        $items=@(Get-Item -LiteralPath $dir -Force) + @(Get-ChildItem -LiteralPath $dir -Recurse -Force)
        foreach ($item in $items) {
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw '数据中含链接/联接，停止迁移以免漏文件。' }
            $rel=$item.FullName.Substring($Root.TrimEnd('\').Length+1).Replace('\','/')
            if ($item.PSIsContainer) {
                $records.Add([pscustomobject]@{path=$rel;kind='dir';size=0;sha256=''})
            } else {
                Write-Progress -Activity '逐文件计算 SHA256（大视频耗时较长）' -Status "已检查 $($records.Count) 项"
                $len=$item.Length; $time=$item.LastWriteTimeUtc
                $sha=(Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash.ToLower()
                $item.Refresh()
                if ($len -ne $item.Length -or $time -ne $item.LastWriteTimeUtc) { throw '源文件正在改变；确认 NAS 和共享目录写入均已停止。' }
                $records.Add([pscustomobject]@{path=$rel;kind='file';size=$len;sha256=$sha})
            }
        }
    }
    Write-Progress -Activity '逐文件计算 SHA256（大视频耗时较长）' -Completed
    return $records.ToArray()
}
function Compare-Tree($Before, $After) {
    $a=@{}; $b=@{}
    foreach ($r in $Before) { if ($a.ContainsKey($r.path)) { throw '发现大小写冲突路径，不能无损迁移到 Windows。' }; $a[$r.path]=$r }
    foreach ($r in $After) { if ($b.ContainsKey($r.path)) { throw '目标路径重复。' }; $b[$r.path]=$r }
    if ($a.Count -ne $b.Count) { throw '文件或目录数量不一致，迁移未通过。' }
    foreach ($key in $a.Keys) {
        if (-not $b.ContainsKey($key) -or $a[$key].kind -ne $b[$key].kind -or $a[$key].size -ne $b[$key].size -or $a[$key].sha256 -ne $b[$key].sha256) { throw '文件内容校验不一致，禁止启动。请保留 reports 供本地排查。' }
    }
}
function Copy-Tree([string]$Source, [string]$Destination, [string]$Log) {
    & robocopy $Source $Destination /E /COPY:DAT /DCOPY:DAT /Z /R:2 /W:2 /XJ /NP /NFL /NDL /NJH /NJS "/UNILOG:$Log" | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "数据复制失败，详见本机日志 $Log。源文件未删除。" }
}
function Set-ComposeContext([string]$Root) {
    foreach ($name in @('ENTTI_ADMIN_TOKEN','ENTTI_PORTAL_SITE_ID','ENTTI_PORTAL_KEY')) { [Environment]::SetEnvironmentVariable($name,$null,'Process') }
    $state=Get-Content -LiteralPath (Join-Path $Root 'migration.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    $script:ComposeArgs=@('compose','--project-name',$state.project,'--project-directory',$Root,'--env-file',(Join-Path $Root '.env.nas'),'-f',(Join-Path $Root 'compose.yml'))
    return $state
}
function Invoke-Compose([string[]]$Arguments) { Invoke-Docker ($script:ComposeArgs+$Arguments) }
function Wait-Health([int]$Port,[string]$Address='127.0.0.1') {
    for ($i=0; $i -lt 40; $i++) {
        try {
            $health=Invoke-RestMethod -Uri "http://${Address}:$Port/api/health" -TimeoutSec 3
            if ($health.ok -and $health.version -eq '0.1.34') { return }
        } catch { }
        Start-Sleep -Seconds 2
    }
    throw '服务未通过健康检查。请检查 Docker 和该目录下的容器日志。'
}
function Invoke-StoreAudit([string]$Root,[string]$Output,[switch]$Compare,[switch]$Quick) {
    $scriptFile=Join-Path $Root 'ops/audit_store.py'
    $auditArgs=@('run','--rm','--network','none','--user','1069:100','--mount',"type=bind,source=$Root/storage,target=/store",'--mount',"type=bind,source=$Root/reports,target=/reports",'--mount',"type=bind,source=$scriptFile,target=/audit.py,readonly",'entti-api:0.1.34','python','/audit.py','--output',"/reports/$Output")
    if ($Compare) { $auditArgs+=@('--baseline','/reports/before.json') }
    if ($Quick) { $auditArgs+='--quick' }
    Invoke-Docker $auditArgs
}
