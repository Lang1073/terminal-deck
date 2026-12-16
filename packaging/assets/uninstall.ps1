# 终端面板 卸载脚本（需管理员权限）：停止并删除计划任务
$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) { Write-Host '请以管理员身份运行。'; exit 1 }
foreach ($t in @('TerminalDeckDaemon', 'TerminalDeckFpsHelper')) {
  try {
    Stop-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $t -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "已移除计划任务: $t"
  } catch { Write-Host "移除 $t 失败: $($_.Exception.Message)" }
}
try {
  $c = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($c) { Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue; Write-Host '已停止后台服务进程。' }
} catch { }
Write-Host '完成。可以手动删除本文件夹（若要保留 inbox\ 里的照片请先备份）。'
