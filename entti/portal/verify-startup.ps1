# Run elevated once to verify and hand over the dedicated runtime to its SYSTEM task.
$ErrorActionPreference='Stop'
$root='D:\ENTTI_Form_Runtime'
$report="$root\shared\startup-verification.json"
try {
  $task=Get-ScheduledTask -TaskName ENTTI_Forms_Supervisor -ErrorAction Stop
  if ($task.Principal.UserId -notin @('SYSTEM','S-1-5-18')) {throw 'Unexpected task principal'}
  if ($task.Actions.Execute -ne "$root\python\python.exe") {throw 'Unexpected task executable'}
  if ($task.Actions.Arguments -ne ('-s "'+$root+'\ops\supervisor.py"')) {throw 'Unexpected task arguments'}
  $old=Get-Content "$root\shared\runtime-status.json" | ConvertFrom-Json
  New-Item "$root\shared\stop.request" -ItemType File -Force | Out-Null
  $deadline=(Get-Date).AddSeconds(40)
  while ((Get-Process -Id $old.supervisor_pid -ErrorAction SilentlyContinue) -and (Get-Date) -lt $deadline) {Start-Sleep -Seconds 1}
  if (Get-Process -Id $old.supervisor_pid -ErrorAction SilentlyContinue) {throw 'Existing supervisor did not stop'}
  Remove-Item -LiteralPath "$root\shared\stop.request"
  Start-ScheduledTask -TaskName ENTTI_Forms_Supervisor
  $deadline=(Get-Date).AddSeconds(40)
  do {
    Start-Sleep -Seconds 2
    $state=Get-Content "$root\shared\runtime-status.json" | ConvertFrom-Json
  } until ($state.supervisor_pid -ne $old.supervisor_pid -or (Get-Date) -ge $deadline)
  if ($state.supervisor_pid -eq $old.supervisor_pid) {throw 'SYSTEM supervisor did not start'}
  $process=Get-CimInstance Win32_Process -Filter "ProcessId=$($state.supervisor_pid)"
  $owner=Invoke-CimMethod -InputObject $process -MethodName GetOwner
  if ($owner.User -ne 'SYSTEM') {throw 'Supervisor is not running as SYSTEM'}
  $task=Get-ScheduledTask -TaskName ENTTI_Forms_Supervisor
  $result=@{ok=$true;task=$task.TaskName;state=[string]$task.State;owner=$owner.User;pid=$state.supervisor_pid;startup_trigger=(@($task.Triggers | Where-Object {$_.CimClass.CimClassName -eq 'MSFT_TaskBootTrigger'}).Count -eq 1);checked_at=(Get-Date).ToUniversalTime().ToString('o')}
  $result | ConvertTo-Json | Set-Content -LiteralPath $report -Encoding UTF8
} catch {
  @{ok=$false;error=$_.Exception.Message;checked_at=(Get-Date).ToUniversalTime().ToString('o')} | ConvertTo-Json | Set-Content -LiteralPath $report -Encoding UTF8
  exit 1
}
