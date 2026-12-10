$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$log=Join-Path $root 'reports/logon.txt'
try {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        $candidates=@("$env:ProgramFiles\Docker\Docker\resources\bin", "$env:LOCALAPPDATA\Programs\DockerDesktop\resources\bin")
        foreach ($dir in $candidates) { if (Test-Path -LiteralPath "$dir/docker.exe") { $env:Path=$dir+';'+$env:Path; break } }
    }
    for ($i=0; $i -lt 60; $i++) {
        $ErrorActionPreference='Continue'
        $null=& docker info --format '{{.OSType}}' 2>$null
        $ready=($LASTEXITCODE -eq 0)
        $ErrorActionPreference='Stop'
        if ($ready) {
            & "$PSScriptRoot/Manage.ps1" -Action Start -Root $root *> $log
            exit $LASTEXITCODE
        }
        Start-Sleep -Seconds 5
    }
    'Docker did not become ready within the startup window. Start Docker Desktop then run 02-Start.cmd.' | Set-Content -LiteralPath $log
} catch { $_.Exception.Message | Set-Content -LiteralPath $log; exit 1 }
