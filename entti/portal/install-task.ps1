# Run once as administrator after the private runtime has passed local checks.
param([string]$RuntimeRoot='D:\ENTTI_Form_Runtime')
$ErrorActionPreference='Stop'
$identity=[Security.Principal.WindowsIdentity]::GetCurrent()
if (-not ([Security.Principal.WindowsPrincipal]$identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {throw 'Run this script as administrator'}
$root=(Resolve-Path -LiteralPath $RuntimeRoot).Path
foreach ($file in @('python\python.exe','ops\supervisor.py','shared\portal.json','current.json')) {
  if (-not (Test-Path -LiteralPath (Join-Path $root $file))) {throw "Missing runtime file: $file"}
}
if (Test-Path -LiteralPath "$root\shared\stop.request") {throw 'Remove the explicit maintenance stop request before starting'}
$taskName='ENTTI_Forms_Supervisor'
if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {throw 'Task already exists; inspect it before changing the deployment'}
$action=New-ScheduledTaskAction -Execute "$root\python\python.exe" -Argument ('-s "'+$root+'\ops\supervisor.py"') -WorkingDirectory $root
$startup=New-ScheduledTaskTrigger -AtStartup
$recovery=New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
$settings=New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$principal=New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger @($startup,$recovery) -Settings $settings -Principal $principal -Description 'ENT-TI dedicated form website and tunnel; no PB services' | Out-Null
Start-ScheduledTask -TaskName $taskName
Get-ScheduledTask -TaskName $taskName | Select-Object TaskName,State
