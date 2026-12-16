# 终端面板 · 电脑端后台服务（pc）

Python 3 标准库 + PowerShell 5.1 + Node 22 + nvidia-smi + PresentMon，**不依赖 requests/psutil/pywin32**。
监听 `127.0.0.1:8765`（手机通过 `adb reverse tcp:8765 tcp:8765` 访问）。接口与字段以
`../CONTRACT.md` 为准。

## 文件

| 文件 | 作用 |
|---|---|
| `daemon.py` | HTTP 服务（ThreadingHTTPServer，HTTP/1.1）：`GET /state` `/apps`，`POST /cmd` `/upload` `/event`；组装状态、分发命令、消息列表（24h）、弹窗过期入列、照片落盘与桥接、DSH 窗口激活 + `http://127.0.0.1:8766/open` 桥调用 |
| `weather.py` | 和风天气 JWT + 定位缓存线程：`locate.ps1`（WinRT Geolocator，20 分钟）→ `qweather.js geolocate`；天气每小时；定位失败回退 IP（pconline GBK）→ 和风 GeoAPI。缓存 `runtime/weather_cache.json` |
| `qweather.js` | 用 Node `crypto` 签 Ed25519 JWT；`weather <lon,lat>` / `geolocate <lon,lat>` / `ip` 三种模式，输出单行 JSON |
| `locate.ps1` | WinRT `Geolocator` 取经纬度/精度/来源，输出单行 JSON |
| `metrics.py` | 后台采集：CPU%（GetSystemTimes）、频率（注册表 ~MHz 标称值）、RAM（GlobalMemoryStatusEx）、GPU（nvidia-smi）、网速（PDH `Network Interface(*)\Bytes Received/Sent/sec`，`PDH_FMT_DOUBLE=0x200`）、FPS（优先读 `runtime\fps.json`（SYSTEM 计划任务 `TerminalDeckFpsHelper` 的 `fps_helper.py` 写；官方 PresentMon 2.6.1 位于 `bin\PresentMon.exe`）；否则自采集：`--output_stdout --no_console_stats --stop_existing_session --timed 3 --terminate_after_timed`，解析 msBetweenPresents 得到 FPS / 1% LOW / AVG / 进程名） |
| `media.py` | SMTC 状态（常驻 `smtc_worker.ps1`，控制命令写 `runtime/smtc_cmd.txt`）+ 网易云补全（`ncm.js` search / lyric / likelist 缓存 300s / like）：歌词按进度取当前行、`liked`/`liked_known`、`media_like` 同步收藏 |
| `smtc_worker.ps1` | 常驻 PowerShell WinRT 媒体会话 worker；每 ~1s 输出状态 JSON，轮询命令文件执行 toggle/play/pause/next/prev（`Console.In.ReadLineAsync` 在重定向管道下会同步阻塞，故改用命令文件） |
| `actions.py` + `AudioHelper.cs` + `bin/AudioHelper.exe` | 音量/静音（Core Audio `IAudioEndpointVolume`，缺 exe 时用 csc 自动编译）、亮度（WMI `WmiMonitorBrightness` / 方法 **`WmiSetBrightness`**）、锁屏（`LockWorkStation`）、息屏（`PostMessage HWND_BROADCAST`）、重启/关机（`shutdown /r|/s /t 0`）。`--dry-run` 下只记日志不执行 |
| `apps.py` | 读 `config.json`（按 mtime/size 热更新，兼容配置软件写文件）：`/apps` 输出 rev + 每页固定 8 槽，icon 读文件转 base64 PNG；`launch_app`：已运行则 Win32 枚举窗口并 `SetForegroundWindow` 激活（失败退回 Alt 键解锁技巧），未运行则 `subprocess.Popen`（`.lnk` 用 `os.startfile`，先解析目标 exe 做已运行匹配） |
| `winutil.py` | ctypes Win32：窗口枚举、进程枚举/路径、前台激活、按 exe 名激活、DSH 窗口激活 |
| `notifications.py`（另一 agent 实现，本目录只集成） | `Notifier(event_cb=..., dry_run=..., popup_ttl_ms=...)`、`start()/close()`、`tick()`、`state_popup()/state_call()`、`handle_cmd(cmd)`（返回 `handled`）、`ingest_dsh()/resolve_dsh()`。缺失时 daemon 自动退回内置 `MiniNotifier`（仅 DSH 弹窗/消息） |
| `run_daemon.ps1` | 启动脚本：默认 `pythonw` 无窗口后台启动；`-Foreground` 带控制台；`-Port` `-HostAddress` `-InboxDir` `-DryRun`；同端口已监听则跳过 |
| `install_autostart.ps1` / `uninstall_autostart.ps1` | 注册/删除计划任务 `TerminalDeckDaemon`（登录时 `pythonw daemon.py`，`-Highest`；注册 Highest 需管理员 PowerShell）。 |
| `fps_helper.py` / `install_fps_task.ps1` | FPS 辅助：`install_fps_task.ps1` 注册 SYSTEM 计划任务 `TerminalDeckFpsHelper`（开机启动），任务在 session 0 用 winlogon 的 SYSTEM 令牌把 `fps_helper.py --worker` 启动到活动控制台会话，worker 循环跑 PresentMon 并写 `runtime\fps.json`。注册/卸载需管理员。 |
| `config.json` | 默认 `{"rev":0,"pages":[[]]}`（与配置软件共用；可选字段 `port`/`host`/`inbox_dir`/`node_path`/`ncm_js`/`presentmon`/`nvidia_smi`/`notify_rules`） |
| `selftest.py` | 自测：子进程在随机端口 + 临时 config/收件箱 + `--dry-run` 启动 daemon，验证 /state 字段、/apps 热更新与图标 base64、/cmd 路由、/upload 落盘与重名、/event 弹窗→过期入列→已读→dsh_resolve、popup_click 不入列、/state 延迟等 |

## 运行

```powershell
# 前台（调试，看日志输出）
powershell -NoProfile -ExecutionPolicy Bypass -File .\run_daemon.ps1 -Foreground

# 后台静默（pythonw）
powershell -NoProfile -ExecutionPolicy Bypass -File .\run_daemon.ps1

# 开机自启（需管理员，自行确认后执行；非测试脚本自动做）
powershell -NoProfile -ExecutionPolicy Bypass -File .\install_autostart.ps1 -Highest
# 卸载
powershell -NoProfile -ExecutionPolicy Bypass -File .\uninstall_autostart.ps1
```

日志：`pc/logs/daemon.log`（滚动 3×1MB）。运行时文件：`pc/runtime/`（天气缓存、`smtc_cmd.txt`）。

Python：便携包使用内置 `runtime\python\python.exe`；源码运行时可用系统 Python 3，并通过 `-Python` 或环境变量 `TERMINAL_DECK_PYTHON` 指定。
依赖路径：`tools\` 下放 `node.exe`、`ncm.js`、`platform-tools\adb.exe`；`pc\bin\PresentMon.exe`；和风私钥放 `qweather_keys\ed25519-private.pem`（或用 `pc\settings.json` / 环境变量配置）。详见 `CONTRACT.md` 与 `packaging\assets\README_终端面板.md`。
也可用 `python daemon.py --port 8765 --host 127.0.0.1 --inbox-dir <你的 inbox 目录>` 直接运行。

## 自测

```powershell
cd pc
python selftest.py
```
自测**不会**执行真实音量/亮度/锁屏/息屏/重启/关机/启动应用/网易云收藏操作（daemon `--dry-run`），也不会碰真实 `config.json`（用临时配置副本）。

## 与通知 / DSH 插件的集成

- `/event`：`dsh` → `notifier.ingest_dsh(ev)`，返回 popup 的 id 记录到 sessionId 映射；`dsh_resolve` → `notifier.resolve_dsh(sessionId)` 并删除该会话在 `msg.items` 里的条目；`dsh_photo` 只记日志。
- `Notifier` 回调 `popup_expired` → 用 popup 的 id 加入 `msg.items`（未读、24h、时间 HH:MM）；`popup_clicked`/`popup_resolved` → 从列表移除且不入列；`dsh_click` → 后台线程激活 DSH 窗口并 POST `http://127.0.0.1:8766/open {"sessionId":...}`（桥不可用静默忽略）。

## 近期更新（2026-12-16）

- `adbwatch.py`：检测到设备新连接（或 daemon 启动时已有设备）后，除维护 `adb reverse` 外，还会通过 adb 执行
  ①`input keyevent KEYCODE_WAKEUP` 唤醒屏幕 ②`dumpsys window` 判断是否锁屏，有锁屏才 `wm dismiss-keyguard`
  ③`am start -n com.terminaldeck/.MainActivity --ez from_usb true` 拉起面板。`adb shell` 不受 Android 10+
  后台启动限制影响，所以不需要悬浮窗/后台弹出权限。可用 `settings.json` 的 `"adb_open_on_connect": false` 关闭。
- `metrics.py` / `fps_helper.py`：FPS 改为「当前前台窗口进程」的帧率（daemon 在用户会话把前台 exe 写入
  `runtime\foreground.json`，SYSTEM worker 读取后按该进程过滤 PresentMon CSV；前台非渲染程序显示 0 并显示前台程序名；
  取不到前台或没有匹配帧时回退旧的“帧数最多程序”逻辑）。采集窗口仍为 3 秒。
- `collect_logs.ps1`：一键收集反馈信息（手机型号/系统版本/分辨率、App 版本、App 崩溃日志、logcat、daemon 日志等，
  不含照片/密钥/cookie/配置），在桌面生成 `终端面板_反馈包_日期时间.zip`。
- `/cmd` 的 `popup_click/msg_click/call_click/call_answer/call_hangup` 先交 `notifier.handle_cmd(cmd)`；`msg_click` 未带 `source` 时 daemon 按消息存储补上（`STEAM`/`DSH`）。
- 照片：`/upload` 落盘 `<inbox>\snap_YYYYMMDD_HHMMSS.jpg`（同秒重名 `_1`、`_2`…，先写 `.part` 再原子改名），随后调用 notifier/module 上的照片钩子（若有）；否则依赖 DSH 插件自带 inbox 目录监听做注入（插件注入后回执 `POST /event {"type":"dsh_photo","path":...}`）。

## 已知限制 / 需联调项

- **FPS**：Windows 11 26H2 下计划任务启动的用户会话进程跑 PresentMon 会 `failed to start trace session: access denied`（UAC 提权的 shell 里则正常）；非提权/普通用户即使进了 Performance Log Users 组也不行；SYSTEM 任务直接跑又因 session 0 无法建 hotkey 窗口失败（`failed to create hotkey window`）。现方案：SYSTEM 任务在 session 0 将 `fps_helper.py --worker` 用 winlogon 的 SYSTEM 令牌启动到活动控制台会话（session 1，WinSta0\Default），worker 里 PresentMon 正常抓帧，写 `runtime\fps.json`（约每 4 秒），daemon 的 `FpsCollector.snapshot()` 读 15 秒内新鲜文件；读不到时回退到 daemon 自采集。实测 daemon `/state` 的 `fps` 能显示 `value/low1/avg/app`。注意：`fps_helper.py` 写 pid 文件 `runtime\fps_worker.pid`，任务重启时若 worker 还活着则不重复启动。若未来系统版本允许普通计划任务跑 ETW，这套 helper 可简化回直接采集。
- **CPU 温度**：本机 `MSAcpi_ThermalZoneTemperature` 无实例可用，`Win32_Perf...ThermalZoneInformation` 只有主板区域温度（27.9℃ 不代表 CPU），故 `cpu.temp` 固定 0；`freq_ghz` 为注册表标称频率（3.2GHz）非实时睿频。
- **网速**：PDH 对所有 `Network Interface(*)` 求和（含虚拟/隧道网卡但空闲时为 0），单位 bytes/s；与 Windows 任务管理器显示的网卡流量可能有微小差别。
- **媒体**：SMTC 只看到系统媒体会话（网易云/终端电台/Mineradio/浏览器标签等实现 SMTC 的播放器）；`source` 映射为 `cloudmusic`/`mineradio`/`terminal_radio`/其它 exe 名；`media.pos` 由 worker 每秒上报并按播放状态外推。`smtc_worker.ps1` 常驻 PowerShell 约占 90~100MB 内存（Windows PowerShell + WinRT 固有开销），daemon Python 本体约 35MB；没有媒体会话时 worker 仍在轮询（每 3s 心跳）。
- **网易云匹配**：按歌名+歌手搜索（`ncm.js search`）取最佳匹配 id；翻唱/同名/版本差异可能匹配错，歌词与 liked 以匹配到的 id 为准；`liked_known=false` 表示未匹配或 likelist 获取失败。登录过期需按终端电台原方式重新扫码。
- **音量/亮度**：亮度仅笔记本内屏 WMI（`WmiSetBrightness`）；无内屏或 WMI 失败时 `set_brightness` 返回 `ok:false`，`/state.ctrl.brightness` 保留上次值（初始 0）。`ctrl` 每 45s 与每次设置命令后刷新。
- **duplicate launch**：应用进程在运行但无可见窗口时 `launch_app` 返回 `ok:true, action:"running"` 不再启动第二个实例；`.lnk` 目标解析失败时按 `.lnk` 直接 shell 启动。
- daemon 被强杀（非 Ctrl+Break）时不会执行清理；正常停止用 `Ctrl+Break`/任务停止。SMTC worker 有 stop 时主动 kill 逻辑（selftest 已验证无残留）。

## v1.8 新增模块（2026-12-16）
- `media.py`：跟踪当前媒体（SMTC 或终端电台）后统一用网易云搜索补齐元数据；新增完整歌词（`/lyrics`，整句 + 翻译 `tr`）、封面缓存（`runtime/covers/<sid>.jpg`，`/cover?id=<sid>`）、`/state.media` 增加 `album/cover_id/lyric_id/lyrics_rev`；`parse_lyric_rows()` 合并翻译。终端电台源同样可通过歌名+歌手匹配歌词/封面。
- `weather.py` + `qweather.js`：`/state.weather` 增加 `humidity/feels/wind_dir/wind_speed/updated/hourly[]/daily[]`；和风走 `weather/now` + `weather/24h` + `weather/3d`，失败回退 Open-Meteo（`current` + `hourly` + `daily`）；旧版缓存缺字段会强制下次刷新。
- `timers.py`：电脑端闹钟/倒计时服务（`runtime/timers.json` 持久化，最多 3 个闹钟，单次/每天，稍后 5 分钟；倒计时预设/自定义由手机端发起）。到点时用 `winsound` 循环播放 `C:\Windows\Media\Alarm01.wav`（回退系统提示音），并通过 `/state.timer_popup` 下发弹窗；`/cmd` 增加 `alarm_add/alarm_update/alarm_toggle/alarm_delete/timer_dismiss/timer_snooze/countdown_set(S start)/countdown_start/countdown_pause/countdown_reset`。`--dry-run` 下不发声。
- `spectrum.py` + `spectrum_worker.ps1`：后台 PowerShell 内嵌 C# 的 WASAPI 回环采集（默认输出设备混音格式，2048 点 FFT + 汉宁窗，16 段 40Hz~16kHz 对数频带，归一化 0..1），约 80ms 输出一行 JSON；daemon 汇总为 `GET /spectrum`（2 秒无新数据回退全 0）。`selftest.py` 新增 `/lyrics`、`/spectrum`、闹钟/倒计时命令与歌词翻译解析检查（80 项通过）。
- `phone_shots.py`（后续追加）：手机系统截屏自动同步。每 1.5s 通过 adb 轮询所有在线设备 → 自动发现截图目录（Pictures/Screenshots、DCIM/Screenshots、含截屏/截图/Screenshot 的目录，按小写去重，避免 /sdcard 大小写不敏感导致重复）→ 发现新文件后用 `adb pull` 拉到 inbox，命名 `snap_YYYYMMDD_HHMMSS.png`（同秒加 `_1`），由 DSH 插件现有 inbox watcher 注入当前会话输入框草稿（不自动发送）。首次连接基线已有截图；已见文件名持久化 `runtime/phone_shots.json`；不改/不删手机原图；daemon `--dry-run` 下不启动。手机端无需改动。
- `phone_shots.py` 提速（08:36）：轮询间隔 0.5s；稳定态每次仅一次 `ls -1t '<dir>' | head -16` 单 adb shell 调用（不再对 2000+ 张截图逐个 stat；`stat glob` 仅基线/迁移用）；新文件写入 inbox 后立即 best-effort POST `http://127.0.0.1:8766/photo` 给 DSH 桥（插件 inbox watcher 作为兜底/去重）；PNG/JPEG 完整性校验避免半截文件；K10 实测文件出现后约 1.05s 拉到 inbox。注意：设备重连（重新插线/重启 adb 服务后）首次基线会记录当前已有文件，期间新文件可能被记为已见，如遇漏传可拔插后重截或删除 `runtime/phone_shots.json` 中对应 serial 条目重基线。
- 天气位置选择（08:5x）：`weather.py` 新增 `weather_location` 手动覆盖（存 `pc\settings.json`，重启保留；清除即恢复自动定位）、`search(q)`（和风 GeoAPI 优先，回退 Open-Meteo geocoding）；`qweather.js` 新增 `search <关键词>` 模式；daemon 新增 `GET /weather/search?q=` 与 `/cmd weather_set_location`（`{name,lat,lon}` 或 `{auto:true}`），切换后立即后台刷新天气。
