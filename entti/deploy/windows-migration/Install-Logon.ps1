. "$PSScriptRoot/Common.ps1"
try {
    $root=Split-Path -Parent $PSScriptRoot
    $state=Set-ComposeContext $root
    if ($state.status -ne 'verified-local') { throw '请先完成部署。' }
    $startup=[Environment]::GetFolderPath('Startup')
    $file=Join-Path $startup ('ENTTI-'+$state.project+'.lnk')
    if (Test-Path -LiteralPath $file) { throw '此实例的登录启动快捷方式已存在。' }
    $link=(New-Object -ComObject WScript.Shell).CreateShortcut($file)
    $link.TargetPath="$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
    $link.Arguments='-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "'+$PSScriptRoot+'\Logon.ps1"'
    $link.WorkingDirectory=$root
    $link.WindowStyle=7
    $link.Save()
    Write-Host '已添加当前用户登录启动。请另在 Docker Desktop 勾选登录时启动，并关闭电脑睡眠。此功能不等于无人登录开机服务。'
} catch { Write-Host $_.Exception.Message -ForegroundColor Red; exit 1 }
