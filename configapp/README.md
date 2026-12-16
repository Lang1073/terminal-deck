# 终端面板 · 快捷页配置软件（TerminalDeckConfig）

电脑端 WinForms 配置工具：编辑「终端面板」手机 App 快捷应用页（4×2、每页 8 槽）的 `pc\config.json`。
界面按 `mockups\ui_config.png` 的终端风（黑底磷光绿、数字/中文混排、无边框自绘窗口），编辑界面即预览。

## 运行

```
终端面板分配界面.exe
```

- 默认读写 `..\pc\config.json`（即安装目录同级的 `pc\config.json`），图标写到 `..\pc\icons\`。
- 不需要手机在线；不改开始菜单/注册表（只读扫描）。
- 可选参数：
  - `--config <某个 config.json 路径>`：指定配置（图标目录为同目录下的 `icons\`）
  - `--selftest [--log <path>]`：离线自测（默认写 exe 同目录 `selftest.log`，退出码 0 = 全部通过）
  - `--help`
- 窗口无系统标题栏：拖动顶部标题/空白区域可移动窗口；右上 `X` 或 Alt+F4 关闭。

## 编译

需要 .NET Framework 4.x（Windows 自带 `C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe`）。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1        # 编译出 TerminalDeckConfig.exe
powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1 -Test  # 编译 + 跑离线自测
```

> `build.ps1` 需保存为 UTF-8 with BOM（否则 Windows PowerShell 5.1 会把中文当 GBK 解析报错）；仓库内文件已是 BOM。

## 操作

| 操作 | 说明 |
|---|---|
| 顶部页签 `1 2 3…` | 切换页面；超过 5 页时页签区出现 ‹ › 翻动窗口（保留 4 个可见页签） |
| `+ 加页` | 追加一个空页并切到新页（立即保存） |
| `删除页面` | 当前页有应用 → 弹终端风确认框「删除页面 / 当前页面还有应用 / 是否删除页面？」（`取消` / 琥珀色 `删除`）；空页直接删；至少保留 1 页，仅 1 页时按钮置灰并在底部提示「至少保留一页」 |
| 搜索框 | 输入过滤右侧候选（不区分大小写，匹配名称或路径）；Esc 清空搜索 |
| 候选列表 | 显示终端绿小图标 + 名称，最多 6 行；滚轮/`▼ 更多`/`▲ 顶部` 翻动；从列表**拖到格子**放置；**双击**放到当前选中空格（否则本页第一个空格，本页满则自动加页放第 1 格） |
| `+ 添加 .exe` | 手动选 `.exe/.com/.bat/.cmd/.lnk` 加入快捷页 |
| 外部拖入 | 从资源管理器/桌面把 `.lnk` / `.exe`（也支持 `.com/.bat/.cmd`）拖到某个格子（OLE FileDrop）；`.lnk` 自动解析目标 |
| 拖到已有应用的格子 | 替换（旧图标若不再被引用会被清理）；拖到空格正常放置；**不自动补位/不自动排序** |
| 拖动格子里的应用 | 拖到空格 = 移动；拖到已有应用的格子 = 两格交换位置 |
| 清除 | 点击选中格子后按 `Delete`/`Backspace`；或右键格子 → `清除此格`；右键还有 `打开所在位置` |
| 关闭 | 右上 `X`（所有改动已在每次操作时立即保存） |

- 每次改动（放/换/移动/清除/加页/删页）都会立即写 `config.json`，`rev` 自增 1。
- 图标：从 exe/lnk 用 Shell 大图标（256px，失败回退 48px/32px）提取，裁剪到内容包围盒后转成**透明底、终端绿单色**（RGB 恒为 (86,255,138)，alpha = 原 alpha × 归一化亮度）的 128×128 PNG，存到 `pc\icons\<path 的 SHA1 前 16 位 hex>.png`；config 里存相对路径 `icons/xxx.png`。提取失败回退内置「终端窗口 `>_`」默认图标。不再被任何格子引用的 `icons\*.png` 在保存后自动清理。
- 候选来源（只读）：用户开始菜单、公共开始菜单、桌面、公共桌面，递归找 `.lnk`（+ 其中的 `.exe`），按目标路径去重、按中文名称排序；解析用 `WScript.Shell`（`TargetPath`），目标不存在/UWP 空目标快捷方式会跳过。手动 `.exe` 与拖入的 `.lnk` 不依赖扫描结果。

## 文件格式（与 `pc/daemon.py` / `pc/apps.py` 共享）

```json
{
  "rev": 3,
  "pages": [
    [ {"name":"Chrome","path":"C:\\...\\chrome.exe","icon":"icons/abc123.png"}, null, null, null, null, null, null, null ]
  ]
}
```

- 无 BOM UTF-8，缩进 2 空格；每页固定 8 槽（`null` = 空格），不自动补位/排序。
- 读取时容错：`pages` 为空/缺字段会补成 1 页 8 槽；槽位缺失补 `null`；`name/path/icon` 全空的格子视为 `null`；多余槽位丢弃。
- 损坏的 `config.json`：先备份为 `config.json.corrupt-yyyyMMdd-HHmmss`，再用默认配置（1 页空页，`rev=1`）重建，并在底部状态栏提示。
- 首次运行文件不存在：新建 1 页空页，`rev=1`。
- 原子写入：同目录临时文件 `config.json.tmp-<pid>-<rand>` 写满并 `Flush(true)` 后 `File.Replace` 替换（失败重试 20 次），结束时清理临时文件；写失败回滚内存 `rev` 并在底部提示。
- 与 daemon 共享：daemon 的 `apps.py` 按 mtime/size 重读、图标按相对 `pc\` 解析；配置软件是唯一写入方，daemon 只读。

## 自测（离线，不要求手机/daemon）

`TerminalDeckConfig.exe --selftest`（或 `build.ps1 -Test`）在 `configapp\tdconfig_selftest_*`（失败回退系统 TEMP）临时目录跑完即删，共 18 项断言（日志 `selftest.log`）：

- T1 文件不存在时新建默认配置（1 页空页、rev=1）
- T2 JSON 为无 BOM UTF-8 且结构正确
- T3 保存 rev 自增（1→2）与含中文/引号/反斜杠字段的往返
- T4/T4b 加页/删页逻辑、至少保留 1 页、删页 rev 递增、无残留 .tmp 文件
- T5 格子移动/交换只动目标槽，不补位不排序；从空格拖动无效
- T6 损坏 JSON 自动备份并重建
- T7 兼容已有 config（`pages:[[],[]]` 之类）补 8 槽、保留多页/rev
- T8/T8b 图标提取 notepad → 128×128 透明底终端绿 PNG（alpha≥128 的像素 RGB 精确 = 86,255,138，其余仍为绿色系）；默认 `>_` 图标可生成
- T8c 提取失败回退默认图标并落盘；T8d 无 alpha 的不透明图标按底色抠图转绿
- T9 清理未引用图标、保留在用图标
- T10 `.lnk` 目标解析 + 名称清理（` - 快捷方式`）+ 拒绝不支持扩展名
- T11 扫描开始菜单/桌面：目标均存在、无重复、只读不写系统位置（本机 156 个候选）
- T12 候选过滤不区分大小写，匹配名称或路径
- T13 图标 hash 文件名稳定、大小写不同视为同一图标

界面另做过鼠标注入实测（脚本已删除，不随包交付）：页签切换、加页、删除页面确认弹窗（有应用时弹框→删除，空页直接删）、候选拖入格子（生成图标+保存+rev 递增）、格子间移动/交换、选中后 Delete 清除、搜索过滤、关闭 X 均通过；窗口在 150% DPI（2560×1600）下为 1350×705 物理像素，布局与 mockup 对齐。

## 源码结构

| 文件 | 说明 |
|---|---|
| `Program.cs` | 入口/参数解析/DPI 感知/异常兜底 |
| `Json.cs` | 极简 JSON 解析与字符串转义（仅 mscorlib） |
| `Model.cs` | `AppCell` / `AppConfig` / `ConfigStore`（读取、校验、规范化、rev 自增、原子保存）/ `ConfigLogic`（页面与格子纯逻辑） |
| `Shortcuts.cs` | `ShortcutResolver`（WScript.Shell 只读解析 .lnk）、`CandidateScanner`（只读扫描 + 过滤） |
| `Icons.cs` | `IconExtractor`（SHGetImageList JUMBO/EXTRALARGE → ExtractAssociatedIcon，包围盒归一化）、`IconTinter`（终端绿单色转换 + 默认图标）、`IconStore`（hash 命名、加载、清理） |
| `Theme.cs` | 配色常量、`TextPainter`（中文微软雅黑 + 英文 Consolas 逐字符混排、基线对齐、省略号截断）、绘图辅助 |
| `MainForm.cs` | 无边框自绘主窗口：4×2 格子、页签、搜索、候选列表、拖拽（OLE DragDrop/FileDrop）、右键菜单、键盘、状态提示、后台扫描 |
| `ConfirmDialog.cs` | 删除页面确认弹窗（终端风，与 mockup 右侧一致） |
| `PlaceholderTextBox.cs` | 带占位符的无边框搜索框 |
| `SelfTest.cs` | 离线自测 |
| `build.ps1` | 编译脚本（`-Test` 同时跑自测） |

## 已知限制 / 待联调

- 外部拖入只处理 `DataFormats.FileDrop`，未实现 Shell `IDropTarget`/`CFSTR_SHELLIDLIST`（从任务栏拖图标一般拿不到 FileDrop，属系统限制；用搜索列表或拖 `.lnk` 即可）。
- UWP/商店快捷方式（WScript.Shell TargetPath 为空）不进入候选；`.url` 不支持。
- 图标是从原彩色图标按 alpha+亮度转绿的**单色剪影式**图标（不是手绘矢量线稿）：彩色方块类图标会得到实心绿色块，识别度依赖原始图标明暗细节；如需更"线稿风"可在 `IconTinter` 里换算法。
- 候选列表小图标首次显示时才提取（懒加载+缓存），首屏可能短暂卡顿几十~几百毫秒。
- 没有单实例锁：同时开两个窗口会各自持有内存副本、后保存的覆盖先保存的（正常使用只开一个即可）。
- 不监听外部对 `config.json` 的修改（配置软件即唯一写入方）。
- `config.json` 中 `path` 目前存解析后的目标 exe 路径（启动 exe / 激活窗口由 `pc/apps.py` 负责）；不保留 lnk 参数。
- 真实桌面/资源管理器的 OLE 拖入、Windows 原生 IME 中文搜索、与 daemon 同时运行时的 `/apps` 刷新需在实际环境中再点一遍确认（离线自测与鼠标注入已覆盖其余路径）。
