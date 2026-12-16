# 终端面板桥接 DSH 插件 · 安装与对接说明（v1.1.0）

包名：`@local/dsh-terminal-deck-bridge`　Loader 行 id：`terminal-deck-bridge`
宿主：DSH `0.3.0-rc.1`，desktop profile（`%USERPROFILE%\.dsh\profiles\desktop`）。
产物目录：`terminal_deck\dsh-plugin\`（本目录即 bundle 包根目录）。

> ⚠ 安装/升级会修改 desktop profile（由 DSH `plugin_manager` 工具完成）。**不要在未确认时安装；不要 kill/重启正在承载主会话的 DSH 进程。** 本包没有自行安装或重启 DSH；升级操作由主线程在用户确认后执行。截至 v1.1.0 打包时 desktop profile 上运行的是旧版 v1.0.1（仍会自动发送照片），需按下面「升级/热替换」加载 v1.1.0 后才会改为草稿附件行为。

## 一、目录内容

| 文件 | 说明 |
|---|---|
| `index.js` | Host 半：DSH 事件监听（等待回应/确认、turn 完成、选中解析）、`/open` 会话切换队列、照片排队（不再自动发送）、inbox 监听、本地回环 HTTP 桥 `127.0.0.1:8766` |
| `client.js` | Client 半（Web 页面）：上报主视图选中会话与窗口焦点/可见性；轮询 `/pending-open` 调用 `uiWorkspace.openSession` 切会话；轮询 `/pending-photo` 取图并在当前会话 composer 里通过 `conversation.createDrafts` + `SessionInput.addAttachments` 追加为**草稿附件**（绝不自动提交） |
| `cordis.patch.yml` | bundle 补丁：插入 `terminal-deck-bridge` 行与默认 config |
| `package.json` | `dsh.bundle.patch` + `dsh.client` 声明，导出 `.`、`./client`、locale、icon |
| `locale/zh.json`、`locale/en.json` | 插件管理器里显示的标题/描述 |
| `docs/DETAIL.md` | 插件详情页（功能、配置、接口、限制） |
| `icon.svg` | 插件图标 |
| `dist/dsh-terminal-deck-bridge-1.1.0.tgz` | 打包好的 bundle 文件（离线分发用；内容同 `package.json#files`） |
| `tests/` | 自测脚本与结果日志（`host.test.mjs`、`client.test.mjs`、`isolated-smoke.mjs`、`results/`、`RESULTS.md`） |
| `tools/` | 读 ASAR 用的小工具（`.cjs`，仅调研用，不随插件加载） |
| `install.ps1` | 安装前只读预检 + 打印安装步骤（**不会**自动改 profile） |

## 二、安装 / 升级到 desktop profile（需用户确认后由主线程执行）

### 首次安装

- 方式 A（推荐）：主线程调用 `plugin_manager action=install_bundle target=<你的路径>\terminal_deck\dsh-plugin`
  （离线分发也可把 `dist\dsh-terminal-deck-bridge-1.1.0.tgz` 作为安装 spec）。
- 方式 B：DSH 侧边栏 **Plugins** → **Add plugin** → 选择本目录 `terminal_deck\dsh-plugin` → 确认插件列表出现「终端面板桥接」（英文 *Terminal panel bridge*）且行 `terminal-deck-bridge` 已启用。

### 从旧版 v1.0.1 升级 / 热替换（不要重启主 DSH 进程）

- 若 profile 里安装的是**本地目录链接**（`link:<路径>/terminal_deck/dsh-plugin`）或直接指向本目录：文件已就地更新。调用
  `plugin_manager action=set_plugin target=terminal-deck-bridge enabled=true`（对已启用的行再次置 true 会触发 profile 重组合），Host 半即热加载新代码；Client 半刷新当前 Web 页面一次（F5 / Ctrl+R）加载新 `client.js`（若 `pnpm run dev:web` 正在跑，也可能经 Client HMR 自动更新）。`/status.version` 变成 `1.1.0` 即 Host 已是新版。
- 若 profile 安装的是自旧 tgz/拷贝出来的独立副本：用 `plugin_manager action=install_bundle` 指向新的 `dist\dsh-terminal-deck-bridge-1.1.0.tgz`（或按 manager 返回的 Remove/Install 指引操作），再刷新页面。
- 返回 `applied`：Host 已生效；**刷新页面**让 Client 生效。返回 `restart-required` 或刷新后 `/status.version` 仍是 `1.0.1`：不要 kill 进程，等用户同意后在合适时机手动退出并重新打开 DSH 桌面应用。
- 升级前请注意：旧版 Host（v1.0.1）监听 8766 且 `watchInbox=true`，看到 `inbox` 新图会直接 `sessionController.prompt` 自动发送；升级并重载 Host 后才会改为「排队 → Client 加草稿」。重启前/升级窗口内尽量不要上传照片。
- 安装/启用前可先跑 `powershell -ExecutionPolicy Bypass -File install.ps1` 只做只读预检（不写 profile、不重启进程）。
- 不要直接手工改 `%USERPROFILE%\.dsh\profiles\desktop` 的 `package.json`/`cordis.patch.yml`。

### 验证

1. 访问 `http://127.0.0.1:8766/status` 应包含 `"ok":true,"version":"1.1.0"`、`pendingPhotos:[]`。
2. DSH 页面刷新后切换/打开会话：`/status.currentSessionId` 变为该会话 id，`viewing` 视窗口焦点为 `true`；daemon 收到 `{"type":"dsh_resolve","sessionId":"…"}`。
3. agent 发起需确认的工具调用或 `ask_user_question` → daemon 收到 `waiting`；对话正常完成（`turn/end` completed）且用户不在看该会话 → daemon 收到 `completed`。
4. `POST http://127.0.0.1:8766/open {"sessionId":"<id>"}` → DSH 页面约 1 秒内切到该会话并回到 Conversation，`/status.pendingOpen` 清空。
5. 照片：用 daemon 的 `/upload` 上传一张测试照片（或调用 `/photo`）→ 图片应**只出现在当前会话聊天输入框的附件栏（草稿）**，输入框文字/草稿不被发送、会话没有新消息、daemon 不产生新的 AI 回合；用户自己按发送后才会成为消息。`/status.pendingPhotos` 在 Client 接收后变空。

### 卸载

`plugin_manager action=remove_bundle target=@local/dsh-terminal-deck-bridge`（或 Plugins 页面 Remove），并刷新/按提示重启页面。

## 三、配置

`cordis.patch.yml` 里已带默认 config；如需修改，用 `plugin_manager` 编辑 `terminal-deck-bridge` 行的 config（或 profile 的 cordis.patch.yml 覆盖，`--patch` 覆盖也可用于临时测试）：

| 字段 | 默认 | 说明 |
|---|---|---|
| `daemonUrl` | `http://127.0.0.1:8765/event` | daemon 事件入口（端口 8765） |
| `bridgeHost` / `bridgePort` | `127.0.0.1` / `8766` | Host 本地桥（仅回环）。**改端口需同时改 Client 端**（目前 Client 默认 8766，可用 `window.__TERMINAL_DECK_BRIDGE_PORT__` 覆盖，供测试/特殊部署） |
| `inboxDir` | `D:\终端面板\inbox`（打包时按实际安装位置写入） | 照片目录；`/photo` 只接受该目录内文件；inbox watcher 只看该目录的 `snap_*` |
| `watchInbox` | `true` | 轮询 `inboxDir` 新增 `snap_*.jpg/jpeg/png/webp/gif` 并排入照片队列（交给 Client 加草稿附件；**不会自动发送**） |
| `notifyWaiting` / `notifyCompleted` | `true` | 开关两类通知 |
| `pollMs` | `1500` | inbox 轮询间隔 |

## 四、daemon 对接（主线程）

### 1. 插件 → daemon（`POST /event`，见 CONTRACT）

```json
{"type":"dsh","event":"waiting","sessionId":"…","sessionTitle":"…","text":"DSH 正在等待你的回应/确认"}
{"type":"dsh","event":"completed","sessionId":"…","sessionTitle":"…","text":"对话请求已完成 · 点击查看"}
{"type":"dsh_resolve","sessionId":"…"}
{"type":"dsh_photo","path":"D:\\终端面板\\inbox\\snap_….jpg"}
```

- `waiting` 在 `approval/request`（工具授权确认）或 `user-questions/request`（提问/计划确认）出现时发送；同一会话有并发等待时只发一次，全部结束后再出现会重新通知。
- `completed` 在会话 `turn/end` 且 `reason.kind === "completed"` 时发送；同一轮只发一次。
- 子代理会话（`header.origin === "subagent"` 或 `delegationDepth > 0`）不通知。
- **正在查看的会话**（Client 上报 `focused && visible`）不发送 `waiting`/`completed`；用户切到/打开该会话（选中变化）或窗口重新聚焦时发送 `dsh_resolve`，daemon 据此清除该会话的通知/消息项。
- `dsh_photo` 现在只在 **Client 成功把照片加进会话草稿附件并 `/photo-ack`** 后发送（不再是照片落盘即发），可选回执。
- daemon 未启动/端口不可达时：静默失败（2s 超时、不写日志刷屏），不影响 DSH。

### 1.5 打开指定会话（daemon → 插件 → DSH 前端）

手机点开通知/消息列表里的 DSH 条目后，daemon 除把 DSH 窗口调到前台外，还应调用本插件的 `/open` 让 DSH 前端切到对应会话：

```
POST http://127.0.0.1:8766/open
Content-Type: text/plain;charset=UTF-8
{"sessionId":"<要显示的 DSH 会话 id>"}
```

返回 `{"ok":true,"id":"<请求 id>","sessionId":"…"}`（缺 `sessionId` → 400）。
流程：Host 入队 `pendingOpen`（新请求覆盖旧请求，TTL 120s）→ Client 半每 800ms 轮询 `GET /pending-open`（返回 `{ok:true,open:{id,sessionId,requestedAt}|null}`，读取不消费）→ 调用 `ctx.uiWorkspace.openSession(sessionId)`（与侧边栏点击会话行同一入口：同步替换 mainView 并让主区域回到 Conversation）→ `POST /open-ack {"id":"…"}` 确认清空（单次确认）→ Client 选中上报触发 Host 向 daemon 发 `dsh_resolve`。

说明：Host 不做 win32 窗口激活，窗口调前台由 daemon 的 `msg_click`/`popup_click` 逻辑负责；`/open` 不校验 sessionId 是否存在；需要至少一个已加载 Client 的 DSH 页面打开，否则请求保留到 TTL 过期；`/status.pendingOpen` 可查看当前排队请求。

### 2. 照片进入聊天输入框（草稿附件，不自动发送）

**需求变更（v1.1.0 起）**：照片不再调用 `sessionController.prompt` 自动发送，而是作为**当前会话聊天输入框的草稿附件**，等用户自己按发送。Host 半只负责校验/排队/提供图片，Client 半负责把图片加入 composer 草稿。

#### 2.1 daemon 调用 `/photo`

```
POST http://127.0.0.1:8766/photo
Content-Type: application/json
{"path":"D:\\终端面板\\inbox\\snap_20261215_120000.jpg"}
```

可选字段：`sessionId`（指定目标会话；不传见下方选择规则）、`force`（跳过同路径/同内容去重，重新排队）。
返回（成功排队）：`{"ok":true,"queued":true,"id":"<照片 id>","sessionId":"<目标会话或 null>","mediaType":"image/jpeg","bytes":N}`；
重复：`{"ok":true,"already":true,"queued":true|false,"id":"…","sessionId":"…"}`；
错误：403 路径不在 inboxDir / 404 文件不存在 / 415 非图片 / 400/500 其他。

不再使用 `text`、`mode` 字段（忽略），也不再有 502/503（模型不支持/草稿不可用等错误改由 Client 端处理）。

**目标会话选择规则**
1. body 给了 `sessionId` → 用它。
2. 否则用**照片到达 Host 时** Client 上报的当前主视图选中会话（`/status.currentSessionId`）。
3. 若当时没有选中会话 → `targetSessionId: null`，由第一个带着 `sessionId` 轮询 `/pending-photo` 的 Client 认领并绑定到其当前会话。

**排队规则**
- 若用户当前在别的会话，照片保留在 Host 队列里等目标会话重新成为当前主视图会话（可配合 `/open` 切过去）；Client 只取目标等于自己当前会话的照片。
- TTL 24 小时，队列上限 100 张（超出丢最旧）；`/status.pendingPhotos` 可查看排队列表（id/sessionId/name/requestedAt）。
- 去重：同一绝对路径、或 10 分钟内相同字节内容（sha256）再次 `/photo` 返回 `already:true`；`force:true` 重新排队（新 id）。inbox watcher 与 daemon `/photo` 同时命中同一文件只排一张。

#### 2.2 Client 取图与加草稿（插件内部自动完成，daemon 无需调用）

- `GET /pending-photo?sessionId=<当前会话 id>` → `{"ok":true,"sessionId":"…","photos":[{"id","name","mediaType","bytes","targetSessionId","requestedAt","url":"/photo-file?id=…"}]}`（按到达顺序；无 sessionId 或不属于该会话的返回空数组）。读取不清除队列。
- Client 每 800ms 轮询；对每张照片按顺序：`GET /photo-file?id=<id>` 取原始字节（`Content-Type: image/*`，CORS `*`）→ `new File([blob], name, {type: mediaType})`。
- 用 DSH 前端现有公开入口（与用户拖入/选择图片同一套草稿机制，不替换 composer 槽、不破坏输入框）：
  1. `ctx.sessions.binding(sessionId)` 取当前会话绑定（含 `binding.ctx`、`binding.session`）；
  2. `ctx.conversation.input.for(binding.ctx)` 取该会话的 `SessionInput`；
  3. 检查 `input.state.getSnapshot().phase`：`adjudicating` / `submitting` / `sending` 时不可改附件 → 不创建草稿，等待下一轮轮询（保留顺序）；
  4. `ctx.conversation.createDrafts(sessionId, [file], ordinary)`（`ordinary = sessionSnapshot.subagent === null`；普通会话会像手动选图一样创建预览并后台上传）得到草稿附件 id；
  5. `input.addAttachments(draftIds)` 把 id 追加到草稿附件列表（按到达顺序追加；返回 false 时调用 `conversation.releaseDraftAttachments(drafts)` 释放并下一轮重试）；
  6. 成功 → 标记已处理（防重复）并 `POST /photo-ack {"id":"…","sessionId":"…"}`。
- **绝不会调用 `input.submit()` / `conversation.send()` / `sessionController.prompt()`**：照片只作为草稿附件出现，用户自己输入文字（可选）并按发送。
- 失败/边界：同一照片 `createDrafts` 抛错 3 次 → `input.notify('error','终端面板照片未能加入输入框')` 并用 `POST /photo-ack {"id","failed":true}` 让 Host 丢弃（Host 不发 `dsh_photo` 回执）。输入框阶段忙碌只会无限等待重试，不产生重复附件（成功前不 ack）。
- 限制：草稿附件是浏览器内存对象（DSH 自身机制）；未发送前刷新/关闭页面会丢失草稿附件，需要重新上传或重新排队（Host 已 ack 的不会重发）。附件上传若被 DSH Host 拒绝（例如模型不支持图片、超限），会显示正常输入框的上传失败/重试 UI，与手动选图一致。

#### 2.3 inbox watcher（兜底，默认开启）

若 daemon 不调 `/photo`，Host 半轮询 `inboxDir` 中新增的 `snap_*` 图片（启动时已存在的文件不处理；每次大小稳定两轮后才入队，避免半截文件），入队逻辑与 `/photo` 相同（目标 = 当时当前选中会话或 null），10 分钟去重、失败退避重试 5 次后放弃。`watchInbox:false` 可完全交给 daemon 控制。

#### 2.4 接口汇总（本地桥 127.0.0.1:8766）

| 方法/路径 | 调用方 | 作用 |
|---|---|---|
| `POST /selection` | Client | 上报当前主视图会话/焦点/可见性 |
| `POST /open` | daemon | 入队切换会话请求 |
| `GET /pending-open` | Client | 取待处理切换请求 |
| `POST /open-ack` | Client | 确认已切换 |
| `POST /photo` | daemon | 照片入队（不会发送） |
| `GET /pending-photo?sessionId=` | Client | 取目标为当前会话的待加草稿照片 |
| `GET /photo-file?id=` | Client | 取照片原始字节（ack 后 404） |
| `POST /photo-ack` | Client | 确认已加入草稿（Host 发 `dsh_photo` 回执）或失败丢弃 |
| `GET /status` | 任意本机进程 | 诊断：版本、currentSessionId、viewing、pendingOpen、pendingPhotos、counters、lastDaemon、lastError |

### 3. 点击通知 → 显示对应会话（daemon 侧步骤）

1. daemon 收到 `msg_click`/`popup_click`（DSH 条目）：先把 DSH 窗口激活/调到前台（daemon 现有窗口激活逻辑，Host 不负责 win32）。
2. 调 `POST http://127.0.0.1:8766/open {"sessionId":"<消息里的 sessionId>"}`。
3. DSH 页面自动切到该会话；Host 随后（由 Client 选中上报）向 daemon 发 `dsh_resolve`，daemon 清除该会话的通知/消息项。
4. `/open` 返回 200 只表示请求已入队；实际切换结果可看 `/status.currentSessionId` 是否等于目标 id（或 daemon 收到对应 `dsh_resolve`）。

## 五、自测

运行（使用 DSH 自带 Electron Node，不依赖 PATH 里的 node）：

```powershell
powershell -ExecutionPolicy Bypass -File .\tests\run-tests.ps1
# 或只跑单元/集成（跳过真实 DSH 冒烟）：
powershell -ExecutionPolicy Bypass -File .\tests\run-tests.ps1 -SkipIsolated
```

脚本与结果保存在 `tests/results/*.log`（摘要见 `tests/RESULTS.md`）。自测不触碰当前 desktop profile，也不触碰正在运行的 DSH 进程。

隔离冒烟测试 `isolated-smoke.mjs`：在系统临时目录建 DSH_HOME 与空 inbox → 初始化临时 `web` profile → 把本 bundle 复制进临时 profile 的 `node_modules` 并加入 `dsh.profile.bundles` → 生成临时 `--patch` 覆盖该行 config（**私有随机 bridgePort**、`inboxDir` 指向空临时目录、`watchInbox:false`、`daemonUrl` 指向不可达端口、关闭通知，避免与已安装的 8766 桌面桥/真实 inbox/daemon 冲突）→ `dsh --profile web --patch <file> --port <随机> --no-open` 启动 → 检查 `/status`（version 1.1.0、pendingPhotos:[]）→ `/open`→`/pending-open`→`/open-ack` 队列往返 → 用 DSH 打印的 tokenized URL 登录后检查首页 boot graph 含 `@local/dsh-terminal-deck-bridge` 且组合 client bundle 可取到 → 按精确 PID 终止测试子进程并删除临时目录。
