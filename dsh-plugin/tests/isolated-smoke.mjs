/**
 * Isolated real-DSH smoke test.
 *
 * Boots a throwaway `web` profile under a temporary DSH_HOME (never the
 * desktop profile, never the running DSH process), with this bundle installed,
 * then checks:
 *   - the Host half activates and its loopback bridge answers /status
 *   - the Client half appears in the served boot graph / plugin bundle route
 *   - the process is then terminated by its own exact PID
 *
 * Usage: node tests/isolated-smoke.mjs
 * Requires DSH_NODE_EXECUTABLE (defaults to D:\111deepseek\DeepSeek Harness.exe).
 */
import { spawn } from 'node:child_process'
import { createServer } from 'node:http'
import { promises as fsp, cpSync, mkdirSync, mkdtempSync, rmSync, writeFileSync, readFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const PKG_DIR = path.resolve(HERE, '..')
const ASAR_DSH = 'D:\\111deepseek\\resources\\app.asar\\dsh\\node_modules\\@deepseek-ai'
const BIN = path.join(ASAR_DSH, 'dsh', 'lib', 'bin.js')
const NODE = process.env.DSH_NODE_EXECUTABLE || 'D:\\111deepseek\\DeepSeek Harness.exe'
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

function runOnce(args, env) {
  return new Promise((resolve) => {
    const child = spawn(NODE, args, {
      env: { ...process.env, ...env, ELECTRON_RUN_AS_NODE: '1' },
      stdio: ['ignore', 'pipe', 'pipe'],
    })
    let out = ''
    let err = ''
    child.stdout.on('data', (d) => { out += d.toString('utf8') })
    child.stderr.on('data', (d) => { err += d.toString('utf8') })
    child.on('exit', (code) => resolve({ code, out, err }))
    child.on('error', (error) => resolve({ code: -1, out, err: err + String(error) }))
  })
}

async function main() {
  const root = mkdtempSync(path.join(os.tmpdir(), 'td-dsh-smoke-'))
  const home = path.join(root, 'home')
  const smokeInbox = path.join(root, 'inbox')
  mkdirSync(home, { recursive: true })
  mkdirSync(smokeInbox, { recursive: true })
  const env = { DSH_HOME: home, DSH_PROFILE: 'web' }

  // 1. Initialize the isolated web profile from the shipped template.
  const init = await runOnce([BIN, '--profile', 'web', '--dump-config'], env)
  if (init.code !== 0) throw new Error(`profile init failed (${init.code}): ${init.err}`)
  const profileDir = path.join(home, 'profiles', 'web')
  const pkgPath = path.join(profileDir, 'package.json')
  const pkg = JSON.parse(readFileSync(pkgPath, 'utf8'))
  pkg.dependencies = pkg.dependencies || {}
  pkg.dependencies['@local/dsh-terminal-deck-bridge'] = `link:${PKG_DIR.replaceAll('\\', '/')}`
  pkg.dsh = pkg.dsh || {}
  pkg.dsh.profile = pkg.dsh.profile || {}
  const bundles = pkg.dsh.profile.bundles || []
  if (!bundles.includes('@local/dsh-terminal-deck-bridge')) bundles.push('@local/dsh-terminal-deck-bridge')
  pkg.dsh.profile.bundles = bundles
  writeFileSync(pkgPath, JSON.stringify(pkg, null, 2))

  // 2. Materialize the node_modules entry a pnpm link would create.
  const nmPkg = path.join(profileDir, 'node_modules', '@local', 'dsh-terminal-deck-bridge')
  mkdirSync(nmPkg, { recursive: true })
  for (const name of ['package.json', 'index.js', 'client.js', 'cordis.patch.yml', 'icon.svg']) {
    cpSync(path.join(PKG_DIR, name), path.join(nmPkg, name))
  }
  cpSync(path.join(PKG_DIR, 'locale'), path.join(nmPkg, 'locale'), { recursive: true })
  cpSync(path.join(PKG_DIR, 'docs'), path.join(nmPkg, 'docs'), { recursive: true })

  // 3. Boot the isolated DSH web host on a free port.
  const webPort = await freePort()
  // Override the bundle row for this throwaway profile: a private bridge port,
  // an empty inbox with no watcher, and an unreachable daemon URL, so the test
  // never collides with an installed/running desktop bridge on 8766 or its inbox.
  const bridgePort = await freePort()
  const patchPath = path.join(root, 'isolated.patch.yml')
  writeFileSync(patchPath, [
    '- id: terminal-deck-bridge',
    `  name: '@local/dsh-terminal-deck-bridge'`,
    '  config:',
    `    daemonUrl: 'http://127.0.0.1:1/event'`,
    `    bridgeHost: '127.0.0.1'`,
    `    bridgePort: ${bridgePort}`,
    `    inboxDir: '${smokeInbox}'`,
    '    watchInbox: false',
    '    notifyWaiting: false',
    '    notifyCompleted: false',
    '    pollMs: 300',
    '',
  ].join('\n'))
  const child = spawn(NODE, [BIN, '--profile', 'web', '--patch', patchPath, '--port', String(webPort), '--no-open'], {
    env: { ...process.env, ...env, ELECTRON_RUN_AS_NODE: '1' },
    stdio: ['ignore', 'pipe', 'pipe'],
  })
  let stdout = ''
  let stderr = ''
  child.stdout.on('data', (d) => { stdout += d.toString('utf8') })
  child.stderr.on('data', (d) => { stderr += d.toString('utf8') })

  let bridgeStatus = null
  let webStatus = null
  let bootGraphHit = false
  let clientBundleStatus = null
  let clientBundleOk = false
  let authStatus = null
  let bootGraphSnippet = ''
  let bootEntryUrl = null
  let openQueueCheck = null
  const bridgeBase = `http://127.0.0.1:${bridgePort}`
  try {
    const deadline = Date.now() + 45000
    while (Date.now() < deadline) {
      if (child.exitCode !== null) break
      try {
        const res = await fetch(`${bridgeBase}/status`)
        if (res.ok) {
          bridgeStatus = await res.json()
          if (bridgeStatus && bridgeStatus.ok) break
        }
      } catch { /* not up yet */ }
      await sleep(500)
    }
    if (!bridgeStatus || !bridgeStatus.ok) {
      throw new Error(`bridge did not start within 45s.\nSTDOUT:\n${stdout}\nSTDERR:\n${stderr}`)
    }

    // Queue a "show this session" request on the real Host bridge and verify
    // pending-open / open-ack round-trip (no Client page is executing here).
    {
      const openRes = await fetch(`${bridgeBase}/open`, {
        method: 'POST',
        headers: { 'Content-Type': 'text/plain;charset=UTF-8' },
        body: JSON.stringify({ sessionId: 'smoke-open-session' }),
      })
      const openBody = await openRes.json()
      const pendingRes = await fetch(`${bridgeBase}/pending-open`)
      const pendingBody = await pendingRes.json()
      const ackRes = await fetch(`${bridgeBase}/open-ack`, {
        method: 'POST',
        headers: { 'Content-Type': 'text/plain;charset=UTF-8' },
        body: JSON.stringify({ id: openBody.id }),
      })
      const ackBody = await ackRes.json()
      const afterRes = await fetch(`${bridgeBase}/pending-open`)
      const afterBody = await afterRes.json()
      const pendingPhotoRes = await fetch(`${bridgeBase}/pending-photo?sessionId=smoke-session`)
      const pendingPhotoBody = await pendingPhotoRes.json()
      openQueueCheck = {
        openStatus: openRes.status,
        openOk: openBody.ok === true && openBody.sessionId === 'smoke-open-session',
        pendingMatches: pendingBody.open && pendingBody.open.id === openBody.id
          && pendingBody.open.sessionId === 'smoke-open-session',
        ackOk: ackBody.acknowledged === true,
        cleared: afterBody.open === null,
        pendingPhotosEmpty: pendingPhotoBody.ok === true
          && Array.isArray(pendingPhotoBody.photos) && pendingPhotoBody.photos.length === 0,
      }
      if (!openQueueCheck.openOk || !openQueueCheck.pendingMatches
        || !openQueueCheck.ackOk || !openQueueCheck.cleared || !openQueueCheck.pendingPhotosEmpty) {
        throw new Error(`open queue check failed: ${JSON.stringify(openQueueCheck)}`)
      }
    }

    for (const candidate of [`http://127.0.0.1:${webPort}/`, `http://127.0.0.1:${webPort}/api/health`]) {
      try {
        const res = await fetch(candidate)
        webStatus = { url: candidate, status: res.status }
        const text = await res.text().catch(() => '')
        if (text.includes('@local/dsh-terminal-deck-bridge')) bootGraphHit = true
        if (res.status < 500) break
      } catch (error) {
        webStatus = { url: candidate, error: String(error) }
      }
    }
    // Authenticate with the tokenized entry URL printed by `dsh web`, then
    // fetch the page (boot graph) and the client bundle with the session cookie.
    let cookie = ''
    const m = stdout.match(/http:\/\/127\.0\.0\.1:\d+\/\?token=[^\s]+/i)
    if (m) {
      try {
        const login = await fetch(m[0], { redirect: 'manual' })
        authStatus = login.status
        const rawSetCookie = typeof login.headers.getSetCookie === 'function'
          ? login.headers.getSetCookie()
          : [login.headers.get('set-cookie')].filter(Boolean)
        cookie = rawSetCookie.map((c) => c.split(';')[0]).join('; ')
        const loginText = login.status === 200 ? await login.text() : ''
        if (loginText.includes('@local/dsh-terminal-deck-bridge')) bootGraphHit = true
        const page = await fetch(`http://127.0.0.1:${webPort}/`, {
          headers: cookie ? { cookie } : {},
          redirect: 'manual',
        })
        webStatus = { url: `http://127.0.0.1:${webPort}/ (authenticated)`, status: page.status }
        const html = page.status === 200 ? await page.text() : ''
        if (html.includes('@local/dsh-terminal-deck-bridge')) {
          bootGraphHit = true
          const at = html.indexOf('@local/dsh-terminal-deck-bridge')
          bootGraphSnippet = html.slice(Math.max(0, at - 200), at + 400)
        }
        const entryMatch = html.match(/"id":"@local\/dsh-terminal-deck-bridge"[^{}]*?"url":"([^"]+)"/)
          || html.match(/"id":"@local\/dsh-terminal-deck-bridge"[^{}]*?"rev"/)
        if (entryMatch && entryMatch[1]) {
          bootEntryUrl = entryMatch[1]
          try {
            const bundle = await fetch(new URL(bootEntryUrl, `http://127.0.0.1:${webPort}/`).href, {
              headers: cookie ? { cookie } : {},
            })
            clientBundleStatus = bundle.status
            if (bundle.ok) {
              const text = await bundle.text()
              if (text.includes('__ModuleLoader__') || text.includes('terminal-deck-bridge')) clientBundleOk = true
            }
          } catch { /* ignore */ }
        }
        const bundle = await fetch(`http://127.0.0.1:${webPort}/plugins/@local/dsh-terminal-deck-bridge/client.js`, {
          headers: cookie ? { cookie } : {},
        })
        if (clientBundleStatus === null) clientBundleStatus = bundle.status
        if (bundle.ok) {
          const text = await bundle.text()
          if (text.includes('__ModuleLoader__') || text.includes('terminal-deck-bridge')) clientBundleOk = true
        }
      } catch (error) {
        authStatus = authStatus ?? String(error)
      }
    }

    console.log(JSON.stringify({
      bridgeStatus,
      webStatus,
      authStatus,
      clientBundleStatus,
      clientBundleOk,
      bootGraphHit,
      bootEntryUrl,
      bootGraphSnippet,
      openQueueCheck,
      stdout: stdout.slice(0, 4000),
      stderr: stderr.slice(0, 2000),
    }, null, 2))

    if (!bridgeStatus || !bridgeStatus.ok) throw new Error('bridge status missing')
    if (bridgeStatus.version !== '1.1.0') throw new Error(`unexpected bridge version: ${bridgeStatus.version}`)
    if (bridgeStatus.bridgePort !== bridgePort) throw new Error('isolated bridge did not use the private port')
    if (!bootGraphHit) throw new Error('client half not found in the served page boot graph')
    if (!clientBundleOk) throw new Error('client bundle was not served/valid')
    console.log('isolated-smoke.mjs: HOST BRIDGE ACTIVE; bootGraphHit =', bootGraphHit, '; clientBundleOk =', clientBundleOk)
  } finally {
    try { child.kill() } catch { /* ignore */ }
    await sleep(800)
    try { process.kill(child.pid, 'SIGKILL') } catch { /* already gone */ }
    try { rmSync(root, { recursive: true, force: true }) } catch { /* ignore */ }
  }
}

main().catch((error) => {
  console.error(error)
  process.exit(1)
})
