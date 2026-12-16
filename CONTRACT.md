# 终端面板 · 工程接口契约

本文件是各模块之间的接口约定（HTTP 字段、命令、配置与模块边界）。
界面逻辑坐标 480×800 / 800×480。

## 目录结构
```
terminal_deck\
  CONTRACT.md
  android\       手机端 App 源码 + build.ps1 + build\ .apk
  pc\            电脑端后台服务（Python 3）+ PowerShell 辅助 + config.json
  configapp\     电脑端快捷页配置软件（C# WinForms，csc 编译）
  dsh-plugin\    DSH 插件包（通知事件 / 会话选中 / 照片注入）
  packaging\     便携包构建脚本与说明模板
inbox\            拍照上传目录 snap_YYYYMMDD_HHMMSS.jpg（位于安装目录或配置的 inbox_dir）
```

## 运行时环境
- 手机：Android 5.0+（已实测 Android 7.1.1 480×800 与 Android 14 1080×2412）
- adb：`tools\platform-tools\adb.exe`（或环境变量 `TERMINAL_DECK_ADB`）
- JDK17：`tools\android\jdk-17.0.12+7`
- build-tools：`tools\android\build-tools\android-14`（aapt2/d8/apksigner/zipalign）
- keystore：本机签名密钥（不入版本库；通过环境变量/参数或 `android\signing.local.json` 指定）
- Android SDK platform 25（android.jar）：
  `tools\android\platform-25\android-7.1.1\android.jar`
  （下载 https://dl.google.com/android/repository/platform-25_r03.zip 并解压其中的 `android-7.1.1/android.jar`/`android-25/android.jar`）
- Python 3.12（便携包内置 `runtime\python\`，带 Pillow/numpy）
- Node 22（便携包 `tools\node.exe`，有 crypto/fetch）
- 网易云工具：`tools\ncm.js` + `node_modules\NeteaseCloudMusicApi` + 用户自己扫码生成的 `.cookie`（`userId` 通过 `pc\settings.json` 的 `netease_uid` 或环境变量 `NETEASE_UID` 配置）
- PresentMon：`C:\Program Files\NVIDIA Corporation\FrameViewSDK\bin\PresentMon_x64.exe`（支持 `--output_stdout --no_console_stats` 等）
- nvidia-smi：`C:\Windows\System32\nvidia-smi.exe`
- 和风天气 QWeather（可选，JWT EdDSA）：
  - 用户在 `pc\settings.json` 配置 `qweather_host`、`qweather_iss`、`qweather_sub`、`qweather_kid`，私钥放 `qweather_keys\ed25519-private.pem`（Ed25519 PKCS8 PEM）
  - JWT：header `{"alg":"EdDSA","kid":<kid>}`；payload `{"iss":<iss>,"sub":<sub>,"iat":now-30,"exp":now+900}`；base64url 无填充；用 Ed25519 签 `header.payload`；请求头 `Authorization: Bearer <jwt>`
  - 实时天气：`GET /v7/weather/now?location=<id 或 lon,lat>` → `now.temp`, `now.text`, `now.icon`
  - 城市/区县：`GET /geo/v2/city/lookup?location=<城市名|lon,lat>` → `location[].name/id/adm1/adm2`
  - 请求建议带 `Accept-Encoding: identity`（否则返回 gzip）
- Windows 定位：PowerShell WinRT `Windows.Devices.Geolocation.Geolocator`（本机已开启定位服务，实测 WiFi 定位 ~58m；可取得 lat/lon）；失败回退 IP 定位（`https://whois.pconline.com.cn/ipJson.jsp?json=true` 返回 GBK，Node `TextDecoder('gbk')` 可解）
- 天气刷新：每小时一次；定位更新：网络变化/定时（如 10~30 分钟）一次

## HTTP 协议（电脑服务 ↔ 手机 App）
电脑服务监听 `127.0.0.1:8765`（端口可配置）。手机通过 `adb reverse tcp:8765 tcp:8765` 访问 `http://127.0.0.1:8765`。
所有响应 `Content-Type: application/json; charset=utf-8`。

### GET /state  （手机每秒轮询）
```json
{
  "ts": 1765790000,
  "clock": {"time": "23:47", "date": "2026-12-15", "weekday": "TUE"},
  "weather": {"temp": 8, "text": "多云", "city": "西安市 雁塔区"},
  "system": {
    "net_up": 1200000, "net_down": 3400000,
    "cpu": {"pct": 37, "temp": 52, "freq_ghz": 3.2},
    "gpu": {"pct": 61, "temp": 67, "vram_used_gb": 5.2, "vram_total_gb": 6.0},
    "ram": {"pct": 58, "used_gb": 9.2, "total_gb": 16.0}
  },
  "fps": {"value": 144, "low1": 121, "avg": 140, "app": "鸣潮", "gpu_pct": 61},
  "media": {
    "title": "夜に駆ける", "artist": "YOASOBI", "pos": 222, "dur": 261,
    "playing": true, "liked": false, "liked_known": true, "source": "cloudmusic",
    "lyric": "走り出す夜を越えて 君へ"
  },
  "msg": {
    "unread": 3,
    "items": [
      {"id": "m1", "source": "DSH", "time": "12:45", "text": "DSH 正在等待你的回应/确认", "read": false, "ts": 1765790000}
    ]
  },
  "popup": {
    "id": "p1", "kind": "notify", "source": "STEAM", "tag": "STEAM",
    "title": "", "text": "张三：今晚来不来一起打？",
    "created_ms": 1765790000000, "expires_ms": 1765790020000, "bar_pct": 72
  },
  "call": {
    "id": "c1", "source": "WECHAT", "kind": "voice", "tag": "WECHAT · 语音通话",
    "name": "张三", "sub": "邀请你语音通话…", "state": "ringing"
  },
  "ctrl": {"volume": 62, "muted": false, "brightness": 80},
  "apps_rev": 3
}
```
- `popup` 与 `call` 任一可为 `null`；`popup` 是 20 秒独立通知（DSH/Steam）；`call` 是微信/QQ 通话弹窗（无超时，跟电脑通话窗口存在而存在）。
- `media` 可为 `null`；`lyric` 为空串时手机不显示歌词行。
- DSH 通知：① 等待回应/确认 ② 对话请求已完成。Steam 通知：`谁谁谁：内容`。微信/QQ 仅通话。
- `msg.items` 保留 24 小时；未读角标 = 未读条数；一键已读只把 `read` 全置 true（不触发窗口）。
- `popup` 20 秒内没点 → 自动进 `msg.items`（未读）；20 秒内点了/电脑处理了 → 不进入。
- `apps_rev`：快捷页配置版本号（配置软件每次保存 +1），手机发现变化后重新 GET /apps。

### GET /apps
```json
{"rev": 3, "pages": [[{"name": "Chrome", "icon": "<base64 PNG 终端绿图标>"}, null, null, null, null, null, null, null]]}
```
固定每页 8 个槽位（顺序：竖屏从左到右、从上到下；横屏为同样 8 个的旋转展示）。null 为空格。
图标 PNG 建议 96×96 或 128×128、透明底/黑底+绿色线条，纯色终端绿单色。

### POST /cmd  （JSON body）
- `{"type":"media_prev"}` / `media_toggle` / `media_next`
- `{"type":"media_like"}`   // 对当前曲目收藏/取消收藏（同步网易云）
- `{"type":"msg_read_all"}` // 一键已读（只清角标）
- `{"type":"msg_click","id":"..."}` // 激活该消息对应的电脑窗口；由电脑判定是否已处理
- `{"type":"popup_click","id":"..."}` // 点击 20 秒通知 → 激活对应窗口，手机弹窗关闭，不记入消息列表
- `{"type":"call_click","id":"..."}` // 点击通话弹窗 → 激活电脑通话窗口
- `{"type":"call_answer","id":"..."}` / `{"type":"call_hangup","id":"..."}`
- `{"type":"set_volume","value":62}` / `set_brightness` / `mute_toggle`
- `{"type":"lock"}` / `screen_off` / `restart` / `shutdown`   // 重启/关机由手机长按5秒后发送，电脑直接执行
- `{"type":"launch_app","page":0,"slot":2}` // 启动/激活配置的电脑应用
返回 `{"ok":true}` 或 `{"ok":false,"msg":"..."}`。

### POST /upload  （raw image/jpeg body；可选头 `X-Filename: xxx.jpg`）
- 保存到配置的 `inbox_dir\snap_YYYYMMDD_HHMMSS.jpg`（同一秒重名加序号）
- 触发"照片进入 AI 聊天"：交给 DSH 插件/桥接（见 DSH 一节）；无论插件成否，文件必须落盘
- 返回 `{"ok":true,"path":"<inbox>\\snap_....jpg"}`

### POST /event  （DSH 插件 / 通知模块调用）
```json
{"type":"dsh", "event":"waiting"|"completed", "sessionId":"...", "sessionTitle":"...", "text":"..."}
{"type":"dsh_resolve", "sessionId":"..."}         // 用户在电脑上鼠标选中该会话 → 清除该会话的通知/列表项
{"type":"dsh_photo", "path":"<inbox>\\snap_...jpg"}  // 照片注入完成回执（可选）
```
返回 `{"ok":true}`。

### 电脑端内部模块边界
- `pc/daemon.py`：HTTP 服务 + /state 组装 + /cmd 分发 + /upload + /event（主线程/B 实现）
- `pc/weather.py`：和风 JWT + Windows 定位 + 缓存（每小时刷新）
- `pc/media.py`：SMTC 读当前媒体/控制 + 网易云歌词/收藏（复用 ncm.js）
- `pc/metrics.py`：CPU/GPU/RAM/网速/FPS（nvidia-smi + PresentMon + Windows 计数器）
- `pc/actions.py`：音量/亮度/静音/锁屏/息屏/重启/关机/锁屏 等（PowerShell/C# 辅助）
- `pc/notifications.py`：Steam/微信/QQ 窗口监听、消息提取、点击激活、接听/挂断、已处理判断、DSH 事件接入（E 实现）
- `pc/apps.py`：快捷页 config.json 读取、/apps 输出、launch_app（B 实现）
- `configapp/`：WinForms 配置软件（C 实现），读写同一个 `pc/config.json`
- `dsh-plugin/`：DSH 插件（D 实现）

## 快捷页 config.json（位于 `pc\config.json`，与配置软件共用）
```json
{
  "rev": 3,
  "pages": [
    [
      {"name":"Chrome","path":"C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe","icon":"icons/abc123.png"},
      null, null, null, null, null, null, null
    ]
  ]
}
```
- 每页固定 8 槽；不自动补位/排序；删空页后 rev 也要更新
- `icon` 为相对 `pc\` 的图标路径（PNG）；图标由配置软件在添加时生成（终端绿单色）
- 启动：path 存在则启动；已开着尽量把窗口调到前台（按进程/窗口枚举匹配，best effort）

## 手机端（Android）要点（A 实现）
- 包名建议 `com.terminaldeck`；应用名「终端面板」；targetSdk 25 / minSdk 24；Java；aapt2+d8 手工构建（build.ps1）
- 全屏、横竖屏自适应（respect 系统自动旋转设置，不强制锁方向）；布局/配色/文案按 mockup 脚本逻辑坐标（480×800 / 800×480，使用实际 px）
- 屏幕常亮；固定亮度不动系统亮度
- 广播监听 `ACTION_POWER_CONNECTED` / `ACTION_POWER_DISCONNECTED`：只对 USB（或 AC? 以 USB 为主，插充电头不拉起）→ 亮屏启动 Activity；拔线 finish 回桌面；`FLAG_SHOW_WHEN_LOCKED | FLAG_TURN_SCREEN_ON | FLAG_KEEP_SCREEN_ON`
- 页面：
  1. 启动动画（仿终端电台启动页，Logo「终端面板」无透视，副标题 `T E R M I N A L   P A N E L`，进度条动画 ~1.5s；两方向布局）
  2. 信息仪表页（两方向，按最新 mockup：网速+CPU/GPU/RAM 中心轴、SYSTEM 分区垂直居中、FPS、正在播放歌名滚动+一行歌词、进度条、控制键+收藏、调节键、切换键）
  3. 快捷应用页（竖 2×4 / 横 4×2，终端绿图标无名称，8 槽/页，多页左右滑动，右上角页码圆点，切换键「快捷」高亮）
  4. 调节弹窗（点击遮罩关闭 / X 关闭）：音量滑块、亮度滑块（拖动结束 POST set_volume/set_brightness）、静音/锁屏/息屏/重启/关机；重启/关机长按 5 秒，进度条在弹窗标题下方分隔线位置，松手取消；弹窗底部提示文案
  5. 消息列表浮层（点击信息框）：右上角 `一键已读` + X；列表项来源/时间/内容、未读绿点实心、已读暗色；点击项 POST msg_click
  6. 20 秒通知弹窗（popup 非 null 时显示在界面顶部；带倒计时进度条；点击 POST popup_click 并立即关闭；本地倒计时结束自然消失）
  7. 通话弹窗（call 非 null 时显示大号卡片 + 遮罩）：来源/来电人/提示 + 接听/挂断按钮；点击卡片 POST call_click；接听/挂断 POST call_answer/call_hangup；call 消失即关闭
  8. 拍照：按钮/实体相机键 → 调**原厂相机** `ACTION_IMAGE_CAPTURE` + FileProvider 输出临时文件 → 返回确认界面（缩略图 + 上传/取消）→ 上传 POST /upload → 成功提示 → 回仪表；后置默认，原厂相机界面不改
- 权限：INTERNET、CAMERA（首次启动可在 Activity 里 requestPermissions；也可用 `adb shell pm grant com.terminaldeck android.permission.CAMERA`），FileProvider 配置
- 物理相机键：插线 App 前台时 `onKeyDown` 拦截 KEYCODE_CAMERA(27)/KEYCODE_FOCUS(80) 触发拍照；拔线后不拦截（App 已退出）
- 端口可在代码里写死 8765（加配置）
- 手机设计基准 480×800 px / 800×480 px；按实际 `getResources().getDisplayMetrics()` 尺寸缩放布局（比例适配）
- 在真机上可通过 `adb install -r` 安装测试；截图 `adb exec-out screencap -p > x.png` 自查（A 可做）

## DSH 插件（D 实现）
需求：
1. 监听 DSH 事件并 POST 到 `http://127.0.0.1:8765/event`：
   - agent 等待用户回应/确认（`event:"waiting"`，text 例「DSH 正在等待你的回应/确认」）
   - 对话请求已完成（`event:"completed"`，text「对话请求已完成 · 点击查看」）
   - 用户在界面上选中/打开某个未看的会话（`dsh_resolve` + sessionId）
2. 照片注入：手机 POST /upload 落盘后，让该照片作为一条用户图片消息进入当前 DSH 会话聊天窗口（即"出现在 AI 的消息框里"）。
   - 先查 DSH 的插件/会话/附件 API（技能 dsh-doc）
   - 不可行时给出可行退路并实现（如自动发送带图片路径的文本提示 / 调用 session 消息 API）
3. **禁止**：不要杀/重启正在运行的 DSH 进程；不要直接改 `%USERPROFILE%\.dsh\profiles\desktop` 配置（把可用 bundle 放到 `dsh-plugin/`，写清安装步骤/脚本，主线程或用户按键后再安装）。可在隔离的临时 DSH_HOME 里测试。
4. 交付：插件源码 + 安装说明 + 自测结果/可行性结论。

## 通知模块（E 实现，pc/notifications.py）
- Steam：检测 Steam 弹窗消息（窗口类/标题/UI Automation 文本），格式「谁谁谁：什么什么什么」→ 20 秒 popup；点击 → 把对应 Steam 聊天窗口调到前台；在电脑上处理（窗口被操作/关闭/通知消失）则撤掉弹窗/移除列表项
- 微信/QQ：只监听语音/视频通话窗口出现/消失 → call 对象（source/kind/tag/name/sub/state）；点击 → 激活通话窗口；接听/挂断 → 通过 UI Automation 点通话窗口的对应按钮（按本机实际版本适配，需实测）；普通文字消息不提示
- DSH 事件通过 HTTP /event 接入（由 daemon 转发）
- "在电脑上处理了"的判定：窗口被激活操作/关闭（近似，可说明误差）
- 交付：`pc/notifications.py`（提供接口 `class Notifier`：`tick(state)` 或后台线程更新回调；`handle_cmd(cmd)->bool`；`popup_for_state()` / `call_for_state()`），并附独立测试脚本；与 `pc/daemon.py` 的集成按 CONTRACT.md 的 /state 字段
- 环境：微信/QQ/Steam 可能当前未运行，测试用可控窗口/模拟环境并说明哪些需要真机联调；不要改这些软件配置

## 电脑端配置软件（C 实现，C# WinForms）
- 编译：`C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe`（.NET Framework 4.x）；产物 `configapp\终端面板分配界面.exe`
- 界面按 `mockups\ui_config.png`（终端风黑底绿字自绘；4×2 格子；顶部页签 + 页切换、`+ 加页`、`删除页面`、X；右侧搜索框 + 电脑应用候选列表；底部提示）
- 候选：扫描开始菜单（Common/User Start Menu .lnk）+ 桌面快捷方式 + 手动添加 .exe；搜索框过滤
- 拖拽：支持从候选列表拖到任意空格；也支持从资源管理器/桌面 OLE 拖 `.lnk/.exe` 进来（WinForms DragDrop + FileDrop/Shell 解析）
- 格子：固定 8 槽，不自动补位/排序；拖入后图标转终端绿单色 PNG 存 `pc\icons\`；重复放置/替换/删除按直觉；删除页面时有应用则弹确认框「当前页面还有应用 / 是否删除页面？」取消/删除；空页直接删；加页追加空页（保持至少 1 页）
- 保存写 `pc\config.json`（含 rev 自增）；运行配置软件不需要手机连接
- 与 daemon 的配置格式见上文
- 交付：源码 + exe + 使用/编译说明 + 至少离线自测（生成 config.json、图标）

## 协作规则
- 子 agent 只写自己的目录，不修改其他目录/不改 CONTRACT.md；需要跨模块约定时输出报告给主线程
- 每个交付点完成后给主线程一份简短报告：做了什么、产物路径、如何运行/测试、遗留问题/需要主线程配合
- 代码要求可运行、有基本错误处理；避免过拟合测试；UI 以 mockup 为准；文案中文
- 不要用沙箱审批（本会话 approval 已关闭，直接做）；不要碰系统关键区域 (C:\Windows 等) 写文件，除安装测试（必要时用工作区/临时目录）

## v1.8 增量（2026-12-16，二级详情页）
手机端 v1.8.0 / versionCode 11。主仪表四个分区整块可点（标题旁 `▸` 提示）：顶部时间区→时间详情、SYSTEM→系统详情、FPS→FPS 详情、NOW PLAYING（非控制区）→音乐详情；点 [<< 返回] 或系统返回键回仪表。其余按钮（信息/快捷/调节/CAM/MSG/上一首/播放/下一首/收藏）保持原功能。

### GET /state 新增字段
- `weather` 在原有 `temp/text/city/via` 基础上增加：`humidity`(%), `feels`(°C), `wind_dir`, `wind_speed`(m/s), `updated`("HH:MM"), `hourly`:[{`time`:"HH", `temp`, `kind`:"sun|suncloud|cloud|rain|snow|fog", `text`, `pop`}], `daily`:[{`date`:"MM-DD", `kind`, `text`, `temp_max`, `temp_min`}]。和风优先，失败回退 Open-Meteo。
- `media` 增加：`album`, `cover_id`（网易云歌曲 id 字符串，封面已缓存时非空）, `lyric_id`, `lyrics_rev`（歌词每次更新递增）。
- `alarms`: [{"id","hour","minute","repeat":"daily"|"once","enabled","label","next":"今天"|"明天"}]（最多 3 个，电脑端持久化）
- `countdown`: {"total","remain","running"}（秒；电脑端计时）
- `timer_popup`: {"id","kind":"alarm"|"countdown","alarm_id","time":"HH:MM","text","snooze":bool,"repeat"} 或 null。到点时电脑端循环播放系统提示音（daemon 所在会话）并下发此字段，手机在任何页面弹小窗；点「停止」/「稍后 5 分钟」后由 `/cmd` 清除。

### 新增 GET 接口
- `GET /lyrics` → {"ok":true,"id":"<sid>","title","artist","rev":N,"lines":[{"t":秒,"text":"整句","tr":"翻译或空串"}]}
- `GET /cover?id=<cover_id>` → 原始图片字节（image/jpeg；`runtime/covers/<sid>.jpg` 缓存，缺失时尝试即时下载）；失败 404 JSON。
- `GET /spectrum` → {"ok":true,"ts":ms,"bands":[16 个 0..1 浮点]}；电脑端 WASAPI 回环采集默认输出设备（spectrum_worker.ps1，~12Hz 刷新），超过 2s 无新数据返回全 0。

### POST /cmd 新增命令
- `alarm_add` {hour, minute, repeat:"daily"|"once", label?} → {ok, id}；`alarm_update` {id, hour?, minute?, repeat?, label?}
- `alarm_toggle` {id, enabled?}；`alarm_delete` {id}
- `timer_dismiss` {id}（停止响铃并关闭弹窗；倒计时同时复位）
- `timer_snooze` {id}（仅 daily 闹钟；5 分钟后再次提醒）
- `countdown_set` {seconds, start?}（设置并可选立即开始）；`countdown_start` / `countdown_pause` / `countdown_reset`

### 手机端详情页布局规则
- 虚拟画布沿用 DeckView：竖屏 480×800（legacy）/ 480×`480*vh/vw`（tall，≥880）；横屏 800×480（legacy）/ `480*vw/vh`×480（tall，≥880）。
- 横屏（任意宽度）统一参数化左右两栏；竖屏 legacy 独立紧凑布局；竖屏 tall 以 480×1072 设计稿为基准等比居中（K10 20:9 为 1:1）。
- 音乐详情页：横屏左右两块等大对齐面板（左封面+信息+磁带，右歌词+频谱+按键），进度条横跨全屏宽度；竖屏单列；进度条只读不可拖。频谱只在音乐详情页且播放中约 13Hz 轮询 `/spectrum`，离开即停。
- 历史曲线（CPU/GPU/RAM/网速/FPS）为手机端本地环形缓冲，随每次 `/state` 采样，最多 60 个点。

### 手机系统截屏自动同步（2026-12-16 新增）
- `pc/phone_shots.py`：daemon 后台线程（非 `--dry-run` 时启动）每 ~1.5s 用 adb 轮询所有在线设备（所有连接的手机都会同步）。自动探测截图目录（`/sdcard/Pictures/Screenshots`、`/sdcard/DCIM/Screenshots`、`/sdcard/Screenshots`、名称含 Screenshot/截屏/截图 的目录，大小写去重）。用手机自带方式截屏后，新出现的图片文件会被 `adb pull` 到 inbox，命名为 `snap_YYYYMMDD_HHMMSS.png`（同名加序号），由现有 DSH 插件 inbox watcher 作为草稿附件放入当前会话输入框（不自动发送）。
- 首次见到某序列号设备时把已有截图记为基线（不补传旧图）；已同步文件名保存在 `runtime/phone_shots.json` 防重复；不修改/删除手机原图；需要手机 USB 调试已授权（面板/其他 App 在前台均可）。无需手机端改动。
- 速度优化（2026-12-16 08:36）：轮询间隔 0.5s；稳定态用一次 `ls -1t '<dir>' | head -16`（单次 adb shell，避免对上千张旧图逐个 stat；启动基线/迁移仍用一次性 stat glob）；k10 实测新截图保存后约 1.0s 拉到 inbox；写入 inbox 后立即 best-effort `POST http://127.0.0.1:8766/photo {"path": dest}` 通知 DSH 桥，不等插件 1.5s×2 的 inbox 轮询；PNG 校验 IEND、JPEG 校验尾部 FF D9 防半截文件。目录名大小写去重、30s→300s 才重新发现目录（未找到目录时 5s）。

### 天气位置选择（2026-12-16 08:5x 新增）
- 电脑端 `weather.py` 支持手动位置覆盖，持久化在 `pc\settings.json` 的 `weather_location: {"name","lat","lon"}`；存在时所有提供方都用该坐标并把 `weather.city` 显示为 `name`，立即强制刷新（不再等 Windows 定位）。
- `GET /weather/search?q=<关键词>` → `{"ok":true,"results":[{name,adm2,adm1,lat,lon,city,label,source}]}`，最多 10 条；和风 GeoAPI（`qweather.js search`）优先，失败回退 Open-Meteo geocoding。
- `POST /cmd {"type":"weather_set_location","name":"运城 夏县","lat":35.14,"lon":111.22}` 保存覆盖并立即刷新；`{"type":"weather_set_location","auto":true}` 清除覆盖恢复自动定位（Windows 定位→IP）。
- 面板端：时间·天气详情页「时钟·天气」标签下城市名带 `▸` 可点，弹出「选择位置」小窗：原生 EditText 搜索框（叠加在自绘 Canvas 上，弹系统键盘）、最多 4 条候选（点击即切换并关闭）、底部「自动定位」按钮；弹窗固定在画布顶部 270 逻辑像素高，软键盘不缩放画布（SOFT_INPUT_ADJUST_NOTHING），竖屏/横屏均可见。`[<< 返回]`/系统返回键/右上角 × 关闭弹窗。
