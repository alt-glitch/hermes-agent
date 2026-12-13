/**
 * The stand-in backend for end-to-end tests, playing `hermes [--profile P] gateway ensure|attach --json`
 * (it answers both with a reusable token). `gateway service-status|install|uninstall` go to
 * `gateway-service-standin.ts`.
 *
 * It starts (once per profile, detached, like the real gateway) a tiny server that accepts a
 * WebSocket the way rpc's server does (token as a subprotocol) and answers `ping` with `pong`, then prints the
 * ready verdict. Knobs, from the environment:
 * - STANDIN_DIR: where it records its state and the pid of every ensure run (default HERMES_HOME).
 * - STANDIN_ENSURE_DELAY_MS: the ensure client waits this long first (a slow start).
 * - STANDIN_FAIL: print a failed verdict instead.
 *
 * `--version` prints `main`'s first line with the version in `<STANDIN_DIR>/version` (v1.0.0 when
 * absent). `update --yes` records `update-<pid>.json`, writes v1.1.0 there and stops every serve it
 * started (a gateway restarting on the new code); STANDIN_UPDATE_FAIL makes it refuse like an
 * install `hermes update` does not apply to (exit 2); STANDIN_UPDATE_HOLD=<file> holds it until the
 * file exists.
 */

import { spawn } from 'node:child_process'
import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

const args = process.argv.slice(2)
const dir = process.env['STANDIN_DIR'] ?? process.env['HERMES_HOME'] ?? '/tmp'
mkdirSync(dir, { recursive: true })

if (args[0] === 'serve') {
  const [, stateFile = '', token = ''] = args
  // Started detached, like the real gateway; a test that loses track of it must not leave it
  // running, so it exits after a minute with no request and no open socket.
  let last = Date.now()
  let open = 0
  const server = Bun.serve({
    port: 0,
    hostname: '127.0.0.1',
    fetch(request, srv) {
      last = Date.now()
      const url = new URL(request.url)
      // rpc's handshake (src/hermes/rpc/transport/websocket.py): subprotocols `hermes.wire.v1` and
      // `hermes.token.<token>`, any path; the server picks `hermes.wire.v1`.
      const offered = new Set(
        (request.headers.get('sec-websocket-protocol') ?? '').split(',').map(p => p.trim()),
      )
      if (
        url.pathname !== '/health' &&
        offered.has('hermes.wire.v1') &&
        offered.has(`hermes.token.${token}`) &&
        srv.upgrade(request, { headers: { 'Sec-WebSocket-Protocol': 'hermes.wire.v1' } })
      )
        return undefined
      return new Response(url.pathname === '/health' ? 'ok' : 'no', {
        status: url.pathname === '/health' ? 200 : 403,
      })
    },
    websocket: {
      open() {
        open += 1
      },
      close() {
        open -= 1
        last = Date.now()
      },
      message(ws, message) {
        last = Date.now()
        ws.send(message === 'ping' ? 'pong' : `echo:${String(message)}`)
      },
    },
  })
  writeFileSync(stateFile, JSON.stringify({ port: server.port, token, pid: process.pid }))
  setInterval(() => {
    if (open === 0 && Date.now() - last > 60_000) process.exit(0)
  }, 5_000)
} else if (args[0] === '--version') {
  const file = join(dir, 'version')
  const version = existsSync(file) ? readFileSync(file, 'utf8').trim() : 'v1.0.0'
  process.stdout.write(`Hermes Agent ${version} (2026.12.1) · upstream 770108ef\nInstall method: git\n`)
} else if (args[0] === 'update') {
  writeFileSync(join(dir, `update-${process.pid}.json`), JSON.stringify({ args }))
  if (process.env['STANDIN_UPDATE_FAIL'] === '1') {
    process.stderr.write(
      '✗ `hermes update` does not apply to this install (pip). Update it with:\n  pip install -U hermes-agent\n',
    )
    process.exit(2)
  }
  // STANDIN_UPDATE_HOLD names a file the update waits for, as a long install would.
  const hold = process.env['STANDIN_UPDATE_HOLD']
  if (hold) while (!existsSync(hold)) await Bun.sleep(50)
  writeFileSync(join(dir, 'version'), 'v1.1.0\n')
  for (const name of readdirSync(dir).filter(n => n.startsWith('backend-') && n.endsWith('.json'))) {
    const state = JSON.parse(readFileSync(join(dir, name), 'utf8')) as { pid: number }
    try {
      process.kill(state.pid, 'SIGTERM')
    } catch {
      // already gone
    }
  }
  process.stdout.write('✓ Updated to v1.1.0\n')
} else {
  const profile = args[args.indexOf('--profile') + 1] ?? 'default'
  if (args.includes('gateway') && ['service-status', 'install', 'uninstall'].some(c => args.includes(c))) {
    const { serviceCommand } = await import('./gateway-service-standin.ts')
    process.exit(await serviceCommand(args, dir))
  }
  if (!(args.includes('gateway') && (args.includes('ensure') || args.includes('attach')))) {
    process.stderr.write(`stand-in hermes: unsupported ${args.join(' ')}\n`)
    process.exit(2)
  }
  writeFileSync(join(dir, `ensure-${process.pid}.pid`), String(process.pid))
  const delay = Number(process.env['STANDIN_ENSURE_DELAY_MS'] ?? 0)
  if (delay > 0) await Bun.sleep(delay)
  if (process.env['STANDIN_FAIL'] === '1') {
    process.stdout.write(
      `${JSON.stringify({ state: 'failed', reason_code: 'standin', detail: 'The stand-in backend refused to start.' })}\n`,
    )
    process.exit(0)
  }
  const stateFile = join(dir, `backend-${profile}.json`)
  const alive = (): { port: number; token: string } | null => {
    if (!existsSync(stateFile)) return null
    const state = JSON.parse(readFileSync(stateFile, 'utf8')) as { port: number; token: string; pid: number }
    try {
      process.kill(state.pid, 0)
      return state
    } catch {
      return null
    }
  }
  let state = alive()
  if (state === null) {
    const token = crypto.randomUUID()
    const child = spawn(process.execPath, ['--no-install', import.meta.path, 'serve', stateFile, token], {
      detached: true,
      stdio: 'ignore',
      env: process.env,
    })
    child.unref()
    for (let i = 0; i < 200 && state === null; i += 1) {
      await Bun.sleep(25)
      state = alive()
    }
  }
  if (state === null) process.exit(1)
  const origin = `http://127.0.0.1:${state.port}`
  process.stdout.write(
    `${JSON.stringify({ state: 'ready', endpoint: { ws_url: `ws://127.0.0.1:${state.port}/`, http_origin: origin }, token: state.token })}\n`,
  )
}
