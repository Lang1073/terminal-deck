import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { promises as fsp, mkdtempSync, rmSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { apply } from '../index.js'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const PKG_DIR = path.resolve(HERE, '..')
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

const unhandled = []
process.on('unhandledRejection', (reason) => { unhandled.push(reason) })

function freePort() {
  return new Promise((resolve, reject) => {
    const server = createServer()
    server.on('error', reject)
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address()
      server.close(() => resolve(port))
    })
  })
}

async function waitFor(fn, label = 'condition', timeoutMs = 4000) {
  const start = Date.now()
  for (;;) {
    let value
    try { value = await fn() } catch { value = false }
    if (value) return value
    if (Date.now() - start > timeoutMs) throw new Error(`timeout waiting for ${label}`)
    await sleep(25)
  }
}

async function startDaemon(events) {
  const server = createServer((req, res) => {
    let raw = ''
    req.on('data', (chunk) => { raw += chunk })
    req.on('end', () => {
      try { events.push(JSON.parse(raw)) } catch { /* ignore */ }
      res.writeHead(200, { 'Content-Type': 'application/json' })
      res.end('{"ok":true}')
    })
  })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  const { port } = server.address()
  return {
    url: `http://127.0.0.1:${port}/event`,
    close: () => new Promise((resolve) => {
      try { server.closeAllConnections?.() } catch { /* ignore */ }
      server.close(() => resolve())
    }),
  }
}

function makeCtx(sessions, options = {}) {
  const listeners = new Map()
  const effects = []
  const titleMap = options.titles || new Map()
  const services = {
    sessions: {
      get: (id) => sessions.get(id),
      list: () => [...sessions.values()],
    },
    sessionTitle: {
      get: (session) => (titleMap.has(session.id) ? { title: titleMap.get(session.id) } : undefined),
    },
    sessionController: {
      prompt: options.prompt || (async () => ({ accepted: true })),
      list: options.list || (async () => ({ items: [] })),
    },
  }
  const ctx = {
    on(type, fn) {
      const arr = listeners.get(type) || []
      arr.push(fn)
      listeners.set(type, arr)
      return () => {}
    },
    effect(fn) {
      const disposer = fn()
      if (typeof disposer === 'function') effects.push(disposer)
      return async () => {}
    },
    get(name) { return services[name] },
    _listeners: listeners,
    _services: services,
    _dispose() {
      while (effects.length > 0) {
        const disposer = effects.pop()
        try { disposer() } catch { /* ignore */ }
      }
    },
  }
  return ctx
}

async function postJsonTo(url, body) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'text/plain;charset=UTF-8' },
    body: JSON.stringify(body),
  })
  let json = null
  try { json = await res.json() } catch { /* ignore */ }
  return { status: res.status, json }
}

async function getStatus(port) {
  const res = await fetch(`http://127.0.0.1:${port}/status`)
  return res.json()
}

async function main() {
  // ---- package structural checks ------------------------------------------
  const pkg = JSON.parse(await fsp.readFile(path.join(PKG_DIR, 'package.json'), 'utf8'))
  assert.equal(pkg.name, '@local/dsh-terminal-deck-bridge')
  assert.equal(typeof apply, 'function')
  assert.ok(pkg.exports['.'], 'exports "." present')
  assert.ok(pkg.exports['./client'], 'exports "./client" present')
  assert.equal(pkg.dsh.client.platform, 'web')
  assert.ok(pkg.dsh.bundle.patch, 'bundle patch declared')
  for (const locale of ['zh', 'en']) {
    const dict = JSON.parse(await fsp.readFile(path.join(PKG_DIR, 'locale', `${locale}.json`), 'utf8'))
    assert.ok(dict.meta.title && dict.meta.description, `${locale} meta present`)
  }

  // ---- daemon + shared fixtures ------------------------------------------
  const tempRoot = mkdtempSync(path.join(os.tmpdir(), 'td-bridge-'))
  const inboxDir = path.join(tempRoot, 'inbox')
  await fsp.mkdir(inboxDir, { recursive: true })
  const events = []
  const daemon = await startDaemon(events)
  const bridgePort = await freePort()
  const bridge = `http://127.0.0.1:${bridgePort}`

  const sessions = new Map([
    ['s1', { id: 's1', header: { cwd: 'C:\\work\\demo' }, seq: 10 }],
    ['s2', { id: 's2', header: { cwd: 'D:\\work' }, seq: 20 }],
    ['sub1', { id: 'sub1', header: { origin: 'subagent', cwd: 'D:\\sub' }, seq: 5 }],
  ])
  const titles = new Map([['s1', '主会话']])
  const promptCalls = []
  const ctx = makeCtx(sessions, {
    titles,
    prompt: async (request, signal) => {
      promptCalls.push({ request, aborted: signal.aborted })
      return { accepted: true }
    },
    list: async () => ({ items: [{ sessionId: 'side1', origin: 'subagent' }, { sessionId: 's2' }] }),
  })
  apply(ctx, {
    daemonUrl: daemon.url,
    bridgeHost: '127.0.0.1',
    bridgePort,
    inboxDir,
    watchInbox: false,
    pollMs: 300,
  })
  await waitFor(async () => (await getStatus(bridgePort)).ok === true, 'bridge server listening')

  const countEvents = (type, predicate = () => true) => events.filter((e) => e.type === type && predicate(e)).length
  const countWaiting = (id) => countEvents('dsh', (e) => e.event === 'waiting' && (!id || e.sessionId === id))
  const countCompleted = (id) => countEvents('dsh', (e) => e.event === 'completed' && (!id || e.sessionId === id))
  const countResolve = (id) => countEvents('dsh_resolve', (e) => e.sessionId === id)

  const approval = ctx._listeners.get('approval/request')[0]
  const question = ctx._listeners.get('user-questions/request')[0]
  const onSessionEvent = ctx._listeners.get('session/event')[0]
  assert.ok(approval && question && onSessionEvent, 'all listeners registered')

  // ---- 1. approval -> waiting, pass-through preserved, concurrent dedupe --
  let releaseFirst
  const firstApproval = approval(
    { agent: { id: 's1' } },
    () => new Promise((resolve) => { releaseFirst = resolve }),
  )
  await waitFor(() => countWaiting('s1') === 1, 'waiting notification')
  const waitingEvent = events.find((e) => e.type === 'dsh' && e.event === 'waiting')
  assert.equal(waitingEvent.sessionTitle, '主会话')
  assert.equal(waitingEvent.text, 'DSH 正在等待你的回应/确认')
  assert.deepEqual(Object.keys(waitingEvent).sort(), ['event', 'sessionId', 'sessionTitle', 'text', 'type'])

  const secondApproval = approval({ agent: { id: 's1' } }, () => Promise.resolve('rejected'))
  assert.equal(await secondApproval, 'rejected')
  await sleep(80)
  assert.equal(countWaiting('s1'), 1, 'concurrent wait is not re-notified')
  releaseFirst('allowed-once')
  assert.equal(await firstApproval, 'allowed-once')

  const thirdApproval = approval({ agent: { id: 's1' } }, async () => 'allowed-once')
  assert.equal(await thirdApproval, 'allowed-once')
  await waitFor(() => countWaiting('s1') === 2, 'waiting again after settle')
  assert.equal(countWaiting('s1'), 2)

  // ---- 2. user-questions -> waiting; title fallback to cwd basename -------
  const answer = await question({ agent: { id: 's2' } }, async () => ({ answers: [] }))
  assert.deepEqual(answer, { answers: [] })
  await waitFor(() => countWaiting('s2') === 1, 'question waiting notification')
  const qEvent = events.find((e) => e.type === 'dsh' && e.event === 'waiting' && e.sessionId === 's2')
  assert.equal(qEvent.sessionTitle, 'work')

  // subagent waits never notify
  await approval({ agent: { id: 'sub1' } }, async () => 'rejected')
  await sleep(80)
  assert.equal(countWaiting('sub1'), 0)

  // ---- 3. turn/end completed -> completed notification, dedupe, filters ---
  const turnEnd = (session, turn, kind = 'completed') => onSessionEvent(session, {
    type: 'turn/end',
    data: { turn, reason: { kind } },
  })
  turnEnd(sessions.get('s1'), 1)
  await waitFor(() => countCompleted('s1') === 1, 'completed notification')
  const completedEvent = events.find((e) => e.type === 'dsh' && e.event === 'completed')
  assert.equal(completedEvent.text, '对话请求已完成 · 点击查看')
  assert.equal(completedEvent.sessionId, 's1')
  turnEnd(sessions.get('s1'), 1)
  await sleep(100)
  assert.equal(countCompleted('s1'), 1, 'same turn is deduped')
  turnEnd(sessions.get('sub1'), 1)
  await sleep(80)
  assert.equal(countCompleted('sub1'), 0, 'subagent turn not notified')
  turnEnd(sessions.get('s2'), 9, 'aborted')
  await sleep(80)
  assert.equal(countCompleted('s2'), 0, 'aborted turn not notified')

  // ---- 4. selection -> dsh_resolve; viewing suppresses completed ----------
  let res = await postJsonTo(`${bridge}/selection`, { sessionId: 's1', focused: true, visible: true, title: '主会话' })
  assert.equal(res.status, 200)
  await waitFor(() => countResolve('s1') === 1, 'resolve on open')
  await postJsonTo(`${bridge}/selection`, { sessionId: 's1', focused: true, visible: true })
  await sleep(80)
  assert.equal(countResolve('s1'), 1, 'heartbeat does not re-resolve')

  turnEnd(sessions.get('s1'), 2)
  await sleep(120)
  assert.equal(countCompleted('s1'), 1, 'completed while viewing s1 is suppressed')

  await postJsonTo(`${bridge}/selection`, { sessionId: 's1', focused: false, visible: true })
  turnEnd(sessions.get('s1'), 3)
  await waitFor(() => countCompleted('s1') === 2, 'completed after losing focus')

  await postJsonTo(`${bridge}/selection`, { sessionId: 's1', focused: true, visible: true })
  await waitFor(() => countResolve('s1') === 2, 'resolve on refocus')

  await postJsonTo(`${bridge}/selection`, { sessionId: 's2', focused: true, visible: true })
  await waitFor(() => countResolve('s2') === 1, 'resolve on session switch')

  // waiting while viewing current session suppressed, then fires after switch
  const beforeS2Wait = countWaiting('s2')
  const viewWait = question({ agent: { id: 's2' } }, async () => ({ answers: [] }))
  await viewWait
  await sleep(80)
  assert.equal(countWaiting('s2'), beforeS2Wait, 'waiting while viewing s2 suppressed')

  // ---- 4b. /open queue + /pending-open + /open-ack ------------------------
  let openRes = await postJsonTo(`${bridge}/open`, {})
  assert.equal(openRes.status, 400)
  openRes = await postJsonTo(`${bridge}/open`, { sessionId: '' })
  assert.equal(openRes.status, 400)
  openRes = await postJsonTo(`${bridge}/open`, { sessionId: 's1' })
  assert.equal(openRes.status, 200, JSON.stringify(openRes.json))
  assert.equal(openRes.json.ok, true)
  assert.equal(openRes.json.sessionId, 's1')
  const openId = openRes.json.id
  assert.equal(typeof openId, 'string')
  assert.ok(openId.length > 8)

  let pendingRes = await (await fetch(`${bridge}/pending-open`)).json()
  assert.equal(pendingRes.ok, true)
  assert.equal(pendingRes.open.id, openId)
  assert.equal(pendingRes.open.sessionId, 's1')
  assert.equal(typeof pendingRes.open.requestedAt, 'number')
  pendingRes = await (await fetch(`${bridge}/pending-open`)).json()
  assert.equal(pendingRes.open.id, openId, 'reading pending-open does not consume it')

  let statusRes = await getStatus(bridgePort)
  assert.equal(statusRes.pendingOpen.id, openId)
  assert.equal(statusRes.pendingOpen.sessionId, 's1')

  let ackRes = await postJsonTo(`${bridge}/open-ack`, { id: 'wrong-id' })
  assert.equal(ackRes.status, 200)
  assert.equal(ackRes.json.acknowledged, false)
  ackRes = await postJsonTo(`${bridge}/open-ack`, { id: openId })
  assert.equal(ackRes.json.acknowledged, true)
  pendingRes = await (await fetch(`${bridge}/pending-open`)).json()
  assert.equal(pendingRes.open, null)
  ackRes = await postJsonTo(`${bridge}/open-ack`, { id: openId })
  assert.equal(ackRes.json.acknowledged, false, 'ack is single-shot')

  const openA = await postJsonTo(`${bridge}/open`, { sessionId: 's1' })
  const openB = await postJsonTo(`${bridge}/open`, { sessionId: 's2' })
  assert.notEqual(openA.json.id, openB.json.id)
  pendingRes = await (await fetch(`${bridge}/pending-open`)).json()
  assert.equal(pendingRes.open.id, openB.json.id, 'latest open request wins')
  assert.equal(pendingRes.open.sessionId, 's2')
  await postJsonTo(`${bridge}/open-ack`, { id: openB.json.id })

  // ---- 5. photos queue for the composer draft (never auto-sent) -----------
  const jpeg = Buffer.from([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10, 0x4a, 0x46, 0x49, 0x46, 0x00, 0x01, 0xff, 0xd9])
  const photoPath = path.join(inboxDir, 'snap_20261215_120000.jpg')
  await fsp.writeFile(photoPath, jpeg)

  res = await postJsonTo(`${bridge}/photo`, { path: photoPath, text: 'ignored caption', mode: 'steer' })
  assert.equal(res.status, 200, JSON.stringify(res.json))
  assert.equal(res.json.ok, true)
  assert.equal(res.json.queued, true)
  assert.equal(res.json.sessionId, 's2', 'photo targets the currently selected session')
  assert.equal(res.json.mediaType, 'image/jpeg')
  assert.equal(res.json.bytes, jpeg.length)
  assert.equal(typeof res.json.id, 'string')
  const photoId = res.json.id
  assert.equal(promptCalls.length, 0, 'photo arrival never calls sessionController.prompt')

  let pendingPhotosRes = await (await fetch(`${bridge}/pending-photo?sessionId=s2`)).json()
  assert.equal(pendingPhotosRes.ok, true)
  assert.equal(pendingPhotosRes.photos.length, 1)
  const listedPhoto = pendingPhotosRes.photos[0]
  assert.equal(listedPhoto.id, photoId)
  assert.equal(listedPhoto.name, 'snap_20261215_120000.jpg')
  assert.equal(listedPhoto.mediaType, 'image/jpeg')
  assert.equal(listedPhoto.bytes, jpeg.length)
  assert.equal(listedPhoto.targetSessionId, 's2')
  assert.equal(listedPhoto.url, `/photo-file?id=${encodeURIComponent(photoId)}`)

  // only the target session's Client sees it
  pendingPhotosRes = await (await fetch(`${bridge}/pending-photo?sessionId=s1`)).json()
  assert.equal(pendingPhotosRes.photos.length, 0, 'other sessions do not receive the photo')
  pendingPhotosRes = await (await fetch(`${bridge}/pending-photo`)).json()
  assert.equal(pendingPhotosRes.photos.length, 0, 'no sessionId returns no photos')

  // raw bytes endpoint
  let fileRes = await fetch(`${bridge}${listedPhoto.url}`)
  assert.equal(fileRes.status, 200)
  assert.equal(fileRes.headers.get('content-type'), 'image/jpeg')
  assert.deepEqual(Buffer.from(await fileRes.arrayBuffer()), jpeg)

  // same path and same bytes under another name are deduped
  res = await postJsonTo(`${bridge}/photo`, { path: photoPath })
  assert.equal(res.status, 200)
  assert.equal(res.json.already, true)
  assert.equal(res.json.queued, true)
  assert.equal(res.json.id, photoId)
  const copyPath = path.join(inboxDir, 'snap_copy.jpg')
  await fsp.writeFile(copyPath, jpeg)
  res = await postJsonTo(`${bridge}/photo`, { path: copyPath })
  assert.equal(res.status, 200)
  assert.equal(res.json.already, true)
  assert.equal(res.json.id, photoId, 'content hash dedupe across paths')
  pendingPhotosRes = await (await fetch(`${bridge}/pending-photo?sessionId=s2`)).json()
  assert.equal(pendingPhotosRes.photos.length, 1, 'dedupe keeps one queued entry')

  // invalid inputs
  const outsidePath = path.join(tempRoot, 'snap_outside.jpg')
  await fsp.writeFile(outsidePath, jpeg)
  res = await postJsonTo(`${bridge}/photo`, { path: outsidePath })
  assert.equal(res.status, 403)
  res = await postJsonTo(`${bridge}/photo`, { path: path.join(inboxDir, 'snap_missing.jpg') })
  assert.equal(res.status, 404)
  const badPath = path.join(inboxDir, 'snap_bad.jpg')
  await fsp.writeFile(badPath, Buffer.from('not an image'))
  res = await postJsonTo(`${bridge}/photo`, { path: badPath })
  assert.equal(res.status, 415)

  // the Client acknowledges only after adding the photo to the draft
  let photoAck = await postJsonTo(`${bridge}/photo-ack`, { id: 'wrong-id' })
  assert.equal(photoAck.status, 200)
  assert.equal(photoAck.json.acknowledged, false)
  photoAck = await postJsonTo(`${bridge}/photo-ack`, { id: photoId, sessionId: 's2' })
  assert.equal(photoAck.json.acknowledged, true)
  await waitFor(() => events.some((e) => e.type === 'dsh_photo' && e.path === photoPath), 'photo receipt on draft attach')
  pendingPhotosRes = await (await fetch(`${bridge}/pending-photo?sessionId=s2`)).json()
  assert.equal(pendingPhotosRes.photos.length, 0, 'ack removes the queued photo')
  fileRes = await fetch(`${bridge}${listedPhoto.url}`)
  assert.equal(fileRes.status, 404, 'acked photo bytes are no longer served')
  assert.equal((await postJsonTo(`${bridge}/photo-ack`, { id: photoId })).json.acknowledged, false)

  // target session waiting: photo for s1 is invisible while current is s2
  const jpeg2 = Buffer.concat([jpeg, Buffer.from([0x00])])
  const s1Path = path.join(inboxDir, 'snap_for_s1.jpg')
  await fsp.writeFile(s1Path, jpeg2)
  res = await postJsonTo(`${bridge}/photo`, { path: s1Path, sessionId: 's1' })
  assert.equal(res.status, 200)
  assert.equal(res.json.sessionId, 's1')
  const s1PhotoId = res.json.id
  pendingPhotosRes = await (await fetch(`${bridge}/pending-photo?sessionId=s2`)).json()
  assert.equal(pendingPhotosRes.photos.length, 0, 'photo waits for its target session')
  pendingPhotosRes = await (await fetch(`${bridge}/pending-photo?sessionId=s1`)).json()
  assert.equal(pendingPhotosRes.photos.length, 1)
  assert.equal(pendingPhotosRes.photos[0].id, s1PhotoId)

  // no selection at arrival -> null target, claimed by the first polling Client
  await postJsonTo(`${bridge}/selection`, { sessionId: null, focused: true, visible: true })
  const jpeg3 = Buffer.concat([jpeg, Buffer.from([0x01])])
  const nullPath = path.join(inboxDir, 'snap_no_session.jpg')
  await fsp.writeFile(nullPath, jpeg3)
  res = await postJsonTo(`${bridge}/photo`, { path: nullPath })
  assert.equal(res.status, 200)
  assert.equal(res.json.sessionId, null)
  const nullPhotoId = res.json.id
  pendingPhotosRes = await (await fetch(`${bridge}/pending-photo?sessionId=s1`)).json()
  const s1Ids = pendingPhotosRes.photos.map((p) => p.id)
  assert.ok(s1Ids.includes(nullPhotoId), 'null target claimed by first polling session')
  assert.ok(s1Ids.includes(s1PhotoId))
  pendingPhotosRes = await (await fetch(`${bridge}/pending-photo?sessionId=s2`)).json()
  assert.ok(!pendingPhotosRes.photos.some((p) => p.id === nullPhotoId), 'claimed photo stays with s1')
  await postJsonTo(`${bridge}/photo-ack`, { id: s1PhotoId })
  await postJsonTo(`${bridge}/photo-ack`, { id: nullPhotoId })

  // force requeues after delivery with a new id
  res = await postJsonTo(`${bridge}/photo`, { path: photoPath, force: true })
  assert.equal(res.status, 200)
  assert.equal(res.json.queued, true)
  assert.notEqual(res.json.id, photoId)
  await postJsonTo(`${bridge}/photo-ack`, { id: res.json.id })

  // status exposes diagnostics; prompt was never called
  const status = await getStatus(bridgePort)
  assert.equal(status.ok, true)
  assert.equal(status.version, '1.1.0')
  assert.equal(status.currentSessionId, null)
  assert.deepEqual(status.pendingPhotos, [])
  assert.ok(status.counters.notifications >= 3)
  assert.ok(status.counters.photos >= 4)
  assert.ok(status.counters.photoAttachments >= 2)
  assert.equal(promptCalls.length, 0, 'host never auto-sends a prompt for photos')

  ctx._dispose()

  // ---- 6. inbox watcher (queues drafts, never sends) ----------------------
  const watchInboxDir = path.join(tempRoot, 'inbox2')
  await fsp.mkdir(watchInboxDir, { recursive: true })
  const oldPath = path.join(watchInboxDir, 'snap_old.jpg')
  await fsp.writeFile(oldPath, jpeg)
  const watchCalls = []
  const watchEvents = []
  const watchDaemon = await startDaemon(watchEvents)
  const watchPort = await freePort()
  const watchCtx = makeCtx(sessions, {
    titles,
    prompt: async (request) => { watchCalls.push(request); return { accepted: true } },
  })
  const watchBridge = `http://127.0.0.1:${watchPort}`
  apply(watchCtx, {
    daemonUrl: watchDaemon.url,
    bridgePort: watchPort,
    inboxDir: watchInboxDir,
    watchInbox: true,
    pollMs: 200,
  })
  await waitFor(async () => (await getStatus(watchPort)).ok === true, 'watch bridge listening')
  await sleep(500)
  let watchPending = await (await fetch(`${watchBridge}/pending-photo?sessionId=s2`)).json()
  assert.equal(watchPending.photos.length, 0, 'pre-existing inbox files are not queued')
  assert.equal(watchCalls.length, 0)

  const png = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00, 0x00, 0x00, 0x0d])
  const newPath = path.join(watchInboxDir, 'snap_new.png')
  await fsp.writeFile(newPath, png)
  const watchedPhoto = await waitFor(async () => {
    const r = await (await fetch(`${watchBridge}/pending-photo?sessionId=s2`)).json()
    return r.photos.length === 1 ? r.photos[0] : null
  }, 'watcher queues new snap file')
  assert.equal(watchedPhoto.name, 'snap_new.png')
  assert.equal(watchedPhoto.mediaType, 'image/png')
  assert.equal(watchedPhoto.bytes, png.length)
  assert.equal(watchedPhoto.targetSessionId, 's2', 'null target claimed by polling session')
  await postJsonTo(`${watchBridge}/photo-ack`, { id: watchedPhoto.id })

  const txtPath = path.join(watchInboxDir, 'snap_note.txt')
  await fsp.writeFile(txtPath, 'ignore me')
  await sleep(600)
  watchPending = await (await fetch(`${watchBridge}/pending-photo?sessionId=s2`)).json()
  assert.equal(watchPending.photos.length, 0, 'non-image snap files are ignored')

  // daemon /photo and the watcher racing on the same new file queue it once
  const bothPath = path.join(watchInboxDir, 'snap_both.jpg')
  await fsp.writeFile(bothPath, jpeg)
  const bothRes = await postJsonTo(`${watchBridge}/photo`, { path: bothPath })
  assert.equal(bothRes.status, 200)
  assert.equal(bothRes.json.queued, true)
  await sleep(900)
  watchPending = await (await fetch(`${watchBridge}/pending-photo?sessionId=s2`)).json()
  assert.equal(watchPending.photos.length, 1, 'watcher and daemon dedupe the same file')
  assert.equal(watchPending.photos[0].name, 'snap_both.jpg')
  await postJsonTo(`${watchBridge}/photo-ack`, { id: watchPending.photos[0].id })
  await sleep(500)
  watchPending = await (await fetch(`${watchBridge}/pending-photo?sessionId=s2`)).json()
  assert.equal(watchPending.photos.length, 0, 'acked file is not requeued by the watcher')
  assert.equal(watchCalls.length, 0, 'watcher never auto-sends')
  watchCtx._dispose()
  await watchDaemon.close()

  // ---- 7. daemon down: quiet, no unhandled rejection ---------------------
  const deadPort = await freePort()
  const quietWarnings = []
  const originalWarn = console.warn
  console.warn = (...args) => { quietWarnings.push(args.join(' ')) }
  let quietCtx
  try {
    const quietPort = await freePort()
    quietCtx = makeCtx(sessions, {
      titles,
      prompt: async () => ({ accepted: true }),
      list: async () => ({ items: [] }),
    })
    apply(quietCtx, {
      daemonUrl: `http://127.0.0.1:${deadPort}/event`,
      bridgePort: quietPort,
      inboxDir,
      watchInbox: false,
      pollMs: 300,
    })
    await waitFor(async () => (await getStatus(quietPort)).ok === true, 'quiet bridge listening')
    const quietApproval = quietCtx._listeners.get('approval/request')[0]
    assert.equal(await quietApproval({ agent: { id: 's1' } }, async () => 'allowed-once'), 'allowed-once')
    quietCtx._listeners.get('session/event')[0](sessions.get('s1'), {
      type: 'turn/end', data: { turn: 7, reason: { kind: 'completed' } },
    })
    await waitFor(async () => {
      const st = await getStatus(quietPort)
      return st.lastDaemon.at > 0 && st.lastDaemon.ok === false
    }, 'failed daemon post recorded')
    await sleep(150)
    assert.equal(quietWarnings.length, 0, 'no console warnings when daemon is down')
    assert.equal(unhandled.length, 0, 'no unhandled rejections')
  } finally {
    console.warn = originalWarn
    if (quietCtx) quietCtx._dispose()
  }

  // ---- cleanup ------------------------------------------------------------
  ctx._dispose()
  await daemon.close()
  try { rmSync(tempRoot, { recursive: true, force: true }) } catch { /* ignore */ }
  await sleep(100)
  assert.equal(unhandled.length, 0, `unexpected unhandled rejections: ${unhandled.join('; ')}`)
  console.log('host.test.mjs: ALL PASSED')
}

main().catch((error) => {
  console.error(error)
  process.exit(1)
})
