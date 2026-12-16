# 终端面板 · 快捷页配置 构建脚本
# 用法:  powershell -ExecutionPolicy Bypass -File build.ps1            # 只编译
#        powershell -ExecutionPolicy Bypass -File build.ps1 -Test     # 编译后跑离线自测
param(
    [switch]$Test
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$csc = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path $csc)) {
    $csc = "C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"
}
if (-not (Test-Path $csc)) {
    throw "找不到 csc.exe（需要 .NET Framework 4.x）"
}

$sources = @(
    "Json.cs", "Model.cs", "Icons.cs", "Shortcuts.cs", "Theme.cs",
    "PlaceholderTextBox.cs", "ConfirmDialog.cs", "MainForm.cs",
    "SelfTest.cs", "Program.cs"
) | ForEach-Object { Join-Path $here $_ }

$out = Join-Path $here "终端面板分配界面.exe"
$icon = Join-Path $here "app.ico"
$cscArgs = @(
    "/nologo", "/target:winexe", "/optimize+", "/platform:anycpu", "/utf8output",
    "/out:$out",
    "/r:System.dll", "/r:System.Core.dll", "/r:System.Drawing.dll", "/r:System.Windows.Forms.dll"
)
if (Test-Path -LiteralPath $icon) { $cscArgs += "/win32icon:$icon" }
$cscArgs += $sources

& $csc @cscArgs
if ($LASTEXITCODE -ne 0) {
    Write-Host "编译失败 (exit $LASTEXITCODE)"
    exit $LASTEXITCODE
}
Write-Host "已生成: $out ($( (Get-Item $out).Length ) bytes)  $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"

if ($Test) {
    $log = Join-Path $here "selftest.log"
    Remove-Item $log -ErrorAction SilentlyContinue
    # 用 .NET Process 启动（重定向输出），避免 Start-Process 在某些环境下等待 GUI 子系统进程卡住
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $out
    $psi.Arguments = "--selftest --log `"$log`""
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $p = [System.Diagnostics.Process]::Start($psi)
    if (-not $p.WaitForExit(60000)) { try { $p.Kill() } catch { }; Write-Host "自测超时"; exit 2 }
    $null = $p.StandardOutput.ReadToEnd()
    $err = $p.StandardError.ReadToEnd()
    if ($err) { Write-Host $err }
    if (Test-Path $log) { Get-Content $log -Encoding UTF8 | Write-Host }
    Write-Host "自测退出码: $($p.ExitCode)"
    if ($p.ExitCode -ne 0) { exit $p.ExitCode }
}
