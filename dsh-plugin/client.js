/**
 * Terminal deck bridge — Client half.
 *
 * Reports the main-view session selection and window focus/visibility to the
 * Host half's loopback bridge (127.0.0.1:8766 by default), so the Host can
 * send dsh_resolve to the daemon when the user opens/selects a session and
 * avoid notifying for the session being viewed.
 *
 * Also polls the bridge for "show this session" requests coming from the
 * daemon (phone notification click) and switches the DSH main view through
 * ctx.uiWorkspace.openSession(sessionId).
 *
 * Pending photos from the terminal panel are turned into browser File objects
 * and appended to the current session's composer draft attachments through the
 * conversation controller's public draft APIs (createDrafts + SessionInput.
 * addAttachments). They are never sent automatically: the user presses Send.
 *
 * No React, no slots: this is a background reporter only.
 */
window.__ModuleLoader__.load({
  id: '@local/dsh-terminal-deck-bridge',
  factory() {
    const DEFAULT_PORT = 8766
    const BRIDGE_HOST = '127.0.0.1'
    const HEARTBEAT_MS = 15000
    const CLIENT_ID = 'c-' + Math.random().toString(36).slice(2, 10) + Date.now().toString(36)

    function bridgeOrigin() {
      let port = DEFAULT_PORT
      try {
        if (typeof window !== 'undefined' && window.__TERMINAL_DECK_BRIDGE_PORT__) {
          const override = Number(window.__TERMINAL_DECK_BRIDGE_PORT__)
          if (Number.isInteger(override) && override > 0 && override <= 65535) port = override
        }
      } catch { /* ignore */ }
      return `http://${BRIDGE_HOST}:${port}`
    }

    return {
      inject: ['sessions', 'uiSession', 'uiWorkspace', 'conversation'],
      apply(ctx) {
        ctx.effect(() => {
          const currentSource = ctx.uiSession && ctx.uiSession.adapter
            ? ctx.uiSession.adapter.current
            : undefined
          const sessionsList = ctx.sessions ? ctx.sessions.list : undefined
          let disposed = false
          let lastSignature = ''
          let lastSessionId = null
          let lastPostedAt = 0
          let openRequestInFlight = false
          let lastHandledOpenId = null
          let photosInFlight = false
          const handledPhotoIds = new Set()
          const photoFailures = new Map()

          function currentId() {
            // 1) Authoritative: the Workspace main-view selection store (set by
            //    uiWorkspace.openSession/replaceMain and persisted as dsh.sessions.current).
            //    ctx.uiSession.adapter.current can lag when more than one session still
            //    has a stale mainView retention, which made photos target an old session.
            try {
              const ws = ctx.uiWorkspace
              const sel = ws && ws.selection
              if (sel && typeof sel.getSnapshot === 'function') {
                const snap = sel.getSnapshot()
                if (snap && typeof snap.sessionId === 'string' && snap.sessionId) return snap.sessionId
              }
            } catch { /* ignore */ }
            // 2) uiSession main binding
            try {
              const binding = currentSource ? currentSource.getSnapshot() : undefined
              if (binding && typeof binding.key === 'string' && binding.key) return binding.key
            } catch { /* ignore */ }
            // 3) Fallback: first session retained by mainView
            try {
              const list = sessionsList ? sessionsList.getSnapshot() : undefined
              const ids = list && Array.isArray(list.ids) ? list.ids : []
              for (const id of ids) {
                const info = ctx.sessions.retainInfo(id).getSnapshot()
                if (info && info.retainedBy && (info.retainedBy.mainView || 0) > 0) return id
              }
            } catch { /* ignore */ }
            return null
          }

          function titleOf(id) {
            try {
              const list = sessionsList ? sessionsList.getSnapshot() : undefined
              const row = list && list.byId ? list.byId[id] : undefined
              if (row && typeof row.displayTitle === 'string') return row.displayTitle
            } catch { /* ignore */ }
            return undefined
          }

          function focusedNow() {
            try {
              if (typeof document === 'undefined' || typeof document.hasFocus !== 'function') return true
              return document.hasFocus()
            } catch {
              return true
            }
          }

          function visibleNow() {
            try {
              if (typeof document === 'undefined' || document.visibilityState === undefined) return true
              return document.visibilityState === 'visible'
            } catch {
              return true
            }
          }

          function send(sessionId, focused, visible) {
            const id = sessionId || null
            const payload = JSON.stringify({
              clientId: CLIENT_ID,
              sessionId: id,
              title: id ? titleOf(id) : undefined,
              focused,
              visible,
            })
            try {
              const result = fetch(`${bridgeOrigin()}/selection`, {
                method: 'POST',
                headers: { 'Content-Type': 'text/plain;charset=UTF-8' },
                body: payload,
                keepalive: true,
              })
              if (result && typeof result.catch === 'function') result.catch(() => {})
            } catch { /* daemon-side bridge absent: stay quiet */ }
          }

          function report(force) {
            if (disposed) return
            const id = currentId()
            const focused = !!focusedNow()
            const visible = !!visibleNow()
            const signature = `${id || ''}|${focused ? 1 : 0}|${visible ? 1 : 0}`
            const now = Date.now()
            if (!force && signature === lastSignature && now - lastPostedAt < HEARTBEAT_MS) return
            lastSignature = signature
            lastSessionId = id
            lastPostedAt = now
            send(id, focused, visible)
          }

          async function pollPendingOpen() {
            if (disposed || openRequestInFlight) return
            openRequestInFlight = true
            try {
              const response = await fetch(`${bridgeOrigin()}/pending-open`, { cache: 'no-store' })
              if (!response || !response.ok) return
              const body = await response.json()
              if (disposed) return
              const open = body && body.open
              if (!open || typeof open.id !== 'string' || typeof open.sessionId !== 'string') return
              if (open.id === lastHandledOpenId) return
              const workspace = ctx.uiWorkspace
              if (!workspace || typeof workspace.openSession !== 'function') return
              workspace.openSession(open.sessionId)
              lastHandledOpenId = open.id
              try {
                const ack = fetch(`${bridgeOrigin()}/open-ack`, {
                  method: 'POST',
                  headers: { 'Content-Type': 'text/plain;charset=UTF-8' },
                  body: JSON.stringify({ id: open.id }),
                  keepalive: true,
                })
                if (ack && typeof ack.catch === 'function') ack.catch(() => {})
              } catch { /* ignore */ }
            } catch { /* bridge absent or bad response: stay quiet */ } finally {
              openRequestInFlight = false
            }
          }

          function conversationService() {
            try {
              if (typeof ctx.get === 'function') {
                const service = ctx.get('conversation')
                if (service) return service
              }
            } catch { /* ignore */ }
            try { return ctx.conversation } catch { return undefined }
          }

          function ackPhoto(id, failed) {
            try {
              const result = fetch(`${bridgeOrigin()}/photo-ack`, {
                method: 'POST',
                headers: { 'Content-Type': 'text/plain;charset=UTF-8' },
                body: JSON.stringify({ id, failed: failed === true }),
                keepalive: true,
              })
              if (result && typeof result.catch === 'function') result.catch(() => {})
            } catch { /* ignore */ }
          }

          /**
           * Append one pending photo to the current session's composer draft.
           * Returns false when the composer is transiently unavailable so the
           * caller stops and preserves arrival order for the next poll.
           */
          async function attachPhotoToDraft(sessionId, photo) {
            if (handledPhotoIds.has(photo.id)) {
              ackPhoto(photo.id, false)
              return true
            }
            if (currentId() !== sessionId) return false
            let binding
            try {
              binding = ctx.sessions && typeof ctx.sessions.binding === 'function'
                ? ctx.sessions.binding(sessionId)
                : undefined
            } catch { binding = undefined }
            if (!binding) return false
            const conversation = conversationService()
            if (!conversation || typeof conversation.createDrafts !== 'function'
              || !conversation.input || typeof conversation.input.for !== 'function') return false
            let input
            try {
              input = conversation.input.for(binding.ctx)
            } catch {
              return false
            }
            if (!input || typeof input.addAttachments !== 'function') return false
            let phase = 'plain'
            try {
              const snapshot = input.state && typeof input.state.getSnapshot === 'function'
                ? input.state.getSnapshot()
                : undefined
              if (snapshot && typeof snapshot.phase === 'string') phase = snapshot.phase
            } catch { /* ignore */ }
            // Busy admission phases (adjudicating / submitting / sending) refuse
            // attachment changes; keep the photo queued until the composer is free.
            if (phase === 'adjudicating' || phase === 'submitting' || phase === 'sending') return false
            let response
            try {
              response = await fetch(`${bridgeOrigin()}${photo.url}`, { cache: 'no-store' })
            } catch {
              return false
            }
            if (!response || !response.ok) return false
            let blob
            try {
              blob = await response.blob()
            } catch {
              return false
            }
            if (disposed || currentId() !== sessionId) return false
            const type = typeof photo.mediaType === 'string' && photo.mediaType
              ? photo.mediaType
              : (blob.type || 'image/jpeg')
            let file
            try {
              file = new File([blob], typeof photo.name === 'string' && photo.name ? photo.name : 'snap.jpg', { type })
            } catch {
              return false
            }
            let sessionSnapshot
            try {
              sessionSnapshot = binding.session && typeof binding.session.getSnapshot === 'function'
                ? binding.session.getSnapshot()
                : undefined
            } catch { sessionSnapshot = undefined }
            const ordinary = sessionSnapshot ? sessionSnapshot.subagent === null : true
            let drafts
            try {
              drafts = conversation.createDrafts(sessionId, [file], ordinary)
            } catch {
              const attempts = (photoFailures.get(photo.id) || 0) + 1
              photoFailures.set(photo.id, attempts)
              if (attempts >= 3) {
                try {
                  if (typeof input.notify === 'function') input.notify('error', '终端面板照片未能加入输入框')
                } catch { /* ignore */ }
                handledPhotoIds.add(photo.id)
                ackPhoto(photo.id, true)
                return true
              }
              return false
            }
            if (!drafts || drafts.length === 0) return false
            const ids = drafts.map((draft) => draft && draft.id).filter(Boolean)
            let accepted = false
            try {
              accepted = input.addAttachments(ids)
            } catch {
              accepted = false
            }
            if (!accepted) {
              try {
                if (typeof conversation.releaseDraftAttachments === 'function') {
                  conversation.releaseDraftAttachments(drafts)
                }
              } catch { /* ignore */ }
              return false
            }
            handledPhotoIds.add(photo.id)
            photoFailures.delete(photo.id)
            ackPhoto(photo.id, false)
            return true
          }

          async function pollPendingPhotos() {
            if (disposed || photosInFlight) return
            const sessionId = currentId()
            if (!sessionId) return
            photosInFlight = true
            try {
              const response = await fetch(
                `${bridgeOrigin()}/pending-photo?sessionId=${encodeURIComponent(sessionId)}`,
                { cache: 'no-store' },
              )
              if (!response || !response.ok) return
              const body = await response.json()
              if (disposed) return
              const photos = body && Array.isArray(body.photos) ? body.photos : []
              for (const photo of photos) {
                if (disposed) break
                if (!photo || typeof photo.id !== 'string' || typeof photo.url !== 'string') continue
                if (currentId() !== sessionId) break
                const done = await attachPhotoToDraft(sessionId, photo)
                if (!done) break
              }
            } catch { /* bridge absent or bad response: stay quiet */ } finally {
              photosInFlight = false
            }
          }

          const disposers = []
          if (currentSource && typeof currentSource.subscribe === 'function') {
            try {
              const off = currentSource.subscribe(() => report(false))
              if (typeof off === 'function') disposers.push(off)
            } catch { /* ignore */ }
          }
          if (sessionsList && typeof sessionsList.subscribe === 'function') {
            try {
              const off = sessionsList.subscribe(() => report(false))
              if (typeof off === 'function') disposers.push(off)
            } catch { /* ignore */ }
          }
          try {
            const wsSel = ctx.uiWorkspace && ctx.uiWorkspace.selection
            if (wsSel && typeof wsSel.subscribe === 'function') {
              const off = wsSel.subscribe(() => report(false))
              if (typeof off === 'function') disposers.push(off)
            }
          } catch { /* ignore */ }

          const onFocus = () => report(false)
          const onBlur = () => report(false)
          const onVisibility = () => report(false)
          const onPageHide = () => {
            if (disposed) return
            lastSignature = ''
            report(true)
            try { send(lastSessionId, false, false) } catch { /* ignore */ }
          }

          try {
            if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
              window.addEventListener('focus', onFocus)
              window.addEventListener('blur', onBlur)
              window.addEventListener('pagehide', onPageHide)
            }
          } catch { /* ignore */ }
          try {
            if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
              document.addEventListener('visibilitychange', onVisibility)
            }
          } catch { /* ignore */ }

          const timer = setInterval(() => report(false), 3000)
          const openTimer = setInterval(() => { void pollPendingOpen() }, 800)
          const photoTimer = setInterval(() => { void pollPendingPhotos() }, 800)
          report(true)
          void pollPendingOpen()
          void pollPendingPhotos()

          return () => {
            disposed = true
            try { clearInterval(timer) } catch { /* ignore */ }
            try { clearInterval(openTimer) } catch { /* ignore */ }
            try { clearInterval(photoTimer) } catch { /* ignore */ }
            for (const off of disposers) {
              try { off() } catch { /* ignore */ }
            }
            try {
              if (typeof window !== 'undefined' && typeof window.removeEventListener === 'function') {
                window.removeEventListener('focus', onFocus)
                window.removeEventListener('blur', onBlur)
                window.removeEventListener('pagehide', onPageHide)
              }
            } catch { /* ignore */ }
            try {
              if (typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
                document.removeEventListener('visibilitychange', onVisibility)
              }
            } catch { /* ignore */ }
            // Tell the Host this page no longer has a visible, focused view.
            try { send(lastSessionId, false, false) } catch { /* ignore */ }
          }
        }, 'terminal-deck-bridge: selection reporter')
      },
    }
  },
})
