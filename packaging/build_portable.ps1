# 终端面板 便携包构建脚本（开发机用）
# 产出：<OutDir>（默认 D:\终端面板）文件夹 + 可选 zip
param(
  [string]$OutDir = '',
  [string]$ZipPath = '',
  [string]$NodeSrc = '',
  [string]$NcmSrc = '',
  [string]$NodeModulesSrc = '',
  [string]$PlatformToolsSrc = '',
  [string]$PythonForZip = ''
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$here = $PSScriptRoot
$td = Split-Path -Parent $here
$workspace = Split-Path -Parent $td
$assets = Join-Path $here 'assets'
# Optional machine-local overrides (not tracked): packaging\build.local.json
$localCfg = $null
$localCfgPath = Join-Path $here 'build.local.json'
if (Test-Path -LiteralPath $localCfgPath) {
  try { $localCfg = Get-Content -LiteralPath $localCfgPath -Raw -Encoding UTF8 | ConvertFrom-Json } catch { $localCfg = $null }
}
function Resolve-Arg([string]$name, [string]$value, [string]$fallback) {
  if ($script:PSBoundParameters.ContainsKey($name) -and $value) { return $value }
  if ($script:localCfg -and $script:localCfg.PSObject.Properties[$name]) {
    $v = [string]$script:localCfg.$name
    if ($v) { return $v }
  }
  if ($value) { return $value }
  return $fallback
}
$OutDir = Resolve-Arg 'OutDir' $OutDir (Join-Path $env:USERPROFILE '终端面板')
$ZipPath = Resolve-Arg 'ZipPath' $ZipPath (Join-Path $workspace 'dist\terminal-deck.zip')
$NodeSrc = Resolve-Arg 'NodeSrc' $NodeSrc (Join-Path $workspace 'tools\node.exe')
$NcmSrc = Resolve-Arg 'NcmSrc' $NcmSrc (Join-Path $workspace 'tools\ncm.js')
$NodeModulesSrc = Resolve-Arg 'NodeModulesSrc' $NodeModulesSrc (Join-Path $workspace 'node_modules')
$PlatformToolsSrc = Resolve-Arg 'PlatformToolsSrc' $PlatformToolsSrc (Join-Path $workspace 'tools\platform-tools')
$PythonForZip = Resolve-Arg 'PythonForZip' $PythonForZip 'python'
function Say($m) { Write-Host $m }
function CopyDir($src, $dst) {
  if (-not (Test-Path -LiteralPath $src)) { throw "缺少源目录: $src" }
  New-Item -ItemType Directory -Force -Path $dst | Out-Null
  & robocopy $src $dst /E /NFL /NDL /NJH /NJS /NP /R:1 /W:1 | Out-Null
  if ($LASTEXITCODE -ge 8) { throw "robocopy 失败 ($LASTEXITCODE): $src -> $dst" }
}
function CopyFileTo($src, $dst) {
  if (-not (Test-Path -LiteralPath $src)) { throw "缺少源文件: $src" }
  $dir = Split-Path -Parent $dst
  New-Item -ItemType Directory -Force -Path $dir | Out-Null
  Copy-Item -LiteralPath $src -Destination $dst -Force
}
if ($OutDir -match '^[A-Za-z]:\\?$') { throw "非法输出目录: $OutDir" }
$preserveRel = @('pc\config.json', 'pc\settings.json', 'pc\icons', '.cookie', 'qweather_keys', 'inbox')
$backup = $null
if (Test-Path -LiteralPath $OutDir) {
  $backup = Join-Path $env:TEMP ('td_pkg_backup_' + [Guid]::NewGuid().ToString('N'))
  New-Item -ItemType Directory -Force -Path $backup | Out-Null
  foreach ($rel in $preserveRel) {
    $src = Join-Path $OutDir $rel
    if (Test-Path -LiteralPath $src) {
      $dst = Join-Path $backup $rel
      New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
      Copy-Item -LiteralPath $src -Destination $dst -Recurse -Force
    }
  }
  Say "[clean] 删除旧输出目录 $OutDir（已备份个人配置/图标/凭据等）"
  Remove-Item -LiteralPath $OutDir -Recurse -Force
}
Say "[1/9] 创建目录结构 $OutDir"
$dirs = @('', 'pc', 'pc\bin', 'pc\notify_helpers', 'pc\icons', 'pc\pylibs', 'tools', 'tools\platform-tools',
          'runtime', 'runtime\python', 'configapp', 'android', 'android\build', 'dsh-plugin', 'dsh-plugin\docs',
          'dsh-plugin\locale', 'inbox', 'out', 'qweather_keys')
foreach ($d in $dirs) { New-Item -ItemType Directory -Force -Path (Join-Path $OutDir $d) | Out-Null }

Say '[2/9] 复制 pc 源码与资源'
$pcFiles = @('actions.py','adbwatch.py','apps.py','daemon.py','fps_helper.py','media.py','metrics.py',
             'notifications.py','paths.py','weather.py','winutil.py',
             'timers.py','spectrum.py','phone_shots.py',
             'AudioHelper.cs',
             'qweather.js','smtc_worker.ps1','locate.ps1',
             'spectrum_worker.ps1',
             'install_autostart.ps1','install_fps_task.ps1','run_daemon.ps1','uninstall_autostart.ps1',
             'collect_logs.ps1')
foreach ($f in $pcFiles) { CopyFileTo (Join-Path $td "pc\$f") (Join-Path $OutDir "pc\$f") }
CopyDir (Join-Path $td 'pc\bin') (Join-Path $OutDir 'pc\bin')
foreach ($f in @('UiaHelper.exe','notify_rules.json','steam_ocr.ps1')) {
  CopyFileTo (Join-Path $td "pc\notify_helpers\$f") (Join-Path $OutDir "pc\notify_helpers\$f")
}
CopyDir (Join-Path $td 'pc\pylibs') (Join-Path $OutDir 'pc\pylibs')
$emptyCfg = "{`n  `"rev`": 0,`n  `"pages`": [`n    [`n      null, null, null, null, null, null, null, null`n    ]`n  ]`n}`n"
[System.IO.File]::WriteAllText((Join-Path $OutDir 'pc\config.json'), $emptyCfg, (New-Object System.Text.UTF8Encoding($false)))
$settingsSample = "{`n  `"qweather_host`": `"`",`n  `"qweather_iss`": `"`",`n  `"qweather_sub`": `"`",`n  `"qweather_kid`": `"`",`n  `"qweather_key`": `"`",`n  `"netease_uid`": `"`"`n}`n"
[System.IO.File]::WriteAllText((Join-Path $OutDir 'pc\settings.example.json'), $settingsSample, (New-Object System.Text.UTF8Encoding($false)))

Say '[3/9] 复制嵌入式 Python'
CopyDir (Join-Path $td 'pc\runtime\_embed_test') (Join-Path $OutDir 'runtime\python')

Say '[4/9] 复制 adb / Node / ncm.js / node_modules'
CopyDir $PlatformToolsSrc (Join-Path $OutDir 'tools\platform-tools')
CopyFileTo $NodeSrc (Join-Path $OutDir 'tools\node.exe')
CopyFileTo $NcmSrc (Join-Path $OutDir 'tools\ncm.js')
CopyDir $NodeModulesSrc (Join-Path $OutDir 'node_modules')
CopyFileTo (Join-Path $assets 'login_netease.ps1') (Join-Path $OutDir 'tools\login_netease.ps1')

Say '[5/9] 复制 APK / 配置软件'
CopyFileTo (Join-Path $td 'android\build\terminal-deck.apk') (Join-Path $OutDir 'android\build\terminal-deck.apk')
CopyFileTo (Join-Path $td 'configapp\终端面板分配界面.exe') (Join-Path $OutDir 'configapp\终端面板分配界面.exe')

Say '[6/9] 复制 dsh-plugin（可选组件）'
$pluginFiles = @('index.js','client.js','package.json','cordis.patch.yml','icon.svg','install.ps1','INSTALL.md',
                 'docs\DETAIL.md','locale\en.json','locale\zh.json')
foreach ($f in $pluginFiles) { CopyFileTo (Join-Path $td "dsh-plugin\$f") (Join-Path $OutDir "dsh-plugin\$f") }
# 让打包内插件的 inboxDir 默认指向本包 inbox
$patchPath = Join-Path $OutDir 'dsh-plugin\cordis.patch.yml'
$patch = [System.IO.File]::ReadAllText($patchPath, [System.Text.Encoding]::UTF8)
$patch = [regex]::Replace($patch, "inboxDir:\s*'[^']*'", ("inboxDir: '" + ($OutDir.TrimEnd('\') + '\inbox') + "'"))
[System.IO.File]::WriteAllText($patchPath, $patch, (New-Object System.Text.UTF8Encoding($false)))

Say '[7/9] 复制根目录脚本与说明'
CopyFileTo (Join-Path $assets 'README_终端面板.md') (Join-Path $OutDir '使用说明.md')
CopyFileTo (Join-Path $assets 'install.ps1') (Join-Path $OutDir 'install.ps1')
CopyFileTo (Join-Path $assets 'uninstall.ps1') (Join-Path $OutDir 'uninstall.ps1')

if ($backup -and (Test-Path -LiteralPath $backup)) {
  Say '[7b] 恢复个人配置/图标/凭据/inbox'
  foreach ($rel in $preserveRel) {
    $src = Join-Path $backup $rel
    if (-not (Test-Path -LiteralPath $src)) { continue }
    $dst = Join-Path $OutDir $rel
    $dstParent = Split-Path -Parent $dst
    if ($dstParent) { New-Item -ItemType Directory -Force -Path $dstParent | Out-Null }
    if (Test-Path -LiteralPath $dst) { Remove-Item -LiteralPath $dst -Recurse -Force }
    Copy-Item -LiteralPath $src -Destination $dst -Recurse -Force
  }
  Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue
}

Say '[8/9] 统计'
$size = (Get-ChildItem -LiteralPath $OutDir -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum
Say ("  输出目录大小: {0:N1} MB" -f ($size / 1MB))

Say '[9/9] 打包 zip'
if ($ZipPath) {
  $zipDir = Split-Path -Parent $ZipPath
  if ($zipDir -and -not (Test-Path -LiteralPath $zipDir)) { New-Item -ItemType Directory -Force -Path $zipDir | Out-Null }
  if (Test-Path -LiteralPath $ZipPath) { Remove-Item -LiteralPath $ZipPath -Force }
  $zipScript = Join-Path $here 'make_zip.py'
  if ((Test-Path -LiteralPath $PythonForZip) -and (Test-Path -LiteralPath $zipScript)) {
    & $PythonForZip $zipScript $OutDir $ZipPath
    if ($LASTEXITCODE -ne 0) { throw 'zip 生成失败' }
    if (Test-Path -LiteralPath $ZipPath) { Say ("  zip: {0} ({1:N1} MB)" -f $ZipPath, ((Get-Item -LiteralPath $ZipPath).Length / 1MB)) }
  } else {
    Say '  [warn] 未找到 Python 或 make_zip.py，跳过 zip'
  }
}
Say 'BUILD OK'
