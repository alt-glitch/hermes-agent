/**
 * The real Hermes backend for end-to-end tests: a fresh Hermes home whose model is the scripted
 * fake provider (`tests/e2e/fake_provider.py` at the repository root), and the worktree's own
 * `hermes` command, which the app runs as `hermes --profile P gateway attach --start --json`.
 *
 * `wireRoundTrip` runs inside the app's page and does what the renderer does with
 * `backend.connect`: open the WebSocket with the credential as a subprotocol, say `hello`, send a
 * turn and read the stored reply. A connection that only looks ready (a URL, no open socket)
 * fails it.
 */

import { spawn, spawnSync, type ChildProcess } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import { TMP } from '../harness.ts'

const REPO = join(import.meta.dir, '..', '..', '..', '..', '..')
const PYTHON = join(REPO, '.venv', 'bin', 'python')
export const HERMES = join(REPO, '.venv', 'bin', 'hermes')
export const available = existsSync(HERMES) && existsSync(PYTHON)

/** An endpoint can be stale or absent during startup. Use the live gateway
 * lease and the backend's process identity check before sending a signal. */
export function stopGateways(dir: string): void {
  const stop = spawnSync(PYTHON, [join(import.meta.dir, 'stop_gateways.py'), dir], {
    encoding: 'utf8',
    timeout: 20_000,
  })
  if (stop.status !== 0) throw new Error(`Test gateway cleanup failed: ${stop.error ?? stop.stderr}`)
}

export class RealBackend {
  readonly dir: string
  readonly home: string
  readonly #provider: ChildProcess

  private constructor(dir: string, provider: ChildProcess) {
    this.dir = dir
    this.home = join(dir, 'home')
    this.#provider = provider
  }

  /** A fresh home (nothing but `config.yaml` and `.env`) whose model replies with `replies`. */
  static async create(replies: readonly string[]): Promise<RealBackend> {
    mkdirSync(TMP, { recursive: true })
    const dir = mkdtempSync(join(TMP, 'real-'))
    const script = join(dir, 'steps.json')
    writeFileSync(script, JSON.stringify(replies.map(text => ({ text }))))
    const provider = spawn(
      PYTHON,
      [
        join(REPO, 'tests', 'e2e', 'fake_provider.py'),
        '--script',
        script,
        '--log',
        join(dir, 'requests.jsonl'),
      ],
      { stdio: ['ignore', 'pipe', 'inherit'] },
    )
    const line = await new Promise<string>((resolve, reject) => {
      if (provider.stdout === null) return reject(new Error('no provider stdout'))
      createInterface({ input: provider.stdout }).once('line', resolve)
      provider.once('exit', code => reject(new Error(`fake provider exited ${code}`)))
    })
    const { port } = JSON.parse(line) as { port: number }
    const backend = new RealBackend(dir, provider)
    mkdirSync(backend.home, { recursive: true })
    writeFileSync(
      join(backend.home, 'config.yaml'),
      `model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:${port}/v1\n`,
    )
    writeFileSync(join(backend.home, '.env'), 'OPENAI_API_KEY=sk-fake-key-for-tests\n')
    return backend
  }

  /**
   * Starts the server the way a remote host runs it (`hermes gateway ensure`) and returns what a
   * saved remote connection holds: its base URL and its token.
   */
  ensureServer(): { readonly base: string; readonly token: string } {
    const run = spawnSync(HERMES, ['gateway', 'ensure', '--json'], {
      env: { ...process.env, HERMES_HOME: this.home },
      encoding: 'utf8',
      timeout: 60_000,
    })
    if (run.status !== 0) throw new Error(`gateway ensure failed: ${run.stdout} ${run.stderr}`)
    const record = JSON.parse(readFileSync(join(this.home, 'rpc', 'endpoint.json'), 'utf8')) as {
      http_origin: string
      token: string
    }
    return { base: record.http_origin, token: record.token }
  }

  /** The pid of the server `attach --start` left running, or null. */
  serverPid(): number | null {
    try {
      const record = JSON.parse(readFileSync(join(this.home, 'rpc', 'endpoint.json'), 'utf8')) as {
        process: { pid: number }
      }
      return record.process.pid
    } catch {
      return null
    }
  }

  /** Stops the server (it outlives the app by design) and the provider. */
  close(): void {
    try {
      stopGateways(this.dir)
    } finally {
      this.#provider.kill('SIGTERM')
    }
  }
}

export interface RoundTrip {
  readonly ok: boolean
  readonly protocol?: number
  readonly reply?: string
  readonly error?: string
}

/**
 * An expression for `Page.eval`: `backend.connect`, then the wire on the socket it describes.
 * `prompt` goes out as a turn; resolves with the assistant text the server stored.
 */
export const wireRoundTrip = (prompt: string): string => `(async () => {
  const result = await window.hermes.invoke('backend.connect', {})
  if (!result.ok) return { ok: false, error: result.failure.kind + ': ' + result.failure.message }
  const { wsUrl, token } = result.connection
  const socket = new WebSocket(wsUrl, ['hermes.wire.v1', 'hermes.token.' + token])
  await new Promise((resolve, reject) => {
    socket.onopen = resolve
    socket.onerror = () => reject(new Error('the WebSocket did not open'))
  })
  let next = 1
  const waiting = new Map()
  socket.onmessage = event => {
    const message = JSON.parse(event.data)
    const settle = waiting.get(message.id)
    if (settle !== undefined) settle(message)
  }
  const call = (method, params) => new Promise((resolve, reject) => {
    const id = next++
    waiting.set(id, m => (m.error ? reject(new Error(method + ': ' + JSON.stringify(m.error))) : resolve(m.result)))
    socket.send(JSON.stringify({ jsonrpc: '2.0', id, method, params }))
  })
  try {
    const hello = await call('hello', { protocol: 1, client: 'desktop' })
    const pad = n => String(n).padStart(2, '0')
    const d = new Date()
    const session = d.getFullYear() + pad(d.getMonth() + 1) + pad(d.getDate()) + '_' + pad(d.getHours()) +
      pad(d.getMinutes()) + pad(d.getSeconds()) + '_' + crypto.randomUUID().replaceAll('-', '').slice(0, 12)
    await call('turn.send', { session, request: crypto.randomUUID(), text: ${JSON.stringify(prompt)},
      create: { source: 'desktop' } })
    for (let i = 0; i < 400; i++) {
      // The session is stored once the turn starts: until then it is not found.
      const page = await call('sessions.messages', { session }).catch(() => ({ messages: [] }))
      const reply = page.messages.find(m => m.role === 'assistant')
      const text = reply?.parts.find(p => p.kind === 'text')?.text
      if (text) return { ok: true, protocol: hello.protocol, reply: text }
      await new Promise(r => setTimeout(r, 100))
    }
    return { ok: false, error: 'no reply was stored' }
  } finally {
    socket.close()
  }
})()`
