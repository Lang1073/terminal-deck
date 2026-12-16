# 终端面板 · 一键收集反馈信息
# 用法：在电脑上双击/右键用 PowerShell 运行本脚本；它会在桌面生成一个
# 「终端面板_反馈包_日期时间.zip」，把这个 zip 发给维护者即可。
# 收集内容：手机型号/系统版本/分辨率、App 版本、App 崩溃日志、logcat 末尾若干行、
#           adb 状态、电脑端 daemon 日志末尾、FPS 状态。不收集你的照片/密钥/cookie/配置。
$ErrorActionPreference = 'Continue'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$outDir = Join-Path $here ('logs\support_' + $stamp)
New-Item -ItemType Directory -Force -Path $outDir | Out-Null

$adbCands = @(
    (Join-Path $here '..\tools\platform-tools\adb.exe'),
    (Join-Path $here 'tools\platform-tools\adb.exe'),
    (Join-Path $here '..\..\tools\platform-tools\adb.exe')
)
$adb = $null
foreach ($c in $adbCands) { if (Test-Path -LiteralPath $c) { $adb = (Resolve-Path -LiteralPath $c).Path; break } }
if (-not $adb) { $adb = 'adb' }

function Save-Text([string]$name, [string]$text) {
    try {
        [System.IO.File]::WriteAllText((Join-Path $outDir $name), [string]$text, (New-Object System.Text.UTF8Encoding($false)))
    } catch { }
}

function Run-Adb([string[]]$a) {
    try {
        $o = & $adb @a 2>&1 | Out-String
        return $o
    } catch { return ('adb error: ' + $_.Exception.Message) }
}

Save-Text 'adb_devices.txt' (Run-Adb @('devices','-l'))
$devText = Run-Adb @('devices')
$serials = @()
foreach ($line in ($devText -split "`n")) {
    $p = $line -split "`t"
    if ($p.Count -ge 2 -and $p[1].Trim() -eq 'device') { $serials += $p[0].Trim() }
}
$idx = 0
foreach ($s in $serials) {
    $idx++
    $pre = if ($serials.Count -gt 1) { 'phone' + $idx + '_' } else { 'phone_' }
    $info = New-Object System.Text.StringBuilder
    [void]$info.AppendLine('serial: ' + $s)
    foreach ($prop in @('ro.product.brand','ro.product.model','ro.product.device','ro.build.version.release','ro.build.version.sdk','ro.build.display.id','ro.build.version.security_patch','ro.product.cpu.abi','ro.serialno')) {
        [void]$info.AppendLine($prop + ' = ' + ((Run-Adb @('-s',$s,'shell','getprop',$prop)) -replace "`r?`n",'').Trim())
    }
    [void]$info.AppendLine('wm size: ' + ((Run-Adb @('-s',$s,'shell','wm','size')) -replace "`r?`n",' | '))
    [void]$info.AppendLine('wm density: ' + ((Run-Adb @('-s',$s,'shell','wm','density')) -replace "`r?`n",' | '))
    [void]$info.AppendLine('reverse: ' + ((Run-Adb @('-s',$s,'reverse','--list')) -replace "`r?`n",' | '))
    $pkg = Run-Adb @('-s',$s,'shell','dumpsys','package','com.terminaldeck')
    $ver = ($pkg -split "`n" | Select-String -Pattern 'versionCode=|versionName=|targetSdk=|minSdk=' | ForEach-Object { $_.Line.Trim() } | Select-Object -First 6) -join ' | '
    [void]$info.AppendLine('terminaldeck: ' + $ver)
    Save-Text ($pre + 'info.txt') $info.ToString()
    Save-Text ($pre + 'logcat.txt') (Run-Adb @('-s',$s,'logcat','-d','-t','3000'))
    # 崩溃文件（App 写在外部应用目录）
    $crashList = Run-Adb @('-s',$s,'shell','ls','-1','/sdcard/Android/data/com.terminaldeck/files/')
    Save-Text ($pre + 'app_files.txt') $crashList
    foreach ($name in ($crashList -split "`r?`n")) {
        $n = $name.Trim()
        if ($n -match '^crash_.*\.txt$') {
            try {
                $p = '/sdcard/Android/data/com.terminaldeck/files/' + $n
                # exec-out 输出按二进制流处理：用 cmd 重定向更稳
                $dst = Join-Path $outDir ($pre + $n)
                cmd /c ("""$adb"" -s $s exec-out cat ""$p"" > ""$dst""")
            } catch { }
        }
    }
}

# 电脑端日志与状态（不包含密钥/个人配置）
$logs = Join-Path $here 'logs'
$runtime = Join-Path $here 'runtime'
foreach ($pair in @(@((Join-Path $logs 'daemon.log'), 'daemon_tail.txt', 800),
                    @((Join-Path $runtime 'fps_helper.log'), 'fps_helper_tail.txt', 200),
                    @((Join-Path $runtime 'fps.json'), 'fps.json', 0),
                    @((Join-Path $runtime 'foreground.json'), 'foreground.json', 0))) {
    try {
        $f = $pair[0]
        if (Test-Path -LiteralPath $f) {
            if ($pair[2] -gt 0) {
                $t = Get-Content -LiteralPath $f -Encoding UTF8 -Tail $pair[2] -ErrorAction SilentlyContinue
                Save-Text $pair[1] (($t -join "`n"))
            } else {
                Save-Text $pair[1] ([System.IO.File]::ReadAllText($f, [System.Text.Encoding]::UTF8))
            }
        }
    } catch { }
}

$name = '终端面板_反馈包_' + $stamp + '.zip'
$zip = Join-Path ([Environment]::GetFolderPath('Desktop')) $name
$ok = $false
try {
    if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
    Compress-Archive -Path (Join-Path $outDir '*') -DestinationPath $zip -Force
    $ok = $true
} catch {
    # 桌面不可写时退回到 pc 目录
    $zip = Join-Path $here $name
    try {
        if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
        Compress-Archive -Path (Join-Path $outDir '*') -DestinationPath $zip -Force
        $ok = $true
    } catch {
        Write-Host ('压缩失败：' + $_.Exception.Message)
        Write-Host ('资料目录：' + $outDir)
    }
}
if ($ok) {
    Write-Host ''
    Write-Host ('反馈包已生成：' + $zip)
    Write-Host '把它发给维护者即可。注意：daemon 日志里可能包含当前电脑前台程序名，如不便可先打开 zip 看一眼。'
    Write-Host ''
} else {
    Write-Host ('资料目录：' + $outDir)
}
Read-Host '按回车键退出'
