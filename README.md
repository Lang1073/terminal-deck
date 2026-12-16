# 终端面板 · Terminal Panel

> 手机插上 USB 线 = 电脑的信息仪表盘 + 外置摄像头；拔线 = 普通手机。
> 不需要 root、不刷机、不改系统分区。标题 `终端面板` / `T E R M I N A L   P A N E L`。

电脑端后台服务（Python + PowerShell + Node）通过 `adb reverse` 把状态提供给手机端自绘 App（Android 5.0+），
在手机上显示时间/天气、CPU/GPU/内存/网速/FPS、正在播放的音乐（封面/歌词/频谱），并支持音量亮度控制、
闹钟/倒计时、通知与通话提醒、快捷启动电脑应用、手机拍照/截屏进入电脑端工作流等功能。

## 介绍图（9 张）

| 封面 | 主界面 | 二级详情页 |
|---|---|---|
| ![封面](docs/cards/01.png) | ![主界面](docs/cards/02.png) | ![二级详情页](docs/cards/03.png) |

| 应用快捷打开 | 快捷页编辑软件 | 电脑控制 |
|---|---|---|
| ![应用快捷打开](docs/cards/04.png) | ![快捷页编辑软件](docs/cards/05.png) | ![电脑控制](docs/cards/06.png) |

| 通知与通话 | 拍照 · 截屏 · DSH | 怎么拿到 |
|---|---|---|
| ![通知与通话](docs/cards/07.png) | ![拍照截屏](docs/cards/08.png) | ![怎么拿到](docs/cards/09.png) |

## 功能一览

- **信息仪表**：时间/日期/天气、SYSTEM（CPU、GPU、内存、网速）、FPS（当前前台窗口帧率、1% LOW、AVG）、NOW PLAYING。
- **应用快捷打开**：手机快捷页 4×2 图标网格，点一下启动或激活电脑程序；配套 WinForms 配置软件 `终端面板分配界面.exe`（已随包附带），可搜索/拖入 exe 或快捷方式、自动生成绿色单色图标、多页管理。
- **二级详情页**（v1.8）：
  - 时间·天气：大时钟、湿度/风速/体感、逐小时、未来 3 天；闹钟（最多 3 个，单次/每天）与倒计时（电脑端计时响铃，手机任意页面弹窗）；城市搜索切换位置/自动定位。
  - 系统 / FPS：大数值 + 最近 60 秒历史折线。
  - 音乐：封面（绿调处理）、5 行滚动歌词（含翻译）、16 段真实频谱（电脑端 WASAPI 回环采集）、磁带双盘动画、上一首/播放/下一首/收藏、全宽只读进度条。
- **电脑控制**：音量、静音、屏幕亮度、锁屏/息屏、重启/关机（手机长按 5 秒确认）。
- **通知/通话**：Steam 弹窗、微信/QQ 语音视频通话提醒（窗口识别 + OCR/UIA），可在手机上接听/挂断/点击激活窗口。
- **拍照上传**：使用手机原厂相机拍照，确认后上传到电脑指定 inbox 目录。
- **手机截屏同步**（可选）：手机用系统截屏后自动拉到电脑 inbox。
- **DSH 插件**（可选）：DeepSeek Harness 会话等待/完成通知转发、照片作为草稿附件进入当前会话输入框（不自动发送）。
- **多分辨率**：横屏 800×480 及任意宽参数化两栏、竖屏 480×800 紧凑布局、长屏（≥18:9，如 20:9）等比铺满；实测 T58_VE（Android 7.1.1 480×800）与 OPPO K10（Android 14 1080×2412）。

## 下载与安装

请到 [Releases](https://github.com/Lang1073/terminal-deck/releases) 下载 `terminal-deck-v1.8.0.zip`（包含电脑端便携包 + 手机 APK + 嵌入式 Python/Node/adb 等运行依赖），解压后按包内 `使用说明.md` 操作：

1. 手机开启开发者选项 → USB 调试，用数据线连接电脑。
2. 管理员 PowerShell 运行 `install.ps1`：注册开机自启任务 `TerminalDeckDaemon` / `TerminalDeckFpsHelper`、启动电脑端服务、给已连接手机安装 `terminal-deck.apk`。
3. 手机自动拉起面板（首次可能需要在手机上允许 USB 调试授权/相机权限）。

> 环境要求：电脑 Windows 10 / 11 64 位；手机 Android 5.0+。下载后无需安装 Python / Node / adb，包内已自带。

配套音乐播放器 [终端电台](https://github.com/Lang1073/terminal-radio) 为独立项目；终端面板不包含它，但会自动把它作为播放源（没有也能用系统媒体信息）。

## 常见问题

- **手机插上没反应**：确认手机已允许 USB 调试；个别品牌（小米 / vivo / 华为等）需要额外打开「USB 调试（安全设置）」或「仅充电模式下允许 ADB 调试」。
- **面板能显示但打不开/锁屏**：锁屏若是 PIN / 密码 / 图案，需要先手动解锁一次；普通滑动锁可被自动划掉。
- **通知/通话识别不到**：识别规则与 Steam / 微信 / QQ 的窗口界面版本相关，软件大改版后可能需要适配。
- **想反馈问题**：运行 `pc\collect_logs.ps1`，会在桌面生成反馈包（包含机型、系统版本、日志；不包含照片、密钥、cookie、个人配置）。

更多使用说明（含快捷页配置、可选插件、和风天气、网易云登录、卸载等）见包内 `使用说明.md`，或源码中的 [`README_终端面板.md`](packaging/assets/README_终端面板.md)。

## 仓库结构

```
terminal-deck/
  android/       Android App（纯 Java 自绘 Canvas，无 AndroidX/Gradle；aapt2+javac+d8+apksigner 构建）
  pc/            电脑端 daemon（Python 3 标准库）+ 天气/媒体/通知/动作/截屏同步等模块
  configapp/     快捷页配置软件（C# WinForms，csc 编译）
  dsh-plugin/    可选 DSH 插件（Host + Client 两半）
  packaging/     便携包构建脚本与安装/说明模板
  docs/          界面截图与 9 张介绍图（docs/cards/）
  CONTRACT.md    HTTP 接口与字段契约
```

## 从源码构建

### 1. 电脑端源码直接运行

Python 3.12（建议带 Pillow、numpy），按需准备 `tools\` 下的 `node.exe`、`ncm.js`、`platform-tools\adb.exe`、
`pc\bin\PresentMon.exe`、`node_modules\NeteaseCloudMusicApi`。详见 [`pc/README.md`](pc/README.md)。

### 2. Android APK

需要 JDK 17、Android build-tools（android-14）与 platform-25 `android.jar`，默认放在仓库上一级的 `tools\android\`。
签名信息通过参数/环境变量或本机 `android\signing.local.json` 提供（不入库）。详见 [`android/README.md`](android/README.md)。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\android\build.ps1
```

### 3. 便携发布包

`packaging\build_portable.ps1` 把 `pc/`、嵌入式 Python、adb/Node/node_modules、APK、配置软件、DSH 插件、说明模板
组装成便携目录并生成 zip（自动排除个人配置/凭据/日志/inbox 等）。本机路径可通过参数或未入库的
`packaging\build.local.json` 指定（字段：`OutDir`、`ZipPath`、`NodeSrc`、`NcmSrc`、`NodeModulesSrc`、
`PlatformToolsSrc`、`PythonForZip`）。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\packaging\build_portable.ps1 `
  -OutDir .\dist\终端面板 -ZipPath .\dist\terminal-deck.zip `
  -NodeSrc <node.exe> -NcmSrc <ncm.js> -NodeModulesSrc <node_modules> `
  -PlatformToolsSrc <platform-tools> -PythonForZip <python.exe>
```

## 配置

- `pc\settings.json`（可选，勿提交/分发）：`inbox_dir`、`weather_location`、`qweather_host/iss/sub/kid`、`qweather_key`、
  `netease_uid`、`radio_url`、`adb_open_on_connect` 等。模板见 `packaging/assets/README_终端面板.md` 与包内 `pc\settings.example.json`。
- 和风天气（可选）：申请自己的项目/凭据，私钥放 `qweather_keys\ed25519-private.pem`；不配置时自动回退免费 Open-Meteo。
- 网易云登录：运行 `tools\login_netease.ps1` 扫码，凭据保存为 `.cookie`（**绝不要提交或分发**）。
- 快捷页：运行配置软件编辑 `pc\config.json` 与 `pc\icons\`。

## 隐私与安全

- 本程序不收集、不上传任何个人数据；状态/照片/密钥都只在本机。
- 仓库和发布包 **不包含** 任何 `.cookie`、和风私钥、个人 `config.json`/`settings.json`/图标、inbox 照片或签名密钥。
- 联网只用于：天气（和风天气或 Open-Meteo / ip-api）、网易云接口（登录后使用）。
- 只通过 adb 普通调试方式驱动手机；不 root、不刷机、不改系统分区。

## 第三方组件与致谢

- [终端电台](https://github.com/Lang1073/terminal-radio)（配套播放器）
- [PresentMon](https://github.com/GameTechDev/PresentMon)（帧率采集，MIT）
- RapidOCR / onnxruntime / OpenCV / numpy / Pillow（本地文字识别）
- Node.js（MIT）、NeteaseCloudMusicApi、Android SDK Platform-Tools（adb）
- 天气数据：Open-Meteo（CC-BY 4.0）与和风天气；IP 定位：ip-api.com

## 许可证

[MIT](LICENSE)
