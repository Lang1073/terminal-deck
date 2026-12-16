# Terminal-deck bridge bundle preflight + install instructions.
# This script intentionally does NOT modify the desktop profile or restart DSH.
# Installation must go through the DSH plugin_manager tool or the Plugins page
# after the user confirms.
param(
  [string]$Profile = 'desktop'
)

$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$node = $env:DSH_NODE_EXECUTABLE
if (-not $node) { $node = 'node' }
$nodeCmd = Get-Command $node -ErrorAction SilentlyContinue
$nodePath = if ($nodeCmd) { $nodeCmd.Source } elseif (Test-Path -LiteralPath $node) { $node } else { $null }

Write-Output '== terminal-deck DSH bundle preflight =='
$required = @('package.json', 'index.js', 'client.js', 'cordis.patch.yml', 'locale\zh.json', 'locale\en.json', 'docs\DETAIL.md', 'icon.svg')
$missing = @()
foreach ($f in $required) {
  if (-not (Test-Path (Join-Path $here $f))) { $missing += $f }
}
if ($missing.Count -gt 0) {
  Write-Output ('MISSING: ' + ($missing -join ', '))
  exit 1
}
Write-Output 'files: OK'

try {
  $pkg = Get-Content (Join-Path $here 'package.json') -Raw -Encoding UTF8 | ConvertFrom-Json
  Write-Output ('package: ' + $pkg.name + ' @ ' + $pkg.version)
  Write-Output ('bundle row: ' + ($pkg.dsh.bundle.patch) + '; client platform: ' + $pkg.dsh.client.platform)
  Get-Content (Join-Path $here 'locale\zh.json') -Raw -Encoding UTF8 | ConvertFrom-Json | Out-Null
  Get-Content (Join-Path $here 'locale\en.json') -Raw -Encoding UTF8 | ConvertFrom-Json | Out-Null
} catch {
  Write-Output ('manifest/locale parse failed: ' + $_.Exception.Message)
  exit 1
}

if ($nodePath) {
  foreach ($js in @('index.js', 'client.js')) {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $nodePath
    $psi.Arguments = '--check "' + (Join-Path $here $js) + '"'
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.EnvironmentVariables['ELECTRON_RUN_AS_NODE'] = '1'
    $p = [System.Diagnostics.Process]::Start($psi)
    $p.StandardOutput.ReadToEnd() | Out-Null
    $err = $p.StandardError.ReadToEnd()
    $p.WaitForExit()
    if ($p.ExitCode -ne 0) {
      Write-Output ("syntax check failed: $js`n$err")
      exit 1
    }
    Write-Output ("syntax: $js OK")
  }
} else {
  Write-Output 'DSH node executable not found; skipped syntax check'
}

$portInUse = $false
try {
  $conn = Get-NetTCPConnection -LocalPort 8766 -State Listen -ErrorAction SilentlyContinue
  if ($conn) { $portInUse = $true }
} catch { }
if ($portInUse) {
  Write-Output 'WARN: 127.0.0.1:8766 is already in use; the plugin Host half will log one bridge-server error until the port is free'
} else {
  Write-Output 'port 8766: free'
}

$dshHome = $env:DSH_HOME
if (-not $dshHome) { $dshHome = Join-Path $env:USERPROFILE '.dsh' }
$profileDir = Join-Path $dshHome ("profiles\" + $Profile)
if (Test-Path (Join-Path $profileDir 'package.json')) {
  $profilePkg = Get-Content (Join-Path $profileDir 'package.json') -Raw -Encoding UTF8
  if ($profilePkg -match '@local/dsh-terminal-deck-bridge') {
    Write-Output ("profile '$Profile': bundle already declared in package.json")
  } else {
    Write-Output ("profile '$Profile': bundle not installed yet")
  }
} else {
  Write-Output ("profile '$Profile': not found at $profileDir")
}

Write-Output ''
Write-Output 'NEXT STEPS (only after the user confirms):'
Write-Output '  1. In a DSH session, call the plugin_manager tool:'
Write-Output ('     plugin_manager action=install_bundle target=' + $here)
Write-Output '     (or use Web UI: Plugins -> Add plugin -> select this directory)'
Write-Output '  2. Check the install result application field (applied / restart-required).'
Write-Output '  3. Refresh the open DSH Web page once so the Client half loads;'
Write-Output '     do not kill the running DSH process unless the user agrees to restart it.'
Write-Output '  4. Verify: Invoke-RestMethod http://127.0.0.1:8766/status'
Write-Output '  See INSTALL.md for daemon endpoints (/event, /photo) and details.'
exit 0
