param(
    [Parameter(Mandatory=$true)][string]$Python,
    [Parameter(Mandatory=$true)][string]$Config,
    [int]$Port = 18087
)
$ErrorActionPreference = 'Stop'
$releaseRoot = Split-Path $PSScriptRoot -Parent
$pythonPath = (Resolve-Path -LiteralPath $Python).Path
$configPath = (Resolve-Path -LiteralPath $Config).Path
$env:PYTHONPATH = "$releaseRoot\backend;$releaseRoot"
Set-Location -LiteralPath $releaseRoot
& $pythonPath -m portal.run --config $configPath --port $Port
exit $LASTEXITCODE
