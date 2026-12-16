# 终端面板 · Android 手机端（com.terminaldeck）

Android 5.0+（minSdk 21 / targetSdk 25）Java 应用，单个自绘 View 实现契约与 mockup 的全部界面；手工构建
（aapt2 + javac + d8 + zipalign + apksigner v2/v3），不依赖 AndroidX / Gradle。

## 目录

```
android\
  AndroidManifest.xml
  res\                     图标、颜色、主题、字符串
  src\com\terminaldeck\
    DeckApp.java           全局未捕获异常处理：崩溃堆栈写入外部应用目录 crash_*.txt
    MainActivity.java      沉浸式全屏 / 屏幕常亮 / 相机键拦截 / 原厂相机拍照流程 / USB 拔线退出
    DeckView.java          全部页面与弹窗的 Canvas 绘制 + 触摸手势 + 本地倒计时/长按5秒进度 + 长屏自适应排版
    TerminalClient.java    HTTP：轮询 /state(1s)、按 apps_rev 拉 /apps、POST /cmd、POST /upload
    UsbPowerReceiver.java  插 USB（电脑）拉起面板；插充电头不拉起
    CaptureProvider.java   极简 FileProvider（content://com.terminaldeck.files/capture/<name>）
  test\
    mock_server.py         本地 mock（默认 127.0.0.1:18765，不占正式 8765）
    shots\                 真机截图
  make_icons.py            生成启动图标
  build.ps1                构建脚本
  build\terminal-deck.apk  构建产物
```

## 构建

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
```
需要 JDK17 / build-tools(android-14) / platform-25 android.jar，默认从仓库上一级的 `tools\android\` 查找
（也可用 `-ToolsRoot` 或环境变量 `TERMINAL_DECK_TOOLS` 指定）。签名信息通过 `-Keystore` / `-KeystorePass` / `-KeyAlias`、
环境变量 `TERMINAL_DECK_KEYSTORE*`，或本机未入版本库的 `android\signing.local.json` 提供
（示例：`{"keystore":"D:\\keys\\my.keystore","keystorePass":"******","keyAlias":"mykey"}`）。
产物 `build\terminal-deck.apk`（约 100 KB，当前 v1.8.0 / versionCode 11）。

## v1.8 二级详情页（2026-12-16）
- 主仪表整块分区可点：顶部时间/天气区→时间详情（页内三标签：时钟·天气 / 闹钟 / 倒计时）；SYSTEM→系统详情；FPS→FPS 详情；NOW PLAYING 非控制区→音乐详情。分区标题旁带 `▸`，按下有整块高亮。点 [<< 返回] 或系统返回键回仪表；其余按键功能不变。
- 音乐详情：专辑封面（`/cover`，绿调处理；无封面时占位）、歌名/歌手/专辑/来源、5 行滚动歌词（当前行 `▸` 高亮，带翻译时显示在下方）、16 段真实频谱（电脑端 WASAPI 回环 `GET /spectrum`，仅音乐详情且播放中轮询 ~13Hz）、磁带双盘动画与 A/B 面、上一首/播放暂停/下一首/收藏、全宽只读进度条。
- 系统/FPS 详情：大号数值 + 最近 60 秒本地历史折线（CPU/GPU/RAM/网速、FPS 含 144/120/60 参考线）；信息每秒从 `/state` 刷新。
- 时间详情：大时钟/日期、当前天气（湿度/风速/体感）、逐小时、未来 3 天（`/state.weather` 新增字段）；闹钟（最多 3 个，单次/每天，电脑端响铃）与倒计时（预设 1/3/5/10/15/30 分 + 自定义，开始/暂停/重置）均通过 `/cmd` 遥控电脑端。
- 到点弹窗：电脑端下发 `timer_popup` 时在任意页面居中弹小窗，闹钟可「稍后 5 分钟 / 停止」（单次闹钟只有停止），倒计时只有「停止」；点后本地立即隐藏并发 `/cmd`（若 2.5s 后仍存在会重新显示，避免丢点击）。
- 多分辨率：横屏（800×480 legacy / 1072×480 及任意宽 tall）参数化两栏；竖屏 legacy 480×800 独立紧凑布局；竖屏 tall 以 480×1072 设计稿等比居中铺满（K10 20:9 1:1）；触摸热区与绘制使用同一套坐标/分支。
- `TerminalClient` 新增 `/lyrics`、`/cover?id=`、`/spectrum` 拉取与回调（主线程）；音乐详情页播放时 `setSpectrumWanted(true)`。
- v1.8.0 追加（08:5x）：天气位置选择。时间·天气→时钟·天气页城市名带 `▸` 可点，弹出画布内「选择位置」小窗（固定顶部 270 逻辑像素高，软键盘不缩放画布）；搜索框用 MainActivity 叠加的原生绿色主题 EditText（SOFT_INPUT_ADJUST_NOTHING），输入城市/区县（支持中文），260ms 防抖后通过 `TerminalClient.fetchWeatherSearch` → `GET /weather/search` 拉候选项（显示 4 条）；点候选发送 `/cmd weather_set_location` 并关闭，底部「自动定位」发送 `{auto:true}`；× / 返回键关闭并收起键盘。`[<< 返回]` 逻辑不变。

## 安卓版本与分辨率适配（v1.4 ~ v1.7.3）

- **Android 5.0+**：`minSdk 21`；运行时相机权限仅 `SDK_INT >= 23` 时申请（5.x/6.0 安装时授权）；`usesCleartextTraffic=true`。
- **自动拉起**：主要由电脑端 `adbwatch.py` 在设备连接时执行 `KEYCODE_WAKEUP → 是否需要 dismiss-keyguard → am start`；
  `adb shell` 绕过 Android 10+ 后台启动限制，无需悬浮窗权限。手机侧 `POWER_CONNECTED` 广播保留做兼容备份；
  `MainActivity` 对 `from_usb` 的 `onNewIntent` 做了防重播保护（已在前台/正在播启动动画时不重播）。
  ColorOS/Android 14 实测通过。
- **长屏铺满 + 整体放大**：`DeckView.onSizeChanged` 中，竖屏 `LH = max(800, 480*vh/vw)`、横屏 `LW = max(800, 480*vw/vh)`；
  当延伸后长度 ≥ 880（约 ≥18:9）进入 `tall` 模式：铺满整屏（挖孔安全区除外）、字体/按钮/框体整体放大 1.2 倍、
  多出来的长度按 5 等份均匀分到主仪表各分区间隔、顶部贴顶/底部按钮贴底；快捷页卡片随长轴自适应放大；
  弹窗/浮层用 `ovK(w,h)=min(1.2,(LW-24)/w,(LH-24)/h)` 围绕中心缩放并居中，触摸坐标做同一逆变换；
  通知条按顶边等比放大（`notifyK`）。≤16:9 / 平板等仍走原 480×800 / 800×480 等比缩放居中（`tall=false` 与旧版逐像素一致）。
- **相机兼容**：`CaptureProvider.openFile` 与官方 FileProvider 模式对齐（`r/w/wt/wa/rw/rwt`，`rw` 不清空——ColorOS 相机追加
  OPPO 私有元数据 trailer 时曾导致 JPEG 被清空只剩 190 字节）；`query()` 文件未创建时也返回名称/大小；
  `MainActivity` 用 `BitmapFactory` 只读解析宽高校验图片有效性，最多轮询约 1 秒等相机写完，仍无效才用回传缩略图兜底，
  否则提示「拍照失败：相机未写入照片」并删除坏文件；`captureSeq` 防止旧轮询覆盖新拍照。
- **崩溃兜底**：`DeckApp` 捕获未处理异常把堆栈/机型/系统版本写到 `/sdcard/Android/data/com.terminaldeck/files/crash_*.txt`（保留最近 5 个）；
  电脑端 `pc\collect_logs.ps1` 一键打包反馈信息（机型、版本、logcat、崩溃文件、daemon 日志）。

## adb 环境说明

本机 adb daemon 启动时会在 `%TEMP%\adb.log` 写日志失败（Permission denied），需要把 TEMP/TMP
指到可写目录，并建议用独立 server 端口：

```powershell
$env:TEMP=(Join-Path $PWD '.tmp'); $env:TMP=$env:TEMP; $env:ANDROID_ADB_SERVER_PORT='5038'
$adb='..\tools\platform-tools\adb.exe'
& $adb devices
& $adb install -r .\build\terminal-deck.apk
& $adb reverse tcp:8765 tcp:8765
& $adb shell am start -n com.terminaldeck/.MainActivity
# 截图必须走 cmd 重定向（PowerShell 的 > 会破坏 PNG 二进制）
cmd /c "$adb exec-out screencap -p > test\shots\x.png"
```
首次用相机：`adb shell pm grant com.terminaldeck android.permission.CAMERA`（App 内也会弹权限申请）。

## 自测（不接正式 daemon）

```powershell
# 1) 启动 mock（默认 18765；mode.txt 可切换 dash / notify / steam / call / qqcall / empty）
$env:MOCK_PORT='18765'; python test\mock_server.py
# 2) 把手机侧 8765 反向隧道指到 mock
adb reverse tcp:8765 tcp:18765
# 3) 恢复正式 daemon：adb reverse tcp:8765 tcp:8765
```

## 与电脑端协议对接（CONTRACT.md）

- `GET /state` 每 1 秒轮询；`apps_rev` 变化（或首次）时 `GET /apps`。
- `POST /cmd`：`media_prev/media_toggle/media_next/media_like`、`msg_read_all`、`msg_click{id}`、
  `popup_click{id}`、`call_click/call_answer/call_hangup{id}`、`set_volume{value}`、
  `set_brightness{value}`、`mute_toggle`、`lock`、`screen_off`、`restart`、`shutdown`、`launch_app{page,slot}`
  —— App 内已实现的按钮见各页面，`launch_app` 在点快捷格时由 DeckView 发送（点图标即触发）。
- `POST /upload`：raw `image/jpeg`，带 `X-Filename`，body 为原图文件（不二次压缩）。

## 行为要点

- **USB 插拔**：Manifest 注册 `android.intent.action.ACTION_POWER_CONNECTED`（注意官方字面量带
  `ACTION_` 前缀）。本机插电脑时 `BatteryManager` 报 AC 而非 USB，故 `isUsbPlugged` 依次判断：
  ① sticky `android.hardware.usb.action.USB_STATE` 的 `configured=true`（被主机枚举）
  ② `EXTRA_PLUGGED & BATTERY_PLUGGED_USB` ③ 兜底探测 `127.0.0.1:8765`（adb reverse 隧道可达）。
  插电广播在后台线程轮询最多 6 秒等 USB 枚举完成后拉起 `MainActivity`（带 from_usb，播启动动画）。
  运行中收到 `ACTION_POWER_DISCONNECTED` 且本次会话由 USB 拉起 → `finish()` 回桌面。
  不替换默认桌面。
- **方向**：不锁方向，`configChanges` 自处理；按 `min(w/480, h/800)`（横屏 `w/800,h/480`）等比缩放居中。
- **全屏/常亮**：immersive sticky + `FLAG_KEEP_SCREEN_ON`；不修改系统亮度（亮度滑块控制的是电脑端）。
- **相机**：`ACTION_IMAGE_CAPTURE` + `EXTRA_OUTPUT` 指向 CaptureProvider（`content://com.terminaldeck.files/capture/snap_*.jpg`），
  启动前确保 CAMERA 权限；返回后显示确认浮层（缩略图 + 原图尺寸/KB + 上传/取消），上传成功删临时文件回仪表。
  物理相机键 `KEYCODE_CAMERA(27)` / `KEYCODE_FOCUS(80)` 在 Activity 内拦截触发拍照。
- **重启/关机**：长按 5 秒，进度条画在调节弹窗标题下方分隔线处（琥珀色），提前松手/滑出按钮取消；
  走满才 POST restart/shutdown。
- **20 秒通知**：进入时按 `expires_ms - created_ms`（兜底 20s）在本机倒计时，右上显示剩余秒数、底部进度条递减；
  点卡片 POST popup_click 并立即本地关闭；到 0 本地消失（不崩，等电脑端把 popup 置 null）。
- **通话弹窗**：`call` 非 null 即显示（模态），卡片点击 call_click，接听/挂断 call_answer/call_hangup；`call` 变 null 即消失。
- **消息浮层**：按 `ts` 倒序；未读实心绿点/亮色、已读空心暗色；可上下拖动滚动（竖屏 5 行/横屏 4 行）；
  点条目 msg_click；`一键已读` msg_read_all；点遮罩或 X 关闭。
- **快捷应用页**：竖屏 2×4、横屏 4×2，8 槽/页，图标为 /apps 返回 PNG 解码（无名称，保留 01~08 编号），
  空槽显示 `+`；多页时右上圆点，页内左右滑动翻页（带拖动位移与翻页），进入快捷页回到第 1 页。
  主页面之间只能通过右下角「信息 | 快捷」切换，无滑动。未返回图标但给了 name 时画终端风格占位矢量图标。
- **离线/服务未起**：所有字段缺失/为 null 都走占位（`--`、`暂无播放`、`暂无消息`、空槽 `+`），
  右上角 `USB ○ OFFLINE`，不崩溃；服务恢复后自动重新拉取。

## 已知限制 / 与契约的差异

- 本机 adb shell 无法伪造受保护的 `ACTION_POWER_CONNECTED/DISCONNECTED` 广播，**真机 USB 插拔未能
  自动化实测**（逻辑已按标准广播 action 修正；建议用户插拔一次确认拉起/退出）。
- 拍照测试时若手机处于锁屏，原厂相机界面会被锁屏盖住（这是系统 keyguard 行为）；解锁状态下正常，
  截图 `43_camera_app.png`/`46_after_shutter.png`/`47_photo_confirm.png`/`48_after_upload.png` 已验证完整流程。
- 快捷页 8 个槽位点击发送 `{"type":"launch_app","page":x,"slot":y}`（slot 0..7，按竖屏从左到右从上到下）。
- 图标为 Canvas 自绘，无高斯模糊发光层（用配色/扫描线近似 mockup 的 CRT 质感）。
- 长屏（≥18:9）铺满并放大排版；16:9 及更方（16:10/4:3 平板）仍等比缩放居中，会出现黑边（黑底不突兀）。
- 挖孔/刘海安全区：窗口自动避开挖孔区域，该区域为黑色（未做 cutout 延伸）。
- 锁定方式：设置 PIN/密码/图案的锁屏无法自动解锁；滑动锁可通过 `wm dismiss-keyguard` 自动划掉。
- 自带相机 App 各品牌实现不同（私有的 EXTRA_OUTPUT 处理方式）；已做校验/等待/缩略图兜底，遇到新厂商差异需按反馈再修。
- Android 14 首次启动会弹一次系统「此应用专为旧版 Android 打造」提示（targetSdk 25 位于提示区间），点确定即可。
