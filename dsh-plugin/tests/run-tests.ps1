param(
  [switch]$SkipIsolated
)

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $here
$node = $env:DSH_NODE_EXECUTABLE
if (-not $node) { $node = 'D:\111deepseek\DeepSeek Harness.exe' }
if (-not (Test-Path $node)) { throw "DSH node executable not found: $node" }

$results = Join-Path $here 'results'
New-Item -ItemType Directory -Force -Path $results | Out-Null

$tests = @('host.test.mjs', 'client.test.mjs')
if (-not $SkipIsolated) { $tests += 'isolated-smoke.mjs' }

$failed = 0
foreach ($t in $tests) {
  $log = Join-Path $results ($t + '.log')
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = $node
  $psi.Arguments = '"' + (Join-Path $here $t) + '"'
  $psi.WorkingDirectory = $root
  $psi.UseShellExecute = $false
  $psi.RedirectStandardOutput = $true
  $psi.RedirectStandardError = $true
  $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
  $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
  $psi.EnvironmentVariables['ELECTRON_RUN_AS_NODE'] = '1'
  $p = [System.Diagnostics.Process]::Start($psi)
  $out = $p.StandardOutput.ReadToEnd()
  $err = $p.StandardError.ReadToEnd()
  $p.WaitForExit()
  $stamp = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
  $text = "[$stamp] $t`r`nEXIT $($p.ExitCode)`r`n$out`r`n$err"
  Set-Content -Path $log -Value $text -Encoding UTF8
  Write-Output "== $t (exit $($p.ExitCode)) =="
  Write-Output $out.Trim()
  if ($p.ExitCode -ne 0) {
    $failed++
    if ($err) { Write-Output $err.Trim() }
  }
}
if ($failed -gt 0) {
  Write-Output "$failed test file(s) failed"
  exit 1
}
Write-Output 'ALL TESTS PASSED'
exit 0
