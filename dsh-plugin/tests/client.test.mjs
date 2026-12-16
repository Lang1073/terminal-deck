import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { promises as fsp, mkdtempSync, rmSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { apply as applyHost } from '../index.js'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const PKG_DIR = path.resolve(HERE, '..')
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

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

function createEventTarget() {
  const map = new Map()
  return {
    addEventListener(type, fn) {
      const set = map.get(type) || new Set()
      set.add(fn)
      map.set(type, set)
    },
    removeEventListener(type, fn) {
      map.get(type)?.delete(fn)
    },
    dispatch(type) {
      for (const fn of [...(map.get(type) || [])]) fn({ type })
    },
    count(type) { return map.get(type)?.size || 0 },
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

async function main() {
  const tempRoot = mkdtempSync(path.join(os.tmpdir(), 'td-client-'))
  const inboxDir = path.join(tempRoot, 'inbox')
  await fsp.mkdir(inboxDir, { recursive: true })
  const daemonEvents = []
  const daemon = await startDaemon(daemonEvents)
  const bridgePort = await freePort()

  // ---- Host side of the bridge (same process, real loopback HTTP) ---------
  const hostListeners = new Map()
  const hostDisposers = []
  const session = { id: 's1', header: { cwd: 'C:\\work\\demo' }, seq: 10 }
  const hostCtx = {
    on(type, fn) {
      const arr = hostListeners.get(type) || []
      arr.push(fn)
      hostListeners.set(type, arr)
      return () => {}
    },
    effect(fn) {
      const disposer = fn()
      if (typeof disposer === 'function') hostDisposers.push(disposer)
      return async () => {}
    },
    get(name) {
      if (name === 'sessions') return { get: (id) => (id === 's1' ? session : undefined), list: () => [session] }
      if (name === 'sessionController') return { prompt: async () => ({ accepted: true }), list: async () => ({ items: [] }) }
      return undefined
    },
  }
  applyHost(hostCtx, {
    daemonUrl: daemon.url,
    bridgePort,
    inboxDir,
    watchInbox: false,
    pollMs: 300,
  })
  await waitFor(async () => {
    const res = await fetch(`http://127.0.0.1:${bridgePort}/status`)
    return (await res.json()).ok === true
  }, 'bridge server up')

  // ---- Browser globals mock ----------------------------------------------
  const originalFetch = globalThis.fetch
  const selectionPosts = []
  globalThis.fetch = async (url, init) => {
    const target = String(url)
    if (target.endsWith('/selection')) {
      try { selectionPosts.push(JSON.parse(init.body)) } catch { selectionPosts.push({ raw: init.body }) }
    }
    return originalFetch(url, init)
  }
  const originalSetInterval = globalThis.setInterval
  globalThis.setInterval = (...args) => {
    const timer = originalSetInterval(...args)
    if (timer && typeof timer.unref === 'function') timer.unref()
    return timer
  }

  const windowTarget = createEventTarget()
  const documentTarget = createEventTarget()
  const docState = { focused: true, visibilityState: 'visible' }
  let currentBinding = { key: 's1' }
  const currentSubs = new Set()
  const listSubs = new Set()
  const listState = {
    ids: ['s1', 's2'],
    byId: {
      s1: { id: 's1', displayTitle: '主会话', retainedBy: { mainView: 1 } },
      s2: { id: 's2', displayTitle: '次会话', retainedBy: {} },
    },
  }
  const retainInfoMap = {
    s1: { retainedBy: { mainView: 1 } },
    s2: { retainedBy: {} },
  }

  const windowMock = {
    __ModuleLoader__: {
      definition: null,
      load(def) { this.definition = def },
    },
    __TERMINAL_DECK_BRIDGE_PORT__: bridgePort,
    addEventListener: windowTarget.addEventListener,
    removeEventListener: windowTarget.removeEventListener,
  }
  const documentMock = {
    hasFocus() { return docState.focused },
    get visibilityState() { return docState.visibilityState },
    addEventListener: documentTarget.addEventListener,
    removeEventListener: documentTarget.removeEventListener,
  }
  globalThis.window = windowMock
  globalThis.document = documentMock

  const clientUrl = pathToFileURL(path.join(PKG_DIR, 'client.js')).href + `?t=${Date.now()}`
  try {
    await import(clientUrl)
  } catch (error) {
    // restore globals before failing
    globalThis.fetch = originalFetch
    globalThis.setInterval = originalSetInterval
    throw error
  }
  const definition = windowMock.__ModuleLoader__.definition
  assert.ok(definition, 'client.js registers a module definition')
  assert.equal(definition.id, '@local/dsh-terminal-deck-bridge')
  const plugin = definition.factory(() => { throw new Error('client plugin must require no shared modules') })
  assert.deepEqual(plugin.inject, ['sessions', 'uiSession', 'uiWorkspace', 'conversation'])

  const clientDisposers = []
  const openedSessions = []
  const draftIds = { s1: [], s2: [] }
  const composerPhase = { s1: 'plain', s2: 'plain' }
  const draftLedger = { creates: [], attached: [], released: [], notices: [], submits: 0 }
  let draftSeq = 0
  const bindings = {
    s1: { sessionId: 's1', ctx: { _sessionId: 's1' }, session: { getSnapshot: () => ({ subagent: null }) } },
    s2: { sessionId: 's2', ctx: { _sessionId: 's2' }, session: { getSnapshot: () => ({ subagent: null }) } },
  }
  const inputForSession = (actx) => {
    const sid = actx && actx._sessionId
    return {
      state: { getSnapshot: () => ({ phase: composerPhase[sid] || 'plain', attachmentIds: [...(draftIds[sid] || [])] }) },
      addAttachments(ids) {
        const phase = composerPhase[sid] || 'plain'
        if (phase === 'adjudicating' || phase === 'submitting' || phase === 'sending') return false
        draftIds[sid] = [...(draftIds[sid] || []), ...ids]
        draftLedger.attached.push({ sessionId: sid, ids: [...ids] })
        return true
      },
      notify(level, text) { draftLedger.notices.push({ sessionId: sid, level, text }) },
      submit() { draftLedger.submits += 1 },
    }
  }
  const conversationMock = {
    input: { for: inputForSession },
    createDrafts(sessionId, files, uploadImages) {
      const drafts = files.map((file) => {
        const id = `draft-${sessionId}-${++draftSeq}`
        draftLedger.creates.push({
          sessionId, id, uploadImages,
          name: file.name, type: file.type, size: file.size, file,
        })
        return { kind: 'image', id, file, previewUrl: `blob:mock-${id}` }
      })
      return drafts
    },
    releaseDraftAttachments(drafts) {
      for (const draft of drafts) draftLedger.released.push(draft.id)
    },
  }
  const clientCtx = {
    sessions: {
      list: {
        getSnapshot: () => listState,
        subscribe: (fn) => { listSubs.add(fn); return () => listSubs.delete(fn) },
      },
      retainInfo: (id) => ({
        getSnapshot: () => retainInfoMap[id] || { retainedBy: {} },
        subscribe: () => () => {},
      }),
      binding: (id) => bindings[id],
    },
    uiSession: {
      adapter: {
        current: {
          getSnapshot: () => currentBinding,
          subscribe: (fn) => { currentSubs.add(fn); return () => currentSubs.delete(fn) },
        },
      },
    },
    uiWorkspace: {
      openSession(id) {
        openedSessions.push(id)
        currentBinding = { key: id }
        for (const fn of [...currentSubs]) fn()
      },
    },
    conversation: conversationMock,
    get(name) {
      if (name === 'conversation') return conversationMock
      return undefined
    },
    effect(fn) {
      const disposer = fn()
      if (typeof disposer === 'function') clientDisposers.push(disposer)
      return async () => {}
    },
    on() { return () => {} },
  }
  plugin.apply(clientCtx)
  assert.equal(clientDisposers.length, 1, 'one reporter effect installed')

  const resolveCount = (id) => daemonEvents.filter((e) => e.type === 'dsh_resolve' && e.sessionId === id).length

  // initial report: s1 focused+visible, title from list
  await waitFor(() => selectionPosts.length >= 1, 'initial selection post')
  assert.deepEqual(selectionPosts[0], { sessionId: 's1', title: '主会话', focused: true, visible: true })
  await waitFor(() => resolveCount('s1') === 1, 'host resolve s1')

  // switch session -> new report, host resolves the new session
  currentBinding = { key: 's2' }
  for (const fn of [...currentSubs]) fn()
  await waitFor(() => selectionPosts.some((p) => p.sessionId === 's2'), 'switch report')
  await waitFor(() => resolveCount('s2') === 1, 'host resolve s2')
  assert.equal(selectionPosts.filter((p) => p.sessionId === 's2').length, 1)
  const s2Post = selectionPosts.find((p) => p.sessionId === 's2')
  assert.equal(s2Post.title, '次会话')

  // identical signature: no duplicate post
  const postsBefore = selectionPosts.length
  for (const fn of [...currentSubs]) fn()
  currentBinding = { key: 's2' }
  await sleep(120)
  assert.equal(selectionPosts.length, postsBefore, 'unchanged selection does not re-post')

  // blur -> posts focused:false; host stops suppressing for s2
  docState.focused = false
  windowTarget.dispatch('blur')
  await waitFor(() => selectionPosts.some((p) => p.sessionId === 's2' && p.focused === false), 'blur post')

  // focus -> posts focused:true; host resolves s2 again
  docState.focused = true
  windowTarget.dispatch('focus')
  await waitFor(() => selectionPosts.filter((p) => p.sessionId === 's2' && p.focused === true).length >= 2, 'focus post')
  await waitFor(() => resolveCount('s2') === 2, 'host resolve s2 on refocus')

  // visibility hidden -> visible:false
  docState.visibilityState = 'hidden'
  documentTarget.dispatch('visibilitychange')
  await waitFor(() => selectionPosts.some((p) => p.visible === false), 'visibility post')

  // fallback when adapter has no binding: scan mainView retainInfo
  docState.visibilityState = 'visible'
  currentBinding = { key: undefined }
  for (const fn of [...currentSubs]) fn()
  await waitFor(() => selectionPosts.some((p) => p.sessionId === 's1' && p.visible === true), 'fallback selection scan')

  // pagehide sends an immediate report
  const beforeHide = selectionPosts.length
  windowTarget.dispatch('pagehide')
  await waitFor(() => selectionPosts.length > beforeHide, 'pagehide post')

  // ---- /open: daemon asks to show a session; client switches main view -----
  const resolvesS2Before = resolveCount('s2')
  const postsS2Before = selectionPosts.filter((p) => p.sessionId === 's2').length
  const openRes = await originalFetch(`http://127.0.0.1:${bridgePort}/open`, {
    method: 'POST',
    headers: { 'Content-Type': 'text/plain;charset=UTF-8' },
    body: JSON.stringify({ sessionId: 's2' }),
  })
  const openBody = await openRes.json()
  assert.equal(openRes.status, 200)
  assert.equal(openBody.ok, true)
  await waitFor(() => openedSessions.includes('s2'), 'client calls uiWorkspace.openSession')
  assert.equal(openedSessions[0], 's2')
  await waitFor(
    () => selectionPosts.filter((p) => p.sessionId === 's2').length > postsS2Before,
    'open triggers selection report for s2',
  )
  await waitFor(() => resolveCount('s2') > resolvesS2Before, 'open triggers dsh_resolve for s2')
  const pendingAfterAck = await (await originalFetch(`http://127.0.0.1:${bridgePort}/pending-open`)).json()
  await waitFor(async () => {
    const pending = await (await originalFetch(`http://127.0.0.1:${bridgePort}/pending-open`)).json()
    return pending.open === null
  }, 'open-ack clears pending open')
  assert.equal(pendingAfterAck.ok, true)
  await sleep(1800)
  assert.equal(openedSessions.filter((id) => id === 's2').length, 1, 'pending open is handled once')

  // ---- photos: pending photo -> composer draft attachment (never sent) -----
  const jpeg = Buffer.from([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10, 0x4a, 0x46, 0x49, 0x46, 0x00, 0x01, 0xff, 0xd9])
  const postBridge = (route, body) => originalFetch(`http://127.0.0.1:${bridgePort}${route}`, {
    method: 'POST',
    headers: { 'Content-Type': 'text/plain;charset=UTF-8' },
    body: JSON.stringify(body),
  })
  const pendingPhotosFor = async (sessionId) => (
    await (await originalFetch(`http://127.0.0.1:${bridgePort}/pending-photo?sessionId=${encodeURIComponent(sessionId)}`)).json()
  ).photos

  // 1) basic attach: host queues, client creates a File draft and appends it
  const photoA = path.join(inboxDir, 'snap_client_a.jpg')
  await fsp.writeFile(photoA, jpeg)
  let photoRes = await postBridge('/photo', { path: photoA })
  let photoBody = await photoRes.json()
  assert.equal(photoRes.status, 200)
  assert.equal(photoBody.ok, true)
  assert.equal(photoBody.queued, true)
  assert.equal(photoBody.sessionId, 's2')
  await waitFor(() => draftLedger.creates.length >= 1, 'client creates draft from pending photo', 5000)
  assert.equal(draftLedger.creates[0].sessionId, 's2')
  assert.equal(draftLedger.creates[0].uploadImages, true)
  assert.equal(draftLedger.creates[0].name, 'snap_client_a.jpg')
  assert.equal(draftLedger.creates[0].type, 'image/jpeg')
  assert.equal(draftLedger.creates[0].size, jpeg.length)
  assert.deepEqual(Buffer.from(await draftLedger.creates[0].file.arrayBuffer()), jpeg)
  assert.deepEqual(draftLedger.attached[0], { sessionId: 's2', ids: [draftLedger.creates[0].id] })
  await waitFor(async () => (await pendingPhotosFor('s2')).length === 0, 'photo-ack clears host queue for s2')
  await waitFor(() => daemonEvents.some((e) => e.type === 'dsh_photo' && e.path === photoA), 'daemon photo receipt')
  assert.equal(draftLedger.submits, 0, 'client never submits the draft')
  assert.deepEqual(draftIds.s2, [draftLedger.creates[0].id], 'draft attachment stays in the composer')

  // 2) ordering + dedupe: two photos arrive in order and append in order
  const jpegB = Buffer.concat([jpeg, Buffer.from([0x02])])
  const jpegC = Buffer.concat([jpeg, Buffer.from([0x03])])
  const photoB = path.join(inboxDir, 'snap_client_b.jpg')
  const photoC = path.join(inboxDir, 'snap_client_c.jpg')
  await fsp.writeFile(photoB, jpegB)
  await fsp.writeFile(photoC, jpegC)
  await postBridge('/photo', { path: photoB })
  await postBridge('/photo', { path: photoC })
  // duplicate notification of the same path must not queue a second copy
  await postBridge('/photo', { path: photoB })
  await waitFor(() => draftLedger.creates.length >= 3, 'two more drafts created', 6000)
  assert.deepEqual(
    draftLedger.creates.slice(1, 3).map((c) => c.name),
    ['snap_client_b.jpg', 'snap_client_c.jpg'],
    'attachments keep arrival order',
  )
  await waitFor(async () => (await pendingPhotosFor('s2')).length === 0, 'both photos acked')
  await sleep(1000)
  assert.equal(draftLedger.creates.length, 3, 'duplicate photo is not attached twice')
  assert.deepEqual(draftIds.s2, draftLedger.creates.map((c) => c.id))

  // 3) composer busy: queue waits, no draft created, then attaches when free
  composerPhase.s2 = 'sending'
  const jpegD = Buffer.concat([jpeg, Buffer.from([0x04])])
  const photoD = path.join(inboxDir, 'snap_client_d.jpg')
  await fsp.writeFile(photoD, jpegD)
  await postBridge('/photo', { path: photoD })
  await sleep(1500)
  assert.equal(draftLedger.creates.length, 3, 'no draft while composer is sending')
  assert.equal((await pendingPhotosFor('s2')).length, 1, 'photo stays queued while composer busy')
  composerPhase.s2 = 'plain'
  await waitFor(() => draftLedger.creates.length >= 4, 'queued photo attaches once composer is usable', 5000)
  assert.equal(draftLedger.creates[3].name, 'snap_client_d.jpg')
  await waitFor(async () => (await pendingPhotosFor('s2')).length === 0, 'busy photo acked after attach')
  assert.equal(draftLedger.submits, 0, 'still never submits')

  // 4) target session waiting: photo for s1 is not added to s2's draft
  const jpegE = Buffer.concat([jpeg, Buffer.from([0x05])])
  const photoE = path.join(inboxDir, 'snap_client_e.jpg')
  await fsp.writeFile(photoE, jpegE)
  await postBridge('/photo', { path: photoE, sessionId: 's1' })
  await sleep(1400)
  assert.ok(!draftLedger.creates.some((c) => c.name === 'snap_client_e.jpg'),
    'photo waits while the selected session is not its target')
  await postBridge('/open', { sessionId: 's1' })
  await waitFor(() => openedSessions.includes('s1'), 'client switches to s1')
  await waitFor(
    () => draftLedger.creates.some((c) => c.sessionId === 's1' && c.name === 'snap_client_e.jpg'),
    'queued photo attaches after switching to its target session',
    6000,
  )
  const createdE = draftLedger.creates.find((c) => c.name === 'snap_client_e.jpg')
  assert.equal(createdE.sessionId, 's1')
  assert.ok(draftLedger.attached.some((a) => a.sessionId === 's1' && a.ids.includes(createdE.id)))
  await waitFor(async () => (await pendingPhotosFor('s1')).length === 0, 's1 photo acked')
  assert.equal(draftLedger.submits, 0, 'never auto-sends')
  assert.deepEqual(draftIds.s2.length, 4, 's2 draft has its four photos')
  assert.deepEqual(draftIds.s1, [createdE.id], 's1 draft has only its own photo')

  // dispose: unsubscribes, removes listeners, and sends a final hidden report
  const beforeDispose = selectionPosts.length
  await clientDisposers[0]()
  await waitFor(() => selectionPosts.length > beforeDispose, 'final report on dispose')
  assert.equal(currentSubs.size, 0, 'current subscription removed')
  assert.equal(listSubs.size, 0, 'list subscription removed')
  assert.equal(windowTarget.count('focus'), 0)
  assert.equal(windowTarget.count('blur'), 0)
  assert.equal(windowTarget.count('pagehide'), 0)
  assert.equal(documentTarget.count('visibilitychange'), 0)
  const afterDispose = selectionPosts.length
  currentBinding = { key: 's1' }
  for (const fn of [...currentSubs]) fn()
  await sleep(120)
  assert.equal(selectionPosts.length, afterDispose, 'no reporting after dispose')

  // open polling stops after dispose
  const openedCountBeforeDisposePost = openedSessions.length
  await originalFetch(`http://127.0.0.1:${bridgePort}/open`, {
    method: 'POST',
    headers: { 'Content-Type': 'text/plain;charset=UTF-8' },
    body: JSON.stringify({ sessionId: 's1' }),
  })
  await sleep(1400)
  assert.equal(openedSessions.length, openedCountBeforeDisposePost, 'no open polling after dispose')

  globalThis.fetch = originalFetch
  globalThis.setInterval = originalSetInterval
  delete globalThis.window
  delete globalThis.document
  hostDisposers.forEach((d) => { try { d() } catch { /* ignore */ } })
  await daemon.close()
  rmSync(tempRoot, { recursive: true, force: true })
  console.log('client.test.mjs: ALL PASSED')
}

main().catch((error) => {
  console.error(error)
  process.exit(1)
})
