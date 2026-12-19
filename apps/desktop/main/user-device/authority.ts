/**
 * The main process's authority over "Execution on this computer" (`main`'s user-device/authority.ts):
 * each agent's setting, the grants it minted (grant -> agent, chat, scope, expiry) and the commands it
 * is running. Every `device.*` request the page relays is judged here, for the agent the request came
 * from (the profile its backend named, never the agent on screen): the page can ask for a grant after
 * the person allowed the consent card, but only this mints one, and `exec` refuses any grant it did not
 * mint for that agent's chat.
 */

import { randomBytes } from 'node:crypto'
import type {
  DeviceAuthorizeResult,
  DeviceExecResult,
  DeviceGrantScope,
  UserDeviceAgent,
  UserDeviceAnswer,
  UserDeviceMode,
} from '@hermes/desktop-ipc'
import {
  agentUserDeviceMode,
  DEFAULT_USER_DEVICE_MODE,
  DEVICE_CANNOT_RUN,
  DEVICE_NOT_THIS,
  DEVICE_REFUSED,
  userDeviceAgentKey,
} from '@hermes/desktop-ipc'
import type { DeviceExecSpec, RunningDeviceExec } from './executor.ts'

/** How long a grant lives: a once-grant covers one tool call, a session grant one working day. */
export const GRANT_TTL_S: Readonly<Record<DeviceGrantScope, number>> = { once: 2 * 60, session: 12 * 60 * 60 }
export const DEFAULT_TIMEOUT_S = 180
export const MAX_TIMEOUT_S = 24 * 60 * 60

export const GIT_BASH_NEEDED =
  'Git for Windows is needed to run commands on this computer. Install it from https://git-scm.com/download/win, then restart Hermes.'
export const BASH_NEEDED = 'Bash is needed to run commands on this computer. Install it, then restart Hermes.'
export const TURNED_OFF = 'Execution on this computer is turned off for this agent.'

export type Agents = { readonly [key: string]: UserDeviceMode }

/** The request fields the authority reads (the rest of a request is the backend's). */
export interface ExecRequest {
  readonly device_id: string
  readonly exec_id: string
  readonly command: string
  readonly grant: string
  readonly login?: boolean | undefined
  readonly timeout_s?: number | undefined
  readonly stdin?: string | null | undefined
  readonly cwd?: string | null | undefined
}

interface Grant {
  readonly agent: string
  readonly session: string
  readonly scope: DeviceGrantScope
  readonly expiresAt: number
}

/** A command in flight, with the chat whose grant started it: only that chat may cancel it. */
interface Running {
  readonly agent: string
  readonly session: string
  readonly exec: RunningDeviceExec
}

export interface UserDeviceAuthorityDeps {
  readonly deviceId: string
  readonly agents: Agents
  /** The shell `exec` spawns; null when none is installed. */
  readonly shell: () => string | null
  /** The spawn spec's host half. */
  readonly execHost: () => Pick<DeviceExecSpec, 'env' | 'isWindows' | 'spawnCwd'>
  readonly run: (spec: DeviceExecSpec) => RunningDeviceExec
  readonly now?: () => number
  /** A grant's secret (24 random bytes, base64url, as main). */
  readonly mintGrant?: () => string
}

const refuse = (message: string) => ({ ok: false, code: DEVICE_REFUSED, message }) as const
const notThis = () =>
  ({ ok: false, code: DEVICE_NOT_THIS, message: 'This window is a different device.' }) as const

/** *agents* with *agent* at *mode* (an agent back on the default is dropped). */
export function withAgentMode(agents: Agents, agent: UserDeviceAgent, mode: UserDeviceMode): Agents {
  const key = userDeviceAgentKey(agent)
  const others = Object.fromEntries(Object.entries(agents).filter(([k]) => k !== key))
  return mode === DEFAULT_USER_DEVICE_MODE ? others : { ...others, [key]: mode }
}

/** The machine a key (an agent's, or an unnamed agent's with a null profile) belongs to. */
const machineOfKey = (key: string): string | null => {
  let parsed: unknown
  try {
    parsed = JSON.parse(key)
  } catch {
    return null
  }
  return Array.isArray(parsed) && typeof parsed[0] === 'string' ? parsed[0] : null
}

const onMachine = (key: string, connection: string): boolean => machineOfKey(key) === (connection || 'local')

export class UserDeviceAuthority {
  readonly #deps: UserDeviceAuthorityDeps
  readonly #grants = new Map<string, Grant>()
  readonly #running = new Map<string, Running>()
  readonly #now: () => number
  readonly #mintGrant: () => string
  #agents: Agents

  constructor(deps: UserDeviceAuthorityDeps) {
    this.#deps = deps
    this.#agents = { ...deps.agents }
    this.#now = deps.now ?? Date.now
    this.#mintGrant = deps.mintGrant ?? (() => randomBytes(24).toString('base64url'))
  }

  get agents(): Agents {
    return { ...this.#agents }
  }

  modeFor(agent: UserDeviceAgent): UserDeviceMode {
    return agentUserDeviceMode(this.#agents, agent)
  }

  /**
   * A change revokes that agent's grants (and those of requests from its machine that named no agent,
   * judged by its strictest setting); Off also stops what they run.
   */
  setMode(agent: UserDeviceAgent, mode: UserDeviceMode): void {
    if (mode === this.modeFor(agent)) return
    const revoked = new Set([userDeviceAgentKey(agent), userDeviceAgentKey({ ...agent, profile: null })])
    this.#agents = withAgentMode(this.#agents, agent, mode)
    this.#revoke(key => revoked.has(key), mode === 'off')
  }

  /** The new saved table: agents that left it (deleted, renamed) lose their grants and running commands. */
  replaceAgents(agents: Agents, gone: Iterable<string>): void {
    const revoked = new Set(gone)
    this.#agents = { ...agents }
    this.#revoke(key => revoked.has(key), true)
  }

  /** A connection was removed or pointed elsewhere: every agent there loses setting, grants and commands. */
  forgetMachine(connection: string): Agents {
    this.#agents = Object.fromEntries(
      Object.entries(this.#agents).filter(([key]) => !onMachine(key, connection)),
    )
    this.#revoke(key => onMachine(key, connection), true)
    return this.agents
  }

  #revoke(revoked: (key: string) => boolean, stop: boolean): void {
    for (const [grant, entry] of this.#grants) if (revoked(entry.agent)) this.#grants.delete(grant)
    if (stop) for (const entry of this.#running.values()) if (revoked(entry.agent)) entry.exec.cancel()
  }

  /** At quit: every command this app runs is stopped. */
  cancelAll(): void {
    for (const { exec } of this.#running.values()) exec.cancel()
  }

  #foreign(deviceId: string): boolean {
    return deviceId !== this.#deps.deviceId
  }

  /** Off: denied. Always: a session grant now. Ask: the page shows the consent card. */
  authorize(
    deviceId: string,
    session: string,
    agent: UserDeviceAgent,
  ): UserDeviceAnswer<DeviceAuthorizeResult | { readonly ask: true }> {
    if (this.#foreign(deviceId)) return notThis()
    const mode = this.modeFor(agent)
    if (mode === 'off') return { ok: true, result: { denied: true, reason: 'off' } }
    if (mode === 'always') return { ok: true, result: this.#mint(agent, session, 'session') }
    return { ok: true, result: { ask: true } }
  }

  /** The person allowed the consent card. Refused once the agent's setting is Off. */
  grant(
    agent: UserDeviceAgent,
    session: string,
    scope: DeviceGrantScope,
  ): UserDeviceAnswer<DeviceAuthorizeResult> {
    if (this.modeFor(agent) === 'off') return refuse(TURNED_OFF)
    return { ok: true, result: this.#mint(agent, session, scope) }
  }

  #mint(agent: UserDeviceAgent, session: string, scope: DeviceGrantScope): DeviceAuthorizeResult {
    const grant = this.#mintGrant()
    const ttl = GRANT_TTL_S[scope]
    this.#grants.set(grant, {
      agent: userDeviceAgentKey(agent),
      session,
      scope,
      expiresAt: this.#now() + ttl * 1000,
    })
    return { grant, scope, expires_in_s: ttl }
  }

  /** Null when the grant lets `agent`'s chat `session` run; else why not. */
  #grantProblem(grant: string, agent: UserDeviceAgent, session: string): string | null {
    const entry = this.#grants.get(grant)
    if (entry === undefined) return 'Unknown grant: the user has not allowed this action.'
    if (entry.expiresAt <= this.#now()) {
      this.#grants.delete(grant)
      return 'The grant has expired.'
    }
    return entry.session === session && entry.agent === userDeviceAgentKey(agent)
      ? null
      : 'The grant belongs to another chat.'
  }

  async exec(
    params: ExecRequest,
    session: string,
    agent: UserDeviceAgent,
  ): Promise<UserDeviceAnswer<DeviceExecResult>> {
    if (this.#foreign(params.device_id)) return notThis()
    if (this.modeFor(agent) === 'off') return refuse(TURNED_OFF)
    const problem = this.#grantProblem(params.grant, agent, session)
    if (problem !== null) return refuse(problem)
    // The backend names each exec; a reused live id would orphan the first from cancel and Off.
    if (this.#running.has(params.exec_id)) return refuse('A command with this exec id is already running.')
    const shell = this.#deps.shell()
    const host = this.#deps.execHost()
    if (shell === null) {
      return { ok: false, code: DEVICE_CANNOT_RUN, message: host.isWindows ? GIT_BASH_NEEDED : BASH_NEEDED }
    }
    const timeoutS = Math.min(Math.max(params.timeout_s || DEFAULT_TIMEOUT_S, 1), MAX_TIMEOUT_S)
    const running = this.#deps.run({
      ...host,
      shell,
      command: params.command,
      cwd: params.cwd ?? null,
      login: params.login === true,
      stdin: params.stdin ?? null,
      timeoutMs: timeoutS * 1000,
    })
    this.#running.set(params.exec_id, { agent: userDeviceAgentKey(agent), session, exec: running })
    try {
      return { ok: true, result: await running.done }
    } finally {
      this.#running.delete(params.exec_id)
    }
  }

  cancel(
    deviceId: string,
    execId: string,
    session: string,
    agent: UserDeviceAgent,
  ): UserDeviceAnswer<{ readonly cancelled: boolean }> {
    if (this.#foreign(deviceId)) return notThis()
    const entry = this.#running.get(execId)
    const owned =
      entry !== undefined && entry.session === session && entry.agent === userDeviceAgentKey(agent)
    if (owned) entry.exec.cancel()
    return { ok: true, result: { cancelled: owned } }
  }

  release(
    deviceId: string,
    grant: string,
    session: string,
    agent: UserDeviceAgent,
  ): UserDeviceAnswer<{ readonly released: boolean }> {
    if (this.#foreign(deviceId)) return notThis()
    const entry = this.#grants.get(grant)
    const released =
      entry !== undefined && entry.session === session && entry.agent === userDeviceAgentKey(agent)
    if (released) this.#grants.delete(grant)
    return { ok: true, result: { released } }
  }
}
