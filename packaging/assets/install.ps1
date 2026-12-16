# 终端面板 一键安装脚本（需管理员权限）
# 用法：右键“使用 PowerShell 运行”，或管理员 PowerShell 执行：
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
param(
  [switch]$NoApk,
  [switch]$NoStartup
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$pc = Join-Path $root 'pc'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
function Say($m) { Write-Host $m }
Say '=============================================='
Say '   终端面板 安装脚本'
Say '=============================================='
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) { throw '请以管理员身份运行本脚本（右键 -> 使用 PowerShell 运行，或在管理员 PowerShell 中执行）。' }

# 确认关键文件
foreach ($f in @('pc\daemon.py', 'runtime\python\python.exe', 'tools\platform-tools\adb.exe', 'android\build\terminal-deck.apk')) {
  if (-not (Test-Path -LiteralPath (Join-Path $root $f))) { throw "安装包不完整，缺少: $f" }
}
# 默认配置：没有 config.json 时生成空快捷页
$cfgPath = Join-Path $pc 'config.json'
if (-not (Test-Path -LiteralPath $cfgPath)) {
  $empty = "{`n  `"rev`": 0,`n  `"pages`": [`n    [`n      null, null, null, null, null, null, null, null`n    ]`n  ]`n}`n"
  [System.IO.File]::WriteAllText($cfgPath, $empty, (New-Object System.Text.UTF8Encoding($false)))
  Say '[config] 已生成默认空配置 pc\config.json'
}

if (-not $NoStartup) {
  Say '[1/3] 注册并启动电脑端后台服务（计划任务 TerminalDeckDaemon）...'
  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $pc 'install_autostart.ps1') -Highest -StartNow
  if ($LASTEXITCODE -ne 0 -and $LASTEXITCODE -ne $null) { Say "  提示: install_autostart 返回 $LASTEXITCODE（若服务已存在/已运行可忽略）" }
  Say '[2/3] 注册 FPS 辅助任务（计划任务 TerminalDeckFpsHelper）...'
  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $pc 'install_fps_task.ps1')
  Start-Sleep -Seconds 2
}

if (-not $NoApk) {
  Say '[3/3] 为手机安装终端面板 App...'
  $adb = Join-Path $root 'tools\platform-tools\adb.exe'
  $apk = Join-Path $root 'android\build\terminal-deck.apk'
  $devOut = & $adb devices 2>&1 | Out-String
  $lines = ($devOut -split "`r?`n") | Where-Object { $_ -match '\tdevice\s*$' }
  if ($lines.Count -eq 0) {
    Say '  未发现已连接的手机（USB 调试未开或未授权）。稍后请开启 USB 调试连上手机后手动执行：'
    Say "    `"$adb`" install -r `"$apk`""
  } else {
    $serial = ($lines[0] -split "`t")[0]
    Say "  发现设备 $serial，正在安装 terminal-deck.apk ..."
    & $adb -s $serial install -r $apk
    & $adb -s $serial shell pm grant com.terminaldeck android.permission.CAMERA 2>$null
    & $adb -s $serial reverse tcp:8765 tcp:8765 2>$null
    Say '  安装完成（如果手机弹出确认请点允许）。'
  }
}

Say ''
Say '================ 安装完成 ================'
Say "程序目录: $root"
Say '接下来：'
Say '  1) 手机用 USB 线连电脑，会自动拉起面板；首次可手动打开「终端面板」App';
Say '  2) 打开 configapp\终端面板分配界面.exe 配置快捷页图标；'
Say '  3) 可选：下载终端电台（播放器）：https://github.com/Lang1073/terminal-radio/releases/latest/download/terminal-radio-v1.0.2.zip';
Say '  4) 天气：默认用免费 Open-Meteo；推荐配置和风天气 API（见 使用说明.md 第五节）；'
Say '  5) 网易云歌词/收藏需要登录：运行 tools\login_netease.ps1 扫码；'
Say '  6) 卸载：管理员运行 uninstall.ps1，再删除本文件夹。'
Say '=========================================='
