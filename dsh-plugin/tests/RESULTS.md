# 终端面板桥接插件 · 自测结果（2026-12-15，v1.1.0）

环境：DSH `0.3.0-rc.1`，Electron Node v24.22.3（`D:\111deepseek\DeepSeek Harness.exe`，`ELECTRON_RUN_AS_NODE=1`）。
复跑：`powershell -NoProfile -ExecutionPolicy Bypass -File .\tests\run-tests.ps1`
原始日志：`tests/results/*.log`。

## 1. host.test.mjs — PASS（exit 0）

用 mock DSH Host ctx + 真实回环 HTTP 的模拟 daemon，覆盖：

- `approval/request` / `user-questions/request` 透传 `next()` 结果，并发出
  `{"type":"dsh","event":"waiting","sessionId":…,"sessionTitle":…,"text":"DSH 正在等待你的回应/确认"}`
  （字段集合精确匹配 CONTRACT；标题取 `sessionTitle`，缺失时回落 cwd 目录名）。
- 同一会话并发等待只通知一次，等待全部 settle 后再次等待可重新通知；子代理会话不通知。
- `session/event` 的 `turn/end` + `reason.kind==="completed"` 发出
  `{"type":"dsh","event":"completed",…,"text":"对话请求已完成 · 点击查看"}`；同 turn 去重；
  `origin: "subagent"`、`aborted` 不通知。
- `/selection`：会话变化 → 向 daemon 发 `dsh_resolve`；重复 heartbeat 不重复发；
  处于前台且可见的当前会话不发送 completed/waiting；失焦后完成会通知；重新聚焦或切换会话再次发 `dsh_resolve`。
- `/open` 队列：缺 `sessionId`/空串 → 400；合法请求返回 `{ok:true,id,sessionId}`；
  `GET /pending-open` 重复读取返回同一请求（不消费）；`/status.pendingOpen` 同步显示；
  `POST /open-ack` 只对匹配 id 生效且单次确认；新 `/open` 覆盖未确认的旧请求；确认后 `open:null`。
- `/photo`（v1.1.0 队列语义）：不再调用 `sessionController.prompt`（测试 spy 断言调用次数为 0）；
  返回 `{ok:true,queued:true,id,sessionId,mediaType,bytes}`；`text`/`mode` 字段被忽略；
  同一路径重复 `/photo` 返回 `already:true`；不同路径但相同字节（sha256）返回 `already:true`，队列仍只有 1 张。
- 目标会话：照片默认定格到到达时的当前选中会话（s2）；`GET /pending-photo?sessionId=s2` 可见、`s1` 不可见、无 sessionId 返回空；
  显式 `sessionId:'s1'` 的照片在当前会话 s2 下不可见，等待 s1；
  到达时无选中会话（null 目标）的照片由第一个带 sessionId 轮询的 Client 认领绑定，之后仅该会话可见。
- `/photo-file?id=` 返回与源文件完全一致的字节和 `content-type: image/jpeg`；ack 后 404。
- `/photo-ack`：错误 id → `acknowledged:false`；正确 id → `true`、队列移除、向 daemon 发 `dsh_photo` 回执；重复 ack → `false`。
  边界：目录外 → 403；不存在 → 404；非图片 → 415；`force:true` 投递后重新排队并生成新 id。
- `watchInbox:true`：启动时已存在的旧 `snap_*` 不入队；新 `snap_new.png` 在大小稳定两轮后入队（png/mediaType/bytes 正确）；
  非图片 `.txt` 忽略；daemon `/photo` 与 watcher 竞态同一新文件时只排 1 张，ack 后 watcher 不重复排队；全程 prompt spy 为 0。
- daemon 不可达：等待/完成通知静默失败、无 console.warn 刷屏、无 unhandledRejection；`/status` 的 `lastDaemon.ok === false`。
- 包结构检查：`package.json` 名称/exports/bundle patch/client platform、`locale/zh.json`、`locale/en.json` 可解析。

## 2. client.test.mjs — PASS（exit 0）

用 mock 浏览器全局（`window.__ModuleLoader__`/`document`/`window` 事件）加载真实 `client.js`，并与真实 Host 半（本地桥）联动：

- 注册模块 id `@local/dsh-terminal-deck-bridge`，`inject: ['sessions','uiSession','uiWorkspace','conversation']`；不 require 任何共享模块。
- 初次报告当前主视图会话：`{sessionId:"s1", title:"主会话", focused:true, visible:true}`；Host 向 daemon 发 `dsh_resolve` s1。
- 切换会话 → 上报 s2 → Host 发 `dsh_resolve` s2；同样状态不重复 POST；`blur`/`focus`/`visibilitychange`/`pagehide` 全路径；
  `adapter.current` 无绑定时回退扫描 `sessions.retainInfo(id).retainedBy.mainView`；卸载 disposer 后取消订阅/事件监听并停止上报。
- `/open`：daemon 侧 `POST /open {"sessionId":"s2"}` → Client 轮询 `/pending-open` 后调用 `ctx.uiWorkspace.openSession('s2')`（mock 同步切换当前主视图）→ 选中上报 → Host 向 daemon 发 `dsh_resolve` s2；`/open-ack` 清空 pending；同一请求只处理一次；卸载后不再轮询。
- `/photo` 草稿链路（真实 Host 队列 + mock DSH conversation/input API，`File` 为 Node 真实 File）：
  - 基本：Host `/photo` 队列 → Client 轮询 `/pending-photo?sessionId=s2` → 取 `/photo-file` 字节 → `new File(name='snap_client_a.jpg', type='image/jpeg', size=正确)` →
    `conversation.createDrafts('s2', [file], uploadImages=true)` → `SessionInput.addAttachments([draftId])` → `/photo-ack` 清空队列 → daemon 收到 `dsh_photo` 回执；草稿 `draftIds.s2` 保留该附件；mock 的 `submit()` 调用次数为 0（**不自动发送**）。
  - 顺序/去重：连续入队 b、c 两张（b 重复通知一次）→ Client 依次创建并追加 b、c 到 s2 草稿，附件顺序一致，重复照片不会追加第二次；草稿共 3 张（a、b、c）。
  - 输入框忙碌：`composerPhase.s2='sending'` 时入队 d → 1.5s 内不创建草稿、照片留在 Host 队列；恢复 `plain` 后自动追加 d 并 ack；全程不提交。
  - 目标会话等待：当前 s2 时入队目标为 s1 的照片 e → s2 草稿不增加；随后 `/open s1` 切到 s1 → e 被追加到 s1 草稿（`createDrafts('s1',…)` + s1 的 addAttachments），s2 草稿保持 4 张、s1 草稿只有 e；不自动发送。
- 卸载 disposer 后：取消订阅、移除事件监听、无后续上报；并停止 `/open` 与 `/pending-photo` 轮询。

## 3. isolated-smoke.mjs — PASS（exit 0）

**真实 DSH**、隔离 `DSH_HOME`（系统临时目录）、临时 `web` profile、随机端口，未触碰 desktop profile 与运行中的主 DSH 进程；为兼容已安装并占用 8766 的旧版 desktop 桥，冒烟测试使用 `--patch` 覆盖该行 config 为**私有随机 bridgePort、临时空 inbox、watchInbox:false、不可达 daemonUrl、关闭通知**：

- 初始化临时 `web` profile（`--dump-config`），把本 bundle 复制进临时 profile 的 `node_modules` 并加入 `dsh.profile.bundles`；
- 启动临时 `dsh --profile web --patch <isolated.patch.yml> --port <随机> --no-open` 独立进程；
- 结果：`GET http://127.0.0.1:<私有端口>/status` → `{"ok":true,"version":"1.1.0","daemonUrl":"http://127.0.0.1:1/event","bridgePort":<私有>,"inboxDir":"<临时>","watchInbox":false,"currentSessionId":null,"pendingOpen":null,"pendingPhotos":[],...}`，`lastError:null`；
- `POST /open {"sessionId":"smoke-open-session"}` → 200；`GET /pending-open` 返回同一 id/sessionId；`POST /open-ack` → `acknowledged:true`；再次 `GET /pending-open` → `open:null`；`GET /pending-photo?sessionId=…` → `photos:[]`（`openQueueCheck` 全 true）；
- 用 DSH 打印的 tokenized URL 登录后，首页 HTTP 200，`window.__DSH_BOOT__` 含 `@local/dsh-terminal-deck-bridge/client.js`，组合 bundle URL `plugins/??@local/dsh-terminal-deck-bridge/client.js&rev=…` 取回 HTTP 200 且含模块注册代码；
- 测试结束按精确 PID 终止该测试子进程并删除临时目录；不影响 8766 上正在运行的 desktop 桥。

## 未验证 / 依赖真机的部分

- **未安装/升级 desktop profile**、未刷新/重启当前承载主会话的 DSH 桌面进程（按指令留给主线程/用户确认后执行）。打包时 desktop 桥仍为旧版 v1.0.1（未改为草稿附件前会自动发送）；升级步骤见 `INSTALL.md` 的「从旧版 v1.0.1 升级 / 热替换」。
- Client 半只在 mock 浏览器环境中运行过（mock 的 conversation/input 接口按真实源码签名实现）；真实 DSH Web 页面里的草稿附件展示（缩略图/上传进度/删除/发送）与 `/open` 切会话需安装刷新后实测。验收点：上传照片后输入框出现附件缩略图且未发送；`/status.pendingPhotos` 清空；daemon 收到 `dsh_photo`；按发送后会话才出现图片消息。
- 真实 agent 回合触发 `approval/request`/`user-questions/request`/`turn/end` 后的 daemon 端到端通知未在真实会话里跑过；事件契约来自 `cordis_inspect` 的实时 Host Event 目录且单元测试使用相同载荷形状。
