# 编译 UiaHelper.exe（.NET Framework 4.x，仅依赖系统自带的 UIAutomationClient/UIAutomationTypes/WindowsBase）
# 用法：powershell -ExecutionPolicy Bypass -File pc\notify_helpers\build_uia_helper.ps1
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$csc = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) { $csc = 'C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe' }
if (-not (Test-Path $csc)) { throw "csc.exe not found" }
$fx = Split-Path -Parent $csc
$wpf = Join-Path $fx 'WPF'
$src = Join-Path $here 'UiaHelper.cs'
$out = Join-Path $here 'UiaHelper.exe'
$refs = @(
  (Join-Path $wpf 'UIAutomationClient.dll'),
  (Join-Path $wpf 'UIAutomationTypes.dll'),
  (Join-Path $wpf 'WindowsBase.dll')
)
foreach ($r in $refs) { if (-not (Test-Path $r)) { throw "missing reference: $r" } }
& $csc /nologo /optimize+ /target:exe /out:$out "/r:$($refs[0])" "/r:$($refs[1])" "/r:$($refs[2])" $src
if ($LASTEXITCODE -ne 0) { throw "csc failed ($LASTEXITCODE)" }
Write-Host "built: $out"
