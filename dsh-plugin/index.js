/**
 * Terminal deck bridge — Host half.
 *
 * Bridges DSH session activity to the terminal-deck PC daemon
 * (http://127.0.0.1:8765/event) and accepts local calls from the Client half
 * (main-view session selection) and from the daemon (photo injection).
 *
 * It intentionally has no imports from @deepseek-ai/* packages: a profile
 * installed bundle only has Node builtins guaranteed to resolve.
 */
import { createServer, request as httpRequest } from 'node:http'
import { request as httpsRequest } from 'node:https'
import { promises as fsp } from 'node:fs'
import path from 'node:path'
import { createHash, randomUUID } from 'node:crypto'

export const name = 'terminal-deck-bridge'

const WAITING_TEXT = 'DSH 正在等待你的回应/确认'
const COMPLETED_TEXT = '对话请求已完成 · 点击查看'
const PHOTO_DEDUPE_MS = 10 * 60 * 1000
const PHOTO_TTL_MS = 24 * 60 * 60 * 1000
const PHOTO_QUEUE_LIMIT = 100
const OPEN_TTL_MS = 2 * 60 * 1000
const MAX_BODY_BYTES = 256 * 1024

const DEFAULT_CONFIG = {
  daemonUrl: 'http://127.0.0.1:8765/event',
  bridgeHost: '127.0.0.1',
  bridgePort: 8766,
  inboxDir: '',
  watchInbox: true,
  notifyWaiting: true,
  notifyCompleted: true,
  pollMs: 1500,
}

function normalizeConfig(raw) {
  const c = raw && typeof raw === 'object' ? raw : {}
  const port = Number(c.bridgePort)
  const pollMs = Number(c.pollMs)
  return {
    daemonUrl: typeof c.daemonUrl === 'string' && c.daemonUrl ? c.daemonUrl : DEFAULT_CONFIG.daemonUrl,
    bridgeHost: typeof c.bridgeHost === 'string' && c.bridgeHost ? c.bridgeHost : DEFAULT_CONFIG.bridgeHost,
    bridgePort: Number.isInteger(port) && port >= 0 && port <= 65535 ? port : DEFAULT_CONFIG.bridgePort,
    inboxDir: typeof c.inboxDir === 'string' && c.inboxDir ? c.inboxDir : DEFAULT_CONFIG.inboxDir,
    watchInbox: c.watchInbox !== false,
    notifyWaiting: c.notifyWaiting !== false,
    notifyCompleted: c.notifyCompleted !== false,
    pollMs: Number.isFinite(pollMs) && pollMs >= 200 ? pollMs : DEFAULT_CONFIG.pollMs,
  }
}

function messageOf(error) {
  if (error && typeof error === 'object') {
    if (typeof error.message === 'string' && error.message) return error.message
  }
  return String(error)
}

/** Fire-and-forget JSON POST. Never rejects; resolves true for a 2xx answer. */
function postJson(url, body, timeoutMs = 2000) {
  return new Promise((resolve) => {
    let done = false
    const finish = (ok) => {
      if (done) return
      done = true
      resolve(ok)
    }
    let parsed
    try {
      parsed = new URL(url)
    } catch {
      finish(false)
      return
    }
    const payload = Buffer.from(JSON.stringify(body), 'utf8')
    const secure = parsed.protocol === 'https:'
    const options = {
      protocol: parsed.protocol,
      hostname: parsed.hostname,
      port: parsed.port || (secure ? 443 : 80),
      path: (parsed.pathname || '/') + (parsed.search || ''),
      method: 'POST',
      headers: {
        'Content-Type': 'application/json; charset=utf-8',
        'Content-Length': payload.length,
      },
      timeout: timeoutMs,
    }
    let req
    try {
      req = (secure ? httpsRequest : httpRequest)(options, (res) => {
        res.resume()
        res.on('end', () => finish(res.statusCode >= 200 && res.statusCode < 300))
        res.on('error', () => finish(false))
      })
    } catch {
      finish(false)
      return
    }
    req.on('timeout', () => {
      try { req.destroy() } catch { /* ignore */ }
      finish(false)
    })
    req.on('error', () => finish(false))
    try {
      req.end(payload)
    } catch {
      finish(false)
    }
  })
}

function sniffImageType(data) {
  if (!data || data.length < 4) return null
  if (data[0] === 0xff && data[1] === 0xd8 && data[2] === 0xff) return 'image/jpeg'
  if (data[0] === 0x89 && data[1] === 0x50 && data[2] === 0x4e && data[3] === 0x47
    && data.length >= 8 && data[4] === 0x0d && data[5] === 0x0a && data[6] === 0x1a && data[7] === 0x0a) {
    return 'image/png'
  }
  if (data.length >= 6) {
    const sig = data.subarray(0, 6).toString('latin1')
    if (sig === 'GIF87a' || sig === 'GIF89a') return 'image/gif'
  }
  if (data.length >= 12
    && data.subarray(0, 4).toString('latin1') === 'RIFF'
    && data.subarray(8, 12).toString('latin1') === 'WEBP') {
    return 'image/webp'
  }
  return null
}

function isInsideDir(dir, target) {
  try {
    if (!dir || !String(dir).trim()) return false
    const root = path.resolve(dir)
    const rel = path.relative(root, target)
    return rel !== '' && !rel.startsWith('..') && !path.isAbsolute(rel)
  } catch {
    return false
  }
}

function readBody(req, limit) {
  return new Promise((resolve, reject) => {
    let size = 0
    const chunks = []
    req.on('data', (chunk) => {
      size += chunk.length
      if (size > limit) {
        reject(new Error('request body too large'))
        try { req.destroy() } catch { /* ignore */ }
        return
      }
      chunks.push(chunk)
    })
    req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')))
    req.on('error', reject)
  })
}

function sendJson(res, status, obj) {
  try {
    const text = JSON.stringify(obj)
    res.writeHead(status, {
      'Content-Type': 'application/json; charset=utf-8',
      'Content-Length': Buffer.byteLength(text),
      'Access-Control-Allow-Origin': '*',
      'Cache-Control': 'no-store',
    })
    res.end(text)
  } catch {
    try { res.end() } catch { /* ignore */ }
  }
}

/**
 * Install the bridge: DSH event listeners, inbox watcher, and a loopback HTTP
 * server. Every resource is owned by this plugin's ctx.
 *
 * @param {import('@deepseek-ai/cordis').Context} ctx - plugin context
 * @param {object} [rawConfig] - row config
 */
export function apply(ctx, rawConfig) {
  const cfg = normalizeConfig(rawConfig)

  const state = {
    current: { sessionId: null, title: '', focused: false, visible: false, updatedAt: 0 },
    clients: new Map(), // clientId -> { sessionId, title, focused, visible, updatedAt }
    waitStates: new Map(), // sessionId -> { count, notified }
    completedTurns: new Map(), // sessionId -> last notified turn
    photos: [], // pending draft photos in arrival order: { id, path, name, mediaType, bytes, hash, targetSessionId, requestedAt }
    photoByPath: new Map(), // absolute path -> { id, at } (dedupe, kept after delivery)
    photoByHash: new Map(), // sha256 -> { id, at } (content dedupe)
    photoInflight: new Map(), // absolute path -> Promise<result>
    seenInbox: new Set(),
    inboxSizes: new Map(), // absolute path -> last observed size (stable-read check)
    failBackoff: new Map(), // absolute path -> { attempts, nextAt }
    pendingOpen: null, // { id, sessionId, requestedAt }
    counters: { notifications: 0, resolves: 0, photos: 0, photoAttachments: 0, opens: 0 },
    lastDaemon: { at: 0, ok: null },
    lastError: null,
    listeningPort: null,
  }

  const getService = (serviceName) => {
    try { return typeof ctx.get === 'function' ? ctx.get(serviceName) : undefined } catch { return undefined }
  }

  const getSession = (id) => {
    const store = getService('sessions')
    if (!store || typeof store.get !== 'function') return undefined
    try { return store.get(id) } catch { return undefined }
  }

  /** Subagent sessions are internal: their turns and waits never notify the phone. */
  const isOrdinary = (session) => {
    if (!session || !session.header) return true
    const header = session.header
    if (header.origin === 'subagent') return false
    if (typeof header.delegationDepth === 'number' && header.delegationDepth > 0) return false
    return true
  }

  const isViewing = (sessionId) => sessionId !== null
    && state.current.sessionId === sessionId
    && state.current.focused
    && state.current.visible

  const titleFor = (session, id) => {
    const sid = id || (session && session.id) || null
    let title = ''
    if (!session && sid) {
      const live = getSession(sid)
      if (live) return titleFor(live, sid)
    }
    if (session) {
      const titleService = getService('sessionTitle')
      if (titleService && typeof titleService.get === 'function') {
        try {
          const snapshot = titleService.get(session)
          if (snapshot && typeof snapshot.title === 'string') title = snapshot.title
        } catch { /* ignore */ }
      }
      if (!title && session.header && typeof session.header.cwd === 'string' && session.header.cwd) {
        title = path.basename(session.header.cwd)
      }
    }
    if (!title && sid && state.current.sessionId === sid && state.current.title) title = state.current.title
    return title || sid || ''
  }

  const sendToDaemon = (payload) => {
    void postJson(cfg.daemonUrl, payload).then((ok) => {
      state.lastDaemon = { at: Date.now(), ok }
    }).catch(() => { /* postJson never rejects; keep the effect chain quiet */ })
  }

  const sendNotification = (kind, session, id) => {
    if (kind === 'waiting' && !cfg.notifyWaiting) return
    if (kind === 'completed' && !cfg.notifyCompleted) return
    const sid = id || (session && session.id)
    if (!sid) return
    const payload = {
      type: 'dsh',
      event: kind,
      sessionId: sid,
      sessionTitle: titleFor(session, sid),
      text: kind === 'waiting' ? WAITING_TEXT : COMPLETED_TEXT,
    }
    state.counters.notifications += 1
    sendToDaemon(payload)
  }

  // ---- waiting (approval / user questions) -------------------------------

  const beginWait = (sessionId) => {
    if (!sessionId) return
    const session = getSession(sessionId)
    if (session && !isOrdinary(session)) return
    let wait = state.waitStates.get(sessionId)
    if (!wait) {
      wait = { count: 0, notified: false }
      state.waitStates.set(sessionId, wait)
    }
    wait.count += 1
    if (!wait.notified && !isViewing(sessionId)) {
      wait.notified = true
      sendNotification('waiting', session, sessionId)
    }
  }

  const endWait = (sessionId) => {
    if (!sessionId) return
    const wait = state.waitStates.get(sessionId)
    if (!wait) return
    wait.count -= 1
    if (wait.count <= 0) state.waitStates.delete(sessionId)
  }

  /**
   * Wrap a waterfall listener so the pass-through result is preserved exactly
   * and the wait bookkeeping settles on both success and failure.
   */
  const waitListener = (sessionIdOf) => function (payload, next) {
    let sessionId = null
    try { sessionId = sessionIdOf(payload) } catch { sessionId = null }
    try { beginWait(sessionId) } catch { /* never break the waterfall */ }
    let result
    try {
      result = next()
    } catch (error) {
      try { endWait(sessionId) } catch { /* ignore */ }
      throw error
    }
    if (result && typeof result.then === 'function') {
      return result.then(
        (value) => { try { endWait(sessionId) } catch { /* ignore */ } return value },
        (error) => { try { endWait(sessionId) } catch { /* ignore */ } throw error },
      )
    }
    try { endWait(sessionId) } catch { /* ignore */ }
    return result
  }

  ctx.on('approval/request', waitListener((req) => (req && req.agent ? req.agent.id : null)))
  ctx.on('user-questions/request', waitListener((req) => (req && req.agent ? req.agent.id : null)))

  // ---- turn completion ----------------------------------------------------

  ctx.on('session/event', (session, event) => {
    try {
      if (!event || event.type !== 'turn/end') return
      if (!session || !session.id) return
      if (!isOrdinary(session)) return
      const data = event.data || {}
      const reason = data.reason || {}
      if (reason.kind !== 'completed') return
      const turn = data.turn
      if (state.completedTurns.get(session.id) === turn) return
      state.completedTurns.set(session.id, turn)
      if (isViewing(session.id)) return
      sendNotification('completed', session, session.id)
    } catch (error) {
      state.lastError = messageOf(error)
    }
  })

  // ---- Client selection reports ------------------------------------------

  const handleSelection = (body) => {
    const rawId = body && body.sessionId
    const id = typeof rawId === 'string' && rawId.trim() ? rawId.trim() : null
    const focused = !!(body && body.focused === true)
    const visible = !!(body && body.visible === true)
    const clientId = body && typeof body.clientId === 'string' && body.clientId.trim()
      ? body.clientId.trim().slice(0, 80)
      : 'default'
    const now = Date.now()
    state.clients.set(clientId, {
      sessionId: id,
      title: id && body && typeof body.title === 'string' ? body.title : '',
      focused,
      visible,
      updatedAt: now,
    })
    // Drop clients that stopped reporting, then pick the best view: focused+visible
    // beats visible beats hidden; ties go to the most recent report. A background
    // tab (hidden/unfocused) therefore can no longer steal the target from the
    // window the user is actually looking at.
    for (const [cid, c] of state.clients) {
      if (now - c.updatedAt > 30000) state.clients.delete(cid)
    }
    let best = null
    let bestRank = -1
    for (const c of state.clients.values()) {
      const rank = (c.focused && c.visible) ? 3 : (c.visible ? 2 : (c.focused ? 1 : 0))
      if (rank > bestRank || (rank === bestRank && (!best || c.updatedAt > best.updatedAt))) {
        best = c
        bestRank = rank
      }
    }
    const prev = state.current
    const nextId = best ? best.sessionId : null
    const nextFocused = best ? best.focused : false
    const nextVisible = best ? best.visible : false
    const wasViewingSame = prev.sessionId === nextId && nextId !== null && prev.focused && prev.visible
    const isViewingNow = nextId !== null && nextFocused && nextVisible
    const changed = nextId !== prev.sessionId
    state.current = {
      sessionId: nextId,
      title: best && best.title ? best.title : (changed ? '' : prev.title),
      focused: nextFocused,
      visible: nextVisible,
      updatedAt: best ? best.updatedAt : now,
    }
    if (nextId !== null && (changed || (!wasViewingSame && isViewingNow))) {
      state.counters.resolves += 1
      sendToDaemon({ type: 'dsh_resolve', sessionId: nextId })
    }
    return state.current
  }

  // ---- "show this session" requests from the daemon ----------------------
  // The Host queues the request; the Client half polls /pending-open and
  // switches the DSH main view with ctx.uiWorkspace.openSession(sessionId).

  const activePendingOpen = () => {
    const pending = state.pendingOpen
    if (!pending) return null
    if (Date.now() - pending.requestedAt > OPEN_TTL_MS) {
      state.pendingOpen = null
      return null
    }
    return pending
  }

  const requestOpen = (rawSessionId) => {
    const sessionId = typeof rawSessionId === 'string' ? rawSessionId.trim() : ''
    if (!sessionId) return null
    const pending = { id: randomUUID(), sessionId, requestedAt: Date.now() }
    state.pendingOpen = pending
    state.counters.opens += 1
    return pending
  }

  const acknowledgeOpen = (id) => {
    const pending = state.pendingOpen
    if (!pending || typeof id !== 'string' || pending.id !== id) return false
    state.pendingOpen = null
    return true
  }

  // ---- photos: queue for the Client composer draft (never auto-sent) ------

  const prunePhotos = () => {
    if (state.photos.length === 0) return
    const now = Date.now()
    state.photos = state.photos.filter((photo) => now - photo.requestedAt <= PHOTO_TTL_MS)
    while (state.photos.length > PHOTO_QUEUE_LIMIT) state.photos.shift()
  }

  const ingestPhotoInner = async (absPath, opts) => {
    prunePhotos()
    if (!isInsideDir(cfg.inboxDir, absPath)) {
      return { ok: false, status: 403, error: `photo path is outside inboxDir (${cfg.inboxDir})` }
    }
    const now = Date.now()
    const knownPath = state.photoByPath.get(absPath)
    if (knownPath && !opts.force && now - knownPath.at < PHOTO_DEDUPE_MS) {
      const pending = state.photos.find((photo) => photo.id === knownPath.id)
      return {
        ok: true,
        already: true,
        queued: !!pending,
        id: knownPath.id,
        sessionId: pending ? pending.targetSessionId : null,
      }
    }
    let bytes
    try {
      bytes = await fsp.readFile(absPath)
    } catch (error) {
      const code = error && error.code
      return { ok: false, status: code === 'ENOENT' ? 404 : 500, error: `cannot read photo: ${messageOf(error)}` }
    }
    const mediaType = sniffImageType(bytes)
    if (!mediaType) {
      return { ok: false, status: 415, error: 'unsupported image type (expected jpeg/png/gif/webp)' }
    }
    const hash = createHash('sha256').update(bytes).digest('hex')
    const knownHash = state.photoByHash.get(hash)
    if (knownHash && !opts.force && now - knownHash.at < PHOTO_DEDUPE_MS) {
      const pending = state.photos.find((photo) => photo.id === knownHash.id)
      return {
        ok: true,
        already: true,
        queued: !!pending,
        id: knownHash.id,
        sessionId: pending ? pending.targetSessionId : null,
      }
    }
    if (opts.force) {
      state.photos = state.photos.filter((photo) => photo.path !== absPath && photo.hash !== hash)
    }
    // The target is the session that was current when the photo arrived (or
    // body.sessionId); a null target is claimed by the first Client to poll.
    const targetSessionId = typeof opts.sessionId === 'string' && opts.sessionId.trim()
      ? opts.sessionId.trim()
      : (state.current.sessionId || null)
    const photo = {
      id: randomUUID(),
      path: absPath,
      name: path.basename(absPath),
      mediaType,
      bytes: bytes.length,
      hash,
      targetSessionId,
      requestedAt: now,
    }
    state.photos.push(photo)
    state.photoByPath.set(absPath, { id: photo.id, at: now })
    state.photoByHash.set(hash, { id: photo.id, at: now })
    state.counters.photos += 1
    return {
      ok: true,
      queued: true,
      id: photo.id,
      sessionId: photo.targetSessionId,
      mediaType,
      bytes: bytes.length,
    }
  }

  const ingestPhoto = (photoPath, opts) => {
    let absPath
    try {
      absPath = path.resolve(String(photoPath))
    } catch (error) {
      return Promise.resolve({ ok: false, status: 400, error: messageOf(error) })
    }
    const options = opts && typeof opts === 'object' ? opts : {}
    const running = state.photoInflight.get(absPath)
    if (running) return running
    const promise = ingestPhotoInner(absPath, options).finally(() => {
      if (state.photoInflight.get(absPath) === promise) state.photoInflight.delete(absPath)
    })
    state.photoInflight.set(absPath, promise)
    return promise
  }

  const listPendingPhotos = (sessionId) => {
    prunePhotos()
    if (!sessionId) return []
    for (const photo of state.photos) {
      if (photo.targetSessionId === null) photo.targetSessionId = sessionId
    }
    return state.photos.filter((photo) => photo.targetSessionId === sessionId)
  }

  const acknowledgePhoto = (body) => {
    const id = body && typeof body.id === 'string' ? body.id : ''
    const index = state.photos.findIndex((photo) => photo.id === id)
    if (index < 0) return { acknowledged: false }
    const [photo] = state.photos.splice(index, 1)
    if (!(body && body.failed === true)) {
      state.counters.photoAttachments += 1
      sendToDaemon({ type: 'dsh_photo', path: photo.path })
    }
    return { acknowledged: true, id: photo.id, sessionId: photo.targetSessionId }
  }

  const scanInbox = async (initial) => {
    if (!cfg.inboxDir) return
    let entries
    try {
      entries = await fsp.readdir(cfg.inboxDir, { withFileTypes: true })
    } catch {
      return
    }
    for (const entry of entries) {
      if (!entry.isFile()) continue
      if (!/^snap_.*\.(?:jpe?g|png|webp|gif)$/i.test(entry.name)) continue
      const full = path.resolve(cfg.inboxDir, entry.name)
      if (initial) {
        state.seenInbox.add(full)
        continue
      }
      if (state.seenInbox.has(full) || state.photoByPath.has(full)) {
        state.seenInbox.add(full)
        continue
      }
      const backoff = state.failBackoff.get(full)
      if (backoff && backoff.attempts >= 5) {
        state.seenInbox.add(full)
        state.failBackoff.delete(full)
        continue
      }
      if (backoff && Date.now() < backoff.nextAt) continue
      // Wait until the size is stable across two polls so a partially written
      // upload is not ingested; the file's mtime is not available on every fs.
      let stat
      try {
        stat = await fsp.stat(full)
      } catch {
        continue
      }
      if (stat.size <= 0) continue
      const previousSize = state.inboxSizes.get(full)
      if (previousSize === undefined || previousSize !== stat.size) {
        state.inboxSizes.set(full, stat.size)
        continue
      }
      const result = await ingestPhoto(full, {})
      if (result.ok) {
        state.seenInbox.add(full)
        state.failBackoff.delete(full)
        state.inboxSizes.delete(full)
      } else {
        const attempts = (backoff ? backoff.attempts : 0) + 1
        const delays = [10000, 30000, 60000, 120000]
        state.failBackoff.set(full, {
          attempts,
          nextAt: Date.now() + delays[Math.min(attempts - 1, delays.length - 1)],
        })
      }
    }
  }

  // ---- local loopback HTTP bridge (port 8766 default) ---------------------

  const handleHttp = async (req, res) => {
    try {
      if (req.method === 'OPTIONS') {
        res.writeHead(204, {
          'Access-Control-Allow-Origin': '*',
          'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
          'Access-Control-Allow-Headers': 'Content-Type',
          'Access-Control-Max-Age': '600',
        })
        res.end()
        return
      }
      const url = new URL(req.url || '/', 'http://127.0.0.1')
      if (req.method === 'GET' && url.pathname === '/status') {
        const pending = activePendingOpen()
        sendJson(res, 200, {
          ok: true,
          version: '1.1.0',
          daemonUrl: cfg.daemonUrl,
          bridgePort: state.listeningPort ?? cfg.bridgePort,
          inboxDir: cfg.inboxDir,
          watchInbox: cfg.watchInbox,
          currentSessionId: state.current.sessionId,
          viewing: isViewing(state.current.sessionId),
          pendingOpen: pending ? { id: pending.id, sessionId: pending.sessionId } : null,
          pendingPhotos: state.photos.map((photo) => ({
            id: photo.id,
            sessionId: photo.targetSessionId,
            name: photo.name,
            requestedAt: photo.requestedAt,
          })),
          counters: state.counters,
          lastDaemon: state.lastDaemon,
          lastError: state.lastError,
        })
        return
      }
      if (req.method === 'GET' && url.pathname === '/pending-photo') {
        const rawSessionId = url.searchParams.get('sessionId')
        const sessionId = typeof rawSessionId === 'string' && rawSessionId.trim() ? rawSessionId.trim() : null
        const photos = listPendingPhotos(sessionId).map((photo) => ({
          id: photo.id,
          name: photo.name,
          mediaType: photo.mediaType,
          bytes: photo.bytes,
          targetSessionId: photo.targetSessionId,
          requestedAt: photo.requestedAt,
          url: `/photo-file?id=${encodeURIComponent(photo.id)}`,
        }))
        sendJson(res, 200, { ok: true, sessionId, photos })
        return
      }
      if (req.method === 'GET' && url.pathname === '/photo-file') {
        const id = url.searchParams.get('id') || ''
        const photo = state.photos.find((candidate) => candidate.id === id)
        if (!photo) {
          sendJson(res, 404, { ok: false, error: 'photo not found' })
          return
        }
        let bytes
        try {
          bytes = await fsp.readFile(photo.path)
        } catch (error) {
          sendJson(res, 404, { ok: false, error: `cannot read photo: ${messageOf(error)}` })
          return
        }
        try {
          res.writeHead(200, {
            'Content-Type': photo.mediaType,
            'Content-Length': bytes.length,
            'Access-Control-Allow-Origin': '*',
            'Cache-Control': 'no-store',
          })
          res.end(bytes)
        } catch {
          try { res.end() } catch { /* ignore */ }
        }
        return
      }
      if (req.method === 'POST' && url.pathname === '/photo-ack') {
        const raw = await readBody(req, MAX_BODY_BYTES)
        let body
        try {
          body = JSON.parse(raw || '{}')
        } catch {
          sendJson(res, 400, { ok: false, error: 'invalid json' })
          return
        }
        sendJson(res, 200, { ok: true, ...acknowledgePhoto(body) })
        return
      }
      if (req.method === 'POST' && url.pathname === '/photo-clear') {
        // 维护用：清空排队中的照片（例如旧版本把目标会话记错后遗留的队列）
        const cleared = state.photos.length
        state.photos = []
        state.photoByPath.clear()
        state.photoByHash.clear()
        sendJson(res, 200, { ok: true, cleared })
        return
      }
      if (req.method === 'GET' && url.pathname === '/pending-open') {
        const pending = activePendingOpen()
        sendJson(res, 200, {
          ok: true,
          open: pending
            ? { id: pending.id, sessionId: pending.sessionId, requestedAt: pending.requestedAt }
            : null,
        })
        return
      }
      if (req.method === 'POST' && url.pathname === '/open') {
        const raw = await readBody(req, MAX_BODY_BYTES)
        let body
        try {
          body = JSON.parse(raw || '{}')
        } catch {
          sendJson(res, 400, { ok: false, error: 'invalid json' })
          return
        }
        const pending = requestOpen(body && body.sessionId)
        if (!pending) {
          sendJson(res, 400, { ok: false, error: 'sessionId is required' })
          return
        }
        sendJson(res, 200, { ok: true, id: pending.id, sessionId: pending.sessionId })
        return
      }
      if (req.method === 'POST' && url.pathname === '/open-ack') {
        const raw = await readBody(req, MAX_BODY_BYTES)
        let body
        try {
          body = JSON.parse(raw || '{}')
        } catch {
          sendJson(res, 400, { ok: false, error: 'invalid json' })
          return
        }
        sendJson(res, 200, { ok: true, acknowledged: acknowledgeOpen(body && body.id) })
        return
      }
      if (req.method === 'POST' && url.pathname === '/selection') {
        const raw = await readBody(req, MAX_BODY_BYTES)
        let body
        try {
          body = JSON.parse(raw || '{}')
        } catch {
          sendJson(res, 400, { ok: false, error: 'invalid json' })
          return
        }
        const current = handleSelection(body)
        sendJson(res, 200, { ok: true, sessionId: current.sessionId })
        return
      }
      if (req.method === 'POST' && url.pathname === '/photo') {
        const raw = await readBody(req, MAX_BODY_BYTES)
        let body
        try {
          body = JSON.parse(raw || '{}')
        } catch {
          sendJson(res, 400, { ok: false, error: 'invalid json' })
          return
        }
        if (!body || typeof body.path !== 'string' || !body.path.trim()) {
          sendJson(res, 400, { ok: false, error: 'path is required' })
          return
        }
        const result = await ingestPhoto(body.path, {
          sessionId: typeof body.sessionId === 'string' ? body.sessionId : undefined,
          force: body.force === true,
        }).catch((error) => ({ ok: false, status: 500, error: messageOf(error) }))
        sendJson(res, result.ok ? 200 : (result.status || 500), result)
        return
      }
      sendJson(res, 404, { ok: false, error: 'not found' })
    } catch (error) {
      sendJson(res, 500, { ok: false, error: messageOf(error) })
    }
  }

  ctx.effect(() => {
    let server
    try {
      server = createServer((req, res) => { void handleHttp(req, res) })
    } catch (error) {
      state.lastError = `bridge server: ${messageOf(error)}`
      return () => {}
    }
    server.on('error', (error) => {
      state.lastError = `bridge server: ${messageOf(error)}`
      try { console.warn(`[terminal-deck-bridge] bridge server error: ${messageOf(error)}`) } catch { /* ignore */ }
    })
    server.listen(cfg.bridgePort, cfg.bridgeHost, () => {
      try {
        const address = server.address()
        state.listeningPort = address && typeof address === 'object' ? address.port : cfg.bridgePort
      } catch { /* ignore */ }
    })

    let pollTimer = null
    if (cfg.watchInbox) {
      void scanInbox(true)
      pollTimer = setInterval(() => { void scanInbox(false) }, cfg.pollMs)
      if (pollTimer && typeof pollTimer.unref === 'function') pollTimer.unref()
    }

    return () => {
      try { if (pollTimer) clearInterval(pollTimer) } catch { /* ignore */ }
      try { server.close() } catch { /* ignore */ }
      try { if (typeof server.closeAllConnections === 'function') server.closeAllConnections() } catch { /* ignore */ }
      state.listeningPort = null
    }
  }, 'terminal-deck-bridge: local bridge server')
}
