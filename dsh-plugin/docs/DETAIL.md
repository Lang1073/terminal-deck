# 终端面板桥接（terminal-deck-bridge）v1.1.0

DSH 与「终端面板」电脑端 daemon（`127.0.0.1:8765`）之间的桥接插件。包含 Host 与 Client 两半，打包为同一个 bundle。

## 功能

1. **等待用户回应/确认通知**：监听 `approval/request`（工具权限确认）与 `user-questions/request`（向用户提问/计划确认），向 daemon 发送
   `{"type":"dsh","event":"waiting","sessionId":"…","sessionTitle":"…","text":"DSH 正在等待你的回应/确认"}`。
2. **对话请求完成通知**：监听会话日志的 `turn/end`（`reason.kind === "completed"`），发送
   `{"type":"dsh","event":"completed","sessionId":"…","sessionTitle":"…","text":"对话请求已完成 · 点击查看"}`。
3. **会话选中/正在查看**：Client 端监听主视图选中会话（`ctx.uiSession.adapter.current`）、窗口焦点与页面可见性，向 Host 的本地桥回报；Host 在用户选中/打开会话或回到该会话窗口时向 daemon 发送 `{"type":"dsh_resolve","sessionId":"…"}`。
4. **避免重复/打扰**：子代理（`origin: "subagent"`）会话不通知；同一会话正在前台可见时完成/等待不通知；同一轮同一完成事件只通知一次，同一会话并发等待只通知一次；daemon 未启动时静默失败，不刷屏。
5. **照片进入聊天输入框（草稿附件，v1.1.0 需求变更）**：照片**不再自动发送**，Host 只负责排队/提供图片，Client 把图片加入当前主视图会话的 composer 草稿附件，等用户自己按发送。
   - daemon `POST /photo {"path":"…","sessionId":"可选","force":false}`（或 inbox watcher 发现 `snap_*` 新图）→ Host 校验路径/图片类型/去重后入队，返回 `{ok:true,queued:true,id,sessionId,mediaType,bytes}`。
   - 目标会话：显式 `sessionId` → 否则照片到达时的当前主视图选中会话 → 若无则 `targetSessionId:null`，由首个带 `sessionId` 轮询 `/pending-photo` 的 Client 认领。
   - Client 每 800ms 轮询 `GET /pending-photo?sessionId=<当前会话>`，按到达顺序取图：`GET /photo-file?id=…` → `new File` → `ctx.conversation.input.for(binding.ctx)`（`SessionInput`）→ `ctx.conversation.createDrafts(sessionId, [file], ordinary)` → `input.addAttachments(ids)` → `POST /photo-ack {id}`。
   - 输入框在 `adjudicating`/`submitting`/`sending` 阶段时不动草稿，保持排队等下一轮；加入失败会释放已创建的草稿并重试；**不调用 submit/send/prompt**。
   - 如果照片目标会话不是当前会话（用户切走了），照片留在 Host 队列等目标会话回来（可用 `/open` 切回）；`/status.pendingPhotos` 可查看；TTL 24h，上限 100 张；同路径/同内容 10 分钟内去重。
   - 加入草稿成功后向 daemon 发 `{"type":"dsh_photo","path":"…"}` 回执；`/photo-ack {failed:true}` 丢弃时不发。
   - 限制：草稿附件是浏览器内存对象，未发送前刷新/关闭页面会丢失（DSH 自身机制）；图片上传校验失败沿用输入框的上传失败/重试 UI（例如模型不支持图片）。
6. **打开指定会话（点击通知）**：daemon `POST /open {"sessionId":"…"}` 入队；Client 半每 800ms 轮询 `GET /pending-open`，发现新请求后调用 DSH 前端 `ctx.uiWorkspace.openSession(sessionId)` 切到该会话并让主区域回到 Conversation，再 `POST /open-ack {"id":"…"}` 确认；切换后 Client 的选中上报自然触发 `dsh_resolve`。请求 TTL 120 秒，新请求覆盖旧请求。

## 配置（cordis.patch.yml 的 config）

| 字段 | 默认值 | 说明 |
|---|---|---|
| `daemonUrl` | `http://127.0.0.1:8765/event` | daemon 的 `/event` 地址 |
| `bridgeHost` | `127.0.0.1` | 本地桥监听地址（仅回环） |
| `bridgePort` | `8766` | 本地桥端口；Client 端默认连这个端口（测试可用 `window.__TERMINAL_DECK_BRIDGE_PORT__` 覆盖） |
| `inboxDir` | `D:\终端面板\inbox`（打包时按实际安装位置写入） | 照片目录（`/photo` 只接受该目录内文件；watcher 只看其中 `snap_*` 图片） |
| `watchInbox` | `true` | 是否轮询 inbox 新文件并排入照片队列（不自动发送） |
| `notifyWaiting` / `notifyCompleted` | `true` | 是否发送对应通知 |
| `pollMs` | `1500` | inbox 轮询间隔 |

## 本地桥接口（127.0.0.1:8766）

- `POST /selection`：Client 调用，`{"sessionId":"…|null","title":"…","focused":true,"visible":true}`。
- `POST /open`：daemon 调用，`{"sessionId":"…"}`，入队切换会话请求。
- `GET /pending-open`：Client 轮询，返回 `{"ok":true,"open":{"id":"…","sessionId":"…","requestedAt":…}|null}`（读取不清除）。
- `POST /open-ack`：Client 切换成功后调用，`{"id":"…"}` → `{"ok":true,"acknowledged":true|false}`。
- `POST /photo`：daemon 调用，`{"path":"…","sessionId":"可选","force":false}`，照片入队（不发送）。
- `GET /pending-photo?sessionId=…`：Client 轮询，返回该会话待加入草稿的照片元数据（含 `/photo-file?id=…` URL）。
- `GET /photo-file?id=…`：返回照片原始字节（`image/*`）；ack 后或未知 id 404。
- `POST /photo-ack`：Client 加入草稿成功后调用，`{"id":"…","sessionId":"…"}`；`failed:true` 表示失败丢弃。
- `GET /status`：查看版本、当前选中会话、`viewing`、`pendingOpen`、`pendingPhotos`、计数器、最近一次 daemon 请求结果、最近错误。

## 限制

- 通知依赖 DSH Host 正在运行；DSH 未启动时不会产生通知。
- 「正在查看」以浏览器/桌面窗口的 `document.hasFocus()` 与页面可见性判断；设置页等覆盖聊天区时仍视为在看该会话（与 DSH 自身 mainView 保留策略一致）。
- 照片改为草稿附件后不再依赖模型支持图片 / sessionController.prompt；但提交时仍受 DSH 输入框自身的附件校验（模型能力、大小/像素限制）约束，失败显示为常规输入框上传/发送错误。
- 草稿附件是浏览器内存对象，未发送前刷新/关闭页面会丢失；Host 已 ack 的照片不会重发。
- 照片目标会话为到达时的当前主视图会话；若用户不在该会话，照片排队等待（可用 `/open` 切换过去）；`/status.pendingPhotos` 可见。
- Client 端固定连接 `127.0.0.1:8766`（可由 `window.__TERMINAL_DECK_BRIDGE_PORT__` 覆盖）；若 Host 修改 `bridgePort`，Client 端需相应配置。
- `/open` 需要至少一个加载了 Client 半的 DSH 页面保持打开；页面没开时请求保留到 TTL（120s）过期。Host 不做窗口激活（win32），窗口调前台由 daemon 负责。
- 需要重新加载 Web 页面（或重启 DSH）让 Client 半生效；Host 半由 DSH 插件热加载/重启生效。
