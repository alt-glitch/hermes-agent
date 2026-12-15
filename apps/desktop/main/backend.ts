/**
 * The Hermes backend as the desktop sees it: for each profile, dial the target this launch uses
 * (this device, a remote gateway, a cloud machine or an SSH host; `connections/target.ts`) and hand
 * the renderer what it needs to open its own WebSocket. On this device that means finding the
 * `hermes` command and running `hermes --profile P gateway attach --start --json`, which starts the
 * profile's server unless it runs and hands out a single-use ticket for one WebSocket handshake.
 * The backend is not our child: it detaches, holds its own profile lock and outlives the app. Only
 * the short-lived `attach` client (and an SSH forward) is ours, and goes through the child
 * registry, so a quit stops it.
 *
 * One `ProfileBackend` per profile and target, each an explicit machine:
 *   idle -> starting(locate | ensure | connect) -> ready | failed
 * A failure stays until the user retries, so a broken install or a changed host key cannot spin;
 * a ready backend that stops answering is dialed again on the next connect.
 */

import type {
  BackendFailure,
  BackendStatus,
  BackendStep,
  ConnectResult,
  JsonRecord,
  Connection,
  ProfileId,
} from '@hermes/desktop-ipc'
import { s } from '@hermes/desktop-ipc'
import type { ChildOptions, ChildRegistry } from './children.ts'
import { SpawnRefused } from './children.ts'
import type { Located } from './locate.ts'
import type { Logger } from './log.ts'
import type { UpdateGate, UpdateHold } from './updates/hold.ts'

const ENSURE_TIMEOUT_MS = 75_000
const MAX_OUTPUT = 1 << 20

export interface Endpoint {
  readonly wsUrl: string
  /** The backend's HTTP base: an origin, or a base URL with a path for a gateway behind a prefix. */
  readonly httpOrigin: string
  readonly token: string
  /** The credential opens one handshake only (an `attach` ticket): every connect dials again. */
  readonly singleUse?: boolean
  /** Optional proxy credentials. Never sent in the connection IPC result. */
  readonly headers?: Readonly<Record<string, string>>
}

export type TargetKind = 'local' | 'remote' | 'cloud' | 'ssh'

/** What a dial reports as it goes: a step, or a hold while an update replaces the install. */
export type Progress = BackendStep | UpdateHold

/**
 * `recover`: the running server is suspect (it stopped answering, or the renderer saw it run older
 * code than the install): ask for it to be replaced (`gateway attach --recover`).
 */
export interface DialOptions {
  readonly recover: boolean
}

/** Finds or starts `profile`'s backend on one target; reports its progress as it goes. */
export type Dialer = (
  profile: ProfileId,
  step: (progress: Progress) => void,
  options: DialOptions,
) => Promise<Endpoint | BackendFailure>

/** Where a launch's backends live; `key` changes whenever dialing it would mean something else. */
export interface Target {
  readonly key: string
  readonly gateway: string
  readonly generation: number
  readonly groupEndpoint?: string
  readonly kind: TargetKind
  readonly initialProfile?: ProfileId
  readonly dial: Dialer
}

const startFailed = (message: string): BackendFailure => ({ kind: 'start-failed', message, retryable: true })

export const isFailure = (value: Endpoint | BackendFailure): value is BackendFailure => 'kind' in value

/**
 * Parses the last JSON line `gateway attach --json` (a single-use `ticket`) or `gateway ensure
 * --json` from a stand-in or an older backend (a reusable `token`) printed.
 */
export function parseEnsure(stdout: string): Endpoint | BackendFailure {
  const record = lastRecord(stdout)
  if (record === null) return startFailed('Hermes did not report where its backend is.')
  if (record['state'] !== 'ready') {
    if (record['reason_code'] === 'profile_runs_elsewhere') {
      const profile = record['profile']
      const plugin = record['plugin']
      const name = typeof profile === 'string' && profile ? '“' + profile + '”' : 'This profile'
      const who = typeof plugin === 'string' && plugin ? 'the “' + plugin + '” plugin' : 'its plugin'
      return startFailed(name + ' runs elsewhere. Return control to this machine in ' + who + ', then retry.')
    }
    const detail =
      typeof record['detail'] === 'string' ? record['detail'] : 'The Hermes backend did not start.'
    if (record['reason_code'] === 'disk_full') return { kind: 'disk-full', message: detail, retryable: true }
    return startFailed(detail)
  }
  const endpoint = s.isRecord(record['endpoint']) ? record['endpoint'] : {}
  const wsUrl = endpoint['ws_url']
  const httpOrigin = endpoint['http_origin']
  const ticket = record['ticket']
  const token = typeof ticket === 'string' && ticket !== '' ? ticket : record['token']
  if (
    typeof wsUrl !== 'string' ||
    !/^wss?:\/\//.test(wsUrl) ||
    typeof httpOrigin !== 'string' ||
    !/^https?:\/\//.test(httpOrigin)
  ) {
    return startFailed('Hermes reported a backend address the app cannot use.')
  }
  if (typeof token !== 'string' || token === '') return startFailed('Hermes reported no backend token.')
  return token === ticket ? { wsUrl, httpOrigin, token, singleUse: true } : { wsUrl, httpOrigin, token }
}

/** The last JSON object line of `gateway attach --json`'s output, or null. */
const lastRecord = (stdout: string): JsonRecord | null => {
  const line = stdout
    .trim()
    .split('\n')
    .toReversed()
    .find(l => l.trim().startsWith('{'))
  const parsed = line === undefined ? null : s.parseJsonText(s.jsonObject, line)
  return parsed === null || !parsed.ok ? null : parsed.value
}

/**
 * Attach's deadline passed while the backend was still upgrading this profile's stored history (the first
 * start after an update): it is starting, and the next attach finds it.
 */
export const upgrading = (stdout: string): boolean => {
  const record = lastRecord(stdout)
  return record !== null && record['state'] === 'starting' && record['reason_code'] === 'upgrading'
}

/** True when the backend answers its health probe (`GET <base>/health`, no token needed). */
export async function answers(
  endpoint: Pick<Endpoint, 'httpOrigin' | 'headers'>,
  timeoutMs = 1500,
): Promise<boolean> {
  try {
    const base = endpoint.httpOrigin.endsWith('/') ? endpoint.httpOrigin : `${endpoint.httpOrigin}/`
    const response = await fetch(new URL('health', base), {
      ...(endpoint.headers ? { headers: endpoint.headers } : {}),
      signal: AbortSignal.timeout(timeoutMs),
      redirect: 'manual',
    })
    await response.body?.cancel()
    return response.ok
  } catch {
    return false
  }
}

export type Captured =
  | {
      readonly kind: 'exited'
      readonly code: number | null
      readonly stdout: string
      readonly stderr: string
    }
  | { readonly kind: 'timeout'; readonly stderr: string }
  | { readonly kind: 'refused'; readonly message: string }

/** Runs a short-lived child through the registry and collects its output, bounded in time. */
export async function runCaptured(
  children: ChildRegistry,
  label: string,
  command: string,
  args: readonly string[],
  options: { readonly env: NodeJS.ProcessEnv; readonly timeoutMs: number },
): Promise<Captured> {
  let child
  const spawnOptions: ChildOptions = {
    env: options.env,
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
  }
  try {
    child = children.spawn(label, command, args, spawnOptions)
  } catch (error) {
    if (error instanceof SpawnRefused) return { kind: 'refused', message: error.message }
    throw error
  }
  let stdout = ''
  let stderr = ''
  child.process.stdout?.on('data', (chunk: Buffer) => {
    if (stdout.length < MAX_OUTPUT) stdout += chunk.toString('utf8')
  })
  child.process.stderr?.on('data', (chunk: Buffer) => {
    if (stderr.length < MAX_OUTPUT) stderr += chunk.toString('utf8')
  })
  let timer: ReturnType<typeof setTimeout> | undefined
  const timedOut = new Promise<'timeout'>(resolve => {
    timer = setTimeout(() => resolve('timeout'), options.timeoutMs)
  })
  const code = await Promise.race([child.process.exited, timedOut])
  clearTimeout(timer)
  if (code === 'timeout') {
    child.process.kill('SIGKILL')
    return { kind: 'timeout', stderr }
  }
  return { kind: 'exited', code, stdout, stderr }
}

export const lastLine = (text: string): string | null =>
  text
    .trim()
    .split('\n')
    .toReversed()
    .find(line => line.trim() !== '') ?? null

export interface LocalDeps {
  readonly children: ChildRegistry
  readonly log: Logger
  readonly locate: () => Located | null
  readonly env: NodeJS.ProcessEnv
  /** Holds the dial while a `hermes update` replaces the install (`updates/hold.ts`). */
  readonly gate?: Pick<UpdateGate, 'wait'>
}

/** This device: find `hermes`, then `hermes --profile P gateway attach --start --json`. */
export function localDialer(deps: LocalDeps): Dialer {
  return async (profile, step, options) => {
    step('locate')
    const located = deps.locate()
    if (located === null) {
      return { kind: 'not-installed', message: 'Hermes Agent is not installed yet.', retryable: false }
    }
    deps.log.info('backend', `using hermes from ${located.source}`, { command: located.command })
    await deps.gate?.wait(hold => step(hold))
    step('ensure')
    // Each attach is bounded by its own deadline; while the backend reports a history upgrade (the first start
    // after an update: minutes for a large history) the window says so and attaches again, however long it takes.
    const attach = async (): Promise<Endpoint | BackendFailure> => {
      const run = await runCaptured(
        deps.children,
        `gateway attach (${profile})`,
        located.command,
        ['--profile', profile, 'gateway', 'attach', options.recover ? '--recover' : '--start', '--json'],
        { env: deps.env, timeoutMs: ENSURE_TIMEOUT_MS },
      )
      if (run.kind === 'refused') return { kind: 'start-failed', message: run.message, retryable: false }
      if (run.kind === 'timeout')
        return { kind: 'timeout', message: 'The Hermes backend took too long to start.', retryable: true }
      if (run.stderr.trim() !== '')
        deps.log.info('backend', `ensure stderr (${profile})`, { stderr: run.stderr.slice(-4000) })
      if (run.code !== 0 && !run.stdout.includes('{')) {
        return startFailed(lastLine(run.stderr) ?? `hermes exited with ${run.code}`)
      }
      if (!upgrading(run.stdout)) return parseEnsure(run.stdout)
      deps.log.info('backend', `upgrading stored history (${profile})`)
      step('upgrade')
      return attach()
    }
    return attach()
  }
}

export interface BackendDeps {
  readonly target: Target
  readonly log: Logger
  readonly onStatus: (status: BackendStatus) => void
  /** A ready backend stopped answering (`main`'s "Backend stopped" toast). */
  readonly onExit: (profile: ProfileId) => void
  /** false: no `/health` probe while ready (a peer for Bot Mode's relay, which redials on its next use). */
  readonly probe?: boolean
}

/** A ready backend is probed this often; this many misses in a row mean it stopped. */
const LIVENESS_MS = 5000
const LIVENESS_MISSES = 3

export class ProfileBackend {
  readonly profile: ProfileId
  readonly #deps: BackendDeps
  #status: BackendStatus = { state: 'idle' }
  #endpoint: Endpoint | null = null
  #inflight: Promise<{ result: ConnectResult; singleUse: boolean }> | null = null
  #recover = false
  #retired = false
  #watch: ReturnType<typeof setInterval> | undefined

  constructor(profile: ProfileId, deps: BackendDeps) {
    this.profile = profile
    this.#deps = deps
  }

  get status(): BackendStatus {
    return this.#status
  }

  get targetKey(): string {
    return this.#deps.target.key
  }

  /** Resolves when the backend is ready (or has failed). Concurrent callers share one attempt. */
  connect(): Promise<ConnectResult> {
    if (this.#retired)
      return Promise.resolve({ ok: false, failure: startFailed('The active gateway has changed.') })
    if (this.#status.state === 'failed') return Promise.resolve({ ok: false, failure: this.#status.failure })
    // Keep single-use status with its attempt. The first waiter can already be
    // opening a replacement by the time the other windows see the previous result.
    if (this.#inflight !== null)
      return this.#inflight.then(({ result, singleUse }) => (singleUse ? this.connect() : result))
    this.#inflight = this.#attempt()
      .then(result => ({ result, singleUse: result.ok && this.#endpoint?.singleUse === true }))
      .finally(() => {
        this.#inflight = null
      })
    return this.#inflight.then(({ result }) => result)
  }

  /** Clears a failure and tries again. */
  retry(): Promise<ConnectResult> {
    if (this.#status.state === 'failed') this.#set({ state: 'idle' })
    return this.connect()
  }

  /** "Restart Hermes": dial again asking for the running server to be replaced. */
  recycle(): Promise<ConnectResult> {
    this.#recover = true
    this.#endpoint = null
    this.#clearWatch()
    return this.retry()
  }

  /** Stops watching (the backend's target was replaced, or the app quits). */
  stop(): void {
    this.#retired = true
    this.#endpoint = null
    this.#clearWatch()
  }

  #clearWatch(): void {
    clearInterval(this.#watch)
    this.#watch = undefined
  }

  async #attempt(): Promise<ConnectResult> {
    const known = this.#endpoint
    if (known !== null && known.singleUse !== true && (await answers(known))) return this.#ready(known)
    if (this.#retired) return { ok: false, failure: startFailed('The active gateway has changed.') }
    this.#endpoint = null
    const recover = this.#recover
    this.#recover = false
    let outcome: Endpoint | BackendFailure
    try {
      outcome = await this.#deps.target.dial(
        this.profile,
        progress =>
          this.#set(
            typeof progress === 'string'
              ? { state: 'starting', step: progress, profile: this.profile }
              : { state: 'held', profile: this.profile, hold: progress },
          ),
        { recover },
      )
    } catch (error) {
      // A dial that broke (a store it could not read, a spawn that threw) is a failure to show.
      outcome = startFailed(error instanceof Error ? error.message : String(error))
    }
    return isFailure(outcome) ? this.#fail(outcome) : this.#ready(outcome)
  }

  #ready(endpoint: Endpoint): ConnectResult {
    // A slow dial can resolve after a switch. Never expose its ticket or re-arm a stale probe.
    if (this.#retired) return { ok: false, failure: startFailed('The active gateway has changed.') }
    this.#endpoint = endpoint
    this.#set({ state: 'ready', profile: this.profile, target: this.#deps.target.kind })
    if (this.#deps.probe !== false) this.#watchLiveness(endpoint)
    const { wsUrl, httpOrigin, token } = endpoint
    const { gateway, generation } = this.#deps.target
    const connection: Connection = {
      gateway,
      generation,
      profile: this.profile,
      wsUrl,
      httpOrigin,
      token,
      ...(this.#deps.target.kind === 'ssh' ? { ssh: true } : {}),
    }
    return { ok: true, connection }
  }

  #fail(failure: BackendFailure): ConnectResult {
    this.#deps.log.warn('backend', `${this.profile}: ${failure.kind}`, { message: failure.message })
    this.#set({ state: 'failed', profile: this.profile, failure })
    return { ok: false, failure }
  }

  /** While ready, probe `/health`; when it stops answering, say so once and forget the endpoint. */
  #watchLiveness(endpoint: Endpoint): void {
    this.#clearWatch()
    let misses = 0
    let probing = false
    this.#watch = setInterval(() => {
      if (probing) return
      probing = true
      void answers(endpoint, 2000).then(up => {
        probing = false
        misses = up ? 0 : misses + 1
        return this.#probed(endpoint, misses)
      })
    }, LIVENESS_MS)
    this.#watch.unref()
  }

  #probed(endpoint: Endpoint, misses: number): void {
    if (misses < LIVENESS_MISSES || this.#endpoint !== endpoint) return
    this.#clearWatch()
    this.#endpoint = null
    this.#deps.log.warn('backend', `${this.profile}: the backend stopped answering`)
    this.#set({ state: 'idle' })
    this.#deps.onExit(this.profile)
  }

  #set(status: BackendStatus): void {
    this.#status = status
    this.#deps.onStatus(status)
  }
}
