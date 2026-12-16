# Register the SYSTEM FPS helper task (TerminalDeckFpsHelper) that runs
# pc\fps_helper.py as NT AUTHORITY\SYSTEM, so PresentMon can start its ETW
# trace session (the user-session task-launched daemon cannot on this build).
# Run from an elevated PowerShell:
#   powershell -NoProfile -ExecutionPolicy Bypass -File install_fps_task.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File install_fps_task.ps1 -Uninstall
param(
  [string]$TaskName = 'TerminalDeckFpsHelper',
  [string]$DaemonTaskName = 'TerminalDeckDaemon',
  [string]$Python = '',
  [switch]$Uninstall,
  [switch]$NoRestartDaemon
)
$ErrorActionPreference = 'Stop'
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$helper = Join-Path $dir 'fps_helper.py'
if (-not $Python) {
  $cands = @()
  if ($env:TERMINAL_DECK_PYTHON) { $cands += $env:TERMINAL_DECK_PYTHON }
  $cands += (Join-Path $dir '..\runtime\python\python.exe')
  $cands += (Join-Path $dir 'runtime\python\python.exe')
  $cands += (Join-Path $env:USERPROFILE '.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe')
  $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
  if ($cmd) { $cands += $cmd.Source }
  foreach ($c in $cands) { if ($c -and (Test-Path -LiteralPath $c)) { $Python = $c; break } }
}
$pythonw = Join-Path (Split-Path -Parent $Python) 'pythonw.exe'
$runtime = Join-Path $dir 'runtime'
if (-not (Test-Path -LiteralPath $runtime)) { New-Item -ItemType Directory -Path $runtime | Out-Null }
$log = Join-Path $runtime 'install_fps_task.log'
function Log([string]$m) {
  $line = (Get-Date -Format 'HH:mm:ss') + ' ' + $m
  try { [System.IO.File]::AppendAllText($log, $line + "`n", (New-Object System.Text.UTF8Encoding($false))) } catch {}
}
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
Log ("admin=" + $isAdmin)
if (-not $isAdmin) { throw 'Run this script from an elevated PowerShell (Administrator).' }

if ($Uninstall) {
  Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
  Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
  Log 'uninstalled'
  Write-Output 'FPS helper task uninstalled.'
  exit 0
}

if (-not (Test-Path -LiteralPath $pythonw)) { throw "pythonw.exe not found: $pythonw" }
if (-not (Test-Path -LiteralPath $helper)) { throw "fps_helper.py not found: $helper" }

$action = New-ScheduledTaskAction -Execute $pythonw -Argument ('"' + $helper + '"') -WorkingDirectory $dir
$trigger = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId 'NT AUTHORITY\SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'Terminal Deck FPS helper (PresentMon -> runtime\fps.json)' -Force | Out-Null
Log 'registered'
Start-ScheduledTask -TaskName $TaskName
Log 'started helper'
Start-Sleep -Seconds 5
$hj = Join-Path $runtime 'fps.json'
if (Test-Path -LiteralPath $hj) { Log ('fps.json=' + [System.IO.File]::ReadAllText($hj, [System.Text.Encoding]::UTF8)) } else { Log 'fps.json not written yet' }

if (-not $NoRestartDaemon) {
  Stop-ScheduledTask -TaskName $DaemonTaskName -ErrorAction SilentlyContinue
  Start-Sleep -Seconds 2
  $p = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
  if ($p) {
    $p.OwningProcess | Select-Object -Unique | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 1
  }
  Start-ScheduledTask -TaskName $DaemonTaskName
  Log 'daemon restarted'
  Start-Sleep -Seconds 9
  try {
    $s = Invoke-RestMethod -Uri 'http://127.0.0.1:8765/state' -TimeoutSec 5
    Log ('state.fps=' + ($s.fps | ConvertTo-Json -Compress))
  } catch { Log ('state_err=' + $_.Exception.Message) }
}
Log 'done'
Write-Output 'FPS helper installed.'
