# Start the terminal-deck PC daemon (silent by default via pythonw; -Foreground shows console).
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File run_daemon.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File run_daemon.ps1 -Foreground
#   powershell -NoProfile -ExecutionPolicy Bypass -File run_daemon.ps1 -Port 8765 -DryRun
param(
  [string]$Python = '',
  [int]$Port = 0,
  [string]$HostAddress = '',
  [string]$InboxDir = '',
  [switch]$DryRun,
  [switch]$Foreground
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
if (-not (Test-Path -LiteralPath $Python)) {
  throw "Python not found: $Python (use -Python to specify)"
}
$pyArgs = @($daemon)
if ($Port -gt 0) { $pyArgs += @('--port', "$Port") }
if ($HostAddress) { $pyArgs += @('--host', $HostAddress) }
if ($InboxDir) { $pyArgs += @('--inbox-dir', $InboxDir) }
if ($DryRun) { $pyArgs += '--dry-run' }

if ($Foreground) {
  & $Python @pyArgs
  exit $LASTEXITCODE
}

$pythonw = Join-Path (Split-Path -Parent $Python) 'pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonw)) { $pythonw = $Python }

# Avoid starting a second instance on the same port
$checkPort = if ($Port -gt 0) { $Port } else { 8765 }
$existing = Get-NetTCPConnection -State Listen -LocalPort $checkPort -ErrorAction SilentlyContinue
if ($existing) {
  Write-Output "terminal-deck daemon already listening on port $checkPort (pid $($existing[0].OwningProcess))"
  exit 0
}
Start-Process -FilePath $pythonw -ArgumentList $pyArgs -WorkingDirectory $dir -WindowStyle Hidden | Out-Null
Write-Output "terminal-deck daemon started (port $checkPort, pythonw=$pythonw)"
