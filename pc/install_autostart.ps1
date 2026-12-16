# Register a Scheduled Task that starts the daemon silently at logon (pythonw, no window).
# Run from an elevated PowerShell (Administrator) if you want RunLevel Highest (needed for FPS/PresentMon).
# This script is NOT run automatically; run it yourself after confirming.
param(
  [string]$TaskName = 'TerminalDeckDaemon',
  [string]$Python = '',
  [int]$Port = 0,
  [switch]$Highest,
  [switch]$StartNow
)
$ErrorActionPreference = 'Stop'
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$daemon = Join-Path $dir 'daemon.py'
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
if (-not (Test-Path -LiteralPath $pythonw)) { throw "pythonw.exe not found next to $Python" }
if (-not (Test-Path -LiteralPath $daemon)) { throw "daemon.py not found: $daemon" }

$argList = @('"' + $daemon + '"')
if ($Port -gt 0) { $argList += @('--port', "$Port") }
$arguments = $argList -join ' '
$action = New-ScheduledTaskAction -Execute $pythonw -Argument $arguments -WorkingDirectory $dir
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive
if ($Highest) {
  $principal.RunLevel = 'Highest'
}
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'Terminal Deck PC daemon (silent background HTTP service on 127.0.0.1:8765)' -Force | Out-Null
Write-Output "Scheduled task '$TaskName' registered (Highest=$Highest)."
if ($StartNow) {
  Start-ScheduledTask -TaskName $TaskName
  Write-Output "Task started."
}
Write-Output "Uninstall with: powershell -NoProfile -ExecutionPolicy Bypass -File uninstall_autostart.ps1"
