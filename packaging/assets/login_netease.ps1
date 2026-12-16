# 终端面板 · 网易云扫码登录（用于收藏/喜欢同步；生成终端面板根目录下的 .cookie）
# 用法：右键“使用 PowerShell 运行”，然后按提示用网易云音乐 App 扫码
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $here
$node = Join-Path $here 'node.exe'
$ncm = Join-Path $here 'ncm.js'
if (-not (Test-Path -LiteralPath $node)) { throw "找不到 node.exe: $node" }
if (-not (Test-Path -LiteralPath $ncm)) { throw "找不到 ncm.js: $ncm" }

function Run-Ncm([string[]]$a) {
  $out = & $node $ncm @a 2>$null
  $last = ($out | Select-Object -Last 1)
  if (-not $last) { throw 'ncm.js 无输出' }
  return ($last | ConvertFrom-Json)
}

Write-Host '正在获取网易云登录二维码 ...'
$k = Run-Ncm @('qrkey')
if (-not $k.ok) { throw ('获取二维码 key 失败: ' + $k.msg) }
$c = Run-Ncm @('qrcreate', [string]$k.key)
if (-not $c.ok) { throw ('生成二维码失败: ' + $c.msg) }
Write-Host ('二维码链接: ' + $c.url)
if ($c.file -and (Test-Path -LiteralPath $c.file)) {
  Write-Host ('二维码图片: ' + $c.file)
  try { Start-Process -FilePath $c.file } catch { }
}
Write-Host '请用手机网易云音乐 App 扫上面的二维码并确认登录（3 分钟内有效）...'
$deadline = (Get-Date).AddMinutes(3)
$lastCode = 0
while ((Get-Date) -lt $deadline) {
  Start-Sleep -Seconds 2
  try { $r = Run-Ncm @('qrcheck', [string]$k.key) } catch { continue }
  $code = [int]$r.code
  if ($code -eq 803) { Write-Host '登录成功，cookie 已保存到 ' ($root + '\.cookie'); exit 0 }
  if ($code -eq 800) { Write-Host '二维码已过期，请重新运行本脚本。'; exit 1 }
  if ($code -eq 802 -and $lastCode -ne 802) { Write-Host '已扫码，请在手机上确认登录 ...' }
  $lastCode = $code
}
Write-Host '等待超时，请重新运行本脚本。'
exit 1
