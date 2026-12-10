/**
 * The Hermes backend as the desktop sees it: find the `hermes` command, make sure the profile's
 * backend is running (`hermes --profile P gateway ensure --json`), and hand the renderer what it
 * needs to dial it. The backend is not our child: it detaches, holds its own profile lock and
 * outlives the app. Only the short-lived `ensure` client is ours, and it goes through the child
 * registry, so a quit stops it.
 *
 * One `ProfileBackend` per profile, each an explicit machine:
 *   idle -> starting(locate | ensure) -> ready | failed
 * A failure stays until the user retries, so a broken install cannot spin; a ready backend that
 * stops answering is ensured again on the next connect.
 */

import { existsSync } from 'node:fs'
import { connect as tcpConnect } from 'node:net'
import { delimiter, join } from 'node:path'
import type { BackendFailure, BackendStatus, ConnectResult, Connection, ProfileId } from '@hermes/desktop-ipc'
import type { ChildRegistry } from './children.ts'
import { SpawnRefused } from './children.ts'
import type { Logger } from './log.ts'

export const DEFAULT_PROFILE = 'default' as ProfileId
const ENSURE_TIMEOUT_MS = 75_000
const MAX_OUTPUT = 1 << 20

export interface Endpoint {
  readonly wsUrl: string
  readonly httpOrigin: string
  readonly token: string
}

export interface LocateInput {
  readonly override: string | null
  readonly hermesHome: string
  readonly resourcesPath: string | null
  readonly home: string
  readonly path: string
  readonly platform: NodeJS.Platform
  readonly exists?: (path: string) => boolean
}

/** Where `hermes` can be, in order. The first that exists wins; none means not installed. */
export function locateHermes(input: LocateInput): string | null {
  const exists = input.exists ?? existsSync
  if (input.override !== null) return input.override
  const exe = input.platform === 'win32' ? 'hermes.exe' : 'hermes'
  const bin = input.platform === 'win32' ? 'Scripts' : 'bin'
  const candidates = [
    input.resourcesPath === null ? null : join(input.resourcesPath, 'agent-payload', bin, exe),
    join(input.hermesHome, 'hermes-agent', 'venv', bin, exe),
    join(input.hermesHome, 'hermes-agent', '.venv', bin, exe),
    ...input.path
      .split(delimiter)
      .filter(Boolean)
      .map(dir => join(dir, exe)),
    join(input.home, '.local', 'bin', exe),
  ]
  return candidates.find((candidate): candidate is string => candidate !== null && exists(candidate)) ?? null
}

const startFailed = (message: string): BackendFailure => ({ kind: 'start-failed', message, retryable: true })

/** Parses the last JSON line `gateway ensure --json` printed. */
export function parseEnsure(stdout: string): Endpoint | BackendFailure {
  const line = stdout
    .trim()
    .split('\n')
    .toReversed()
    .find(l => l.trim().startsWith('{'))
  let value: unknown
  try {
    value = line === undefined ? null : JSON.parse(line)
  } catch {
    value = null
  }
  if (typeof value !== 'object' || value === null)
    return startFailed('Hermes did not report where its backend is.')
  const record = value as Record<string, unknown>
  if (record['state'] !== 'ready') {
    const detail =
      typeof record['detail'] === 'string' ? record['detail'] : 'The Hermes backend did not start.'
    return startFailed(detail)
  }
  const endpoint = record['endpoint'] as Record<string, unknown> | undefined
  const wsUrl = endpoint?.['ws_url']
  const httpOrigin = endpoint?.['http_origin']
  const token = record['token']
  if (
    typeof wsUrl !== 'string' ||
    !/^wss?:\/\//.test(wsUrl) ||
    typeof httpOrigin !== 'string' ||
    !/^https?:\/\//.test(httpOrigin)
  ) {
    return startFailed('Hermes reported a backend address the app cannot use.')
  }
  if (typeof token !== 'string' || token === '') return startFailed('Hermes reported no backend token.')
  return { wsUrl, httpOrigin, token }
}

const isFailure = (value: Endpoint | BackendFailure): value is BackendFailure => 'kind' in value

/** True when something accepts connections at the endpoint's host and port. */
export function answers(endpoint: Endpoint, timeoutMs = 1500): Promise<boolean> {
  const url = new URL(endpoint.httpOrigin)
  const port = Number(url.port || (url.protocol === 'https:' ? 443 : 80))
  return new Promise(resolve => {
    const socket = tcpConnect({ host: url.hostname, port, timeout: timeoutMs })
    const done = (ok: boolean): void => {
      socket.destroy()
      resolve(ok)
    }
    socket.once('connect', () => done(true))
    socket.once('timeout', () => done(false))
    socket.once('error', () => done(false))
  })
}

export interface BackendDeps {
  readonly children: ChildRegistry
  readonly log: Logger
  readonly locate: () => string | null
  readonly env: NodeJS.ProcessEnv
  readonly remote: Endpoint | null
  readonly onStatus: (status: BackendStatus) => void
}

export class ProfileBackend {
  readonly profile: ProfileId
  readonly #deps: BackendDeps
  #status: BackendStatus = { state: 'idle' }
  #endpoint: Endpoint | null = null
  #inflight: Promise<ConnectResult> | null = null

  constructor(profile: ProfileId, deps: BackendDeps) {
    this.profile = profile
    this.#deps = deps
  }

  get status(): BackendStatus {
    return this.#status
  }

  /** Resolves when the backend is ready (or has failed). Concurrent callers share one attempt. */
  connect(): Promise<ConnectResult> {
    if (this.#status.state === 'failed') return Promise.resolve({ ok: false, failure: this.#status.failure })
    this.#inflight ??= this.#attempt().finally(() => {
      this.#inflight = null
    })
    return this.#inflight
  }

  /** Clears a failure and tries again. */
  retry(): Promise<ConnectResult> {
    if (this.#status.state === 'failed') this.#set({ state: 'idle' })
    return this.connect()
  }

  async #attempt(): Promise<ConnectResult> {
    const known = this.#endpoint
    if (known !== null && (await answers(known))) return this.#ready(known)
    this.#endpoint = null
    if (this.#deps.remote !== null) {
      this.#set({ state: 'starting', step: 'connect', profile: this.profile })
      return (await answers(this.#deps.remote))
        ? this.#ready(this.#deps.remote)
        : this.#fail({
            kind: 'unreachable',
            message: `No Hermes backend answers at ${this.#deps.remote.httpOrigin}.`,
            retryable: true,
          })
    }
    this.#set({ state: 'starting', step: 'locate', profile: this.profile })
    const command = this.#deps.locate()
    if (command === null) {
      return this.#fail({
        kind: 'not-installed',
        message: 'Hermes Agent is not installed yet.',
        retryable: false,
      })
    }
    this.#set({ state: 'starting', step: 'ensure', profile: this.profile })
    const outcome = await this.#ensure(command)
    return isFailure(outcome) ? this.#fail(outcome) : this.#ready(outcome)
  }

  async #ensure(command: string): Promise<Endpoint | BackendFailure> {
    const args = ['--profile', this.profile, 'gateway', 'ensure', '--json']
    let child
    try {
      child = this.#deps.children.spawn(`gateway ensure (${this.profile})`, command, args, {
        env: this.#deps.env,
        stdio: ['ignore', 'pipe', 'pipe'],
        windowsHide: true,
      })
    } catch (error) {
      if (error instanceof SpawnRefused)
        return { kind: 'start-failed', message: error.message, retryable: false }
      throw error
    }
    const { stdout, stderr } = child.process
    let out = ''
    let err = ''
    stdout?.on('data', (chunk: Buffer) => {
      if (out.length < MAX_OUTPUT) out += chunk.toString('utf8')
    })
    stderr?.on('data', (chunk: Buffer) => {
      if (err.length < MAX_OUTPUT) err += chunk.toString('utf8')
    })
    let timer: ReturnType<typeof setTimeout> | undefined
    const timedOut = new Promise<'timeout'>(resolve => {
      timer = setTimeout(() => resolve('timeout'), ENSURE_TIMEOUT_MS)
    })
    const code = await Promise.race([child.process.exited, timedOut])
    clearTimeout(timer)
    if (code === 'timeout') {
      child.process.kill('SIGKILL')
      return { kind: 'timeout', message: 'The Hermes backend took too long to start.', retryable: true }
    }
    if (err.trim() !== '')
      this.#deps.log.info('backend', `ensure stderr (${this.profile})`, { stderr: err.slice(-4000) })
    if (code !== 0 && !out.includes('{')) {
      return { kind: 'start-failed', message: lastLine(err) ?? `hermes exited with ${code}`, retryable: true }
    }
    return parseEnsure(out)
  }

  #ready(endpoint: Endpoint): ConnectResult {
    this.#endpoint = endpoint
    this.#set({
      state: 'ready',
      profile: this.profile,
      target: this.#deps.remote === null ? 'local' : 'remote',
    })
    const connection: Connection = { profile: this.profile, ...endpoint }
    return { ok: true, connection }
  }

  #fail(failure: BackendFailure): ConnectResult {
    this.#deps.log.warn('backend', `${this.profile}: ${failure.kind}`, { message: failure.message })
    this.#set({ state: 'failed', profile: this.profile, failure })
    return { ok: false, failure }
  }

  #set(status: BackendStatus): void {
    this.#status = status
    this.#deps.onStatus(status)
  }
}

const lastLine = (text: string): string | null =>
  text
    .trim()
    .split('\n')
    .toReversed()
    .find(line => line.trim() !== '') ?? null
