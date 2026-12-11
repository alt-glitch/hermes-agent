/**
 * Start-at-login for this computer's gateway (`ipc/features/gateway.ts`), through the CLI of the
 * `hermes` this app runs: `gateway service-status --json` to read, `gateway install
 * --start-on-login --no-start-now` to turn it on, and `gateway uninstall --decline --keep-running`
 * to turn it off. Every run is a short-lived child in the registry, so a quit stops it.
 *
 * The CLI owns the unit files and the user's recorded choice; this module only asks it, and never
 * trusts that a command which exited 0 changed anything: it re-reads the state and reports that.
 */

import type { GatewayServiceResult, GatewayServiceStatus, HandlersOf } from '@hermes/desktop-ipc'
import { s } from '@hermes/desktop-ipc'
import type { gatewayServiceChannels } from '../ipc/features/gateway.ts'
import type { Captured, TargetKind } from './backend.ts'
import { lastLine, runCaptured } from './backend.ts'
import type { ChildRegistry } from './children.ts'
import type { Located } from './locate.ts'
import type { Logger } from './log.ts'

/** No local Hermes, a CLI without `service-status`, or a target that is not this device. */
export const UNSUPPORTED: GatewayServiceStatus = Object.freeze({
  available: false,
  backend: null,
  installed: false,
  enabled: false,
  choice: null,
  managed: false,
  reason: 'unsupported',
})

// The service commands act on the root profile's gateway, whichever profile a window shows.
const GATEWAY = ['--profile', 'default', 'gateway'] as const

interface Command {
  readonly label: string
  readonly args: readonly string[]
}
const STATUS: Command = {
  label: 'hermes gateway service-status',
  args: [...GATEWAY, 'service-status', '--json'],
}
const ENABLE: Command = {
  label: 'hermes gateway install',
  // --no-start-now: the gateway the app already runs keeps running; a second one would fight its lock.
  args: [...GATEWAY, 'install', '--start-on-login', '--no-start-now'],
}
const DISABLE: Command = {
  label: 'hermes gateway uninstall --keep-running',
  // --keep-running: only login startup goes; the live gateway and its chats stay.
  args: [...GATEWAY, 'uninstall', '--decline', '--keep-running'],
}
// Nothing installed to remove: record the decline only, so the offer is not made again.
const DECLINE: Command = {
  label: 'hermes gateway install --decline',
  args: [...GATEWAY, 'install', '--decline'],
}

/** Reading only looks at files; installing may write a unit and wait on launchctl or systemctl. */
export const TIMEOUTS = { statusMs: 20_000, changeMs: 90_000 } as const

const NOT_INSTALLED = 'Hermes is not installed on this computer'
const NOT_LOCAL = "Refused start-at-login access: this window is not connected to this computer's gateway"
// A CLI without `service-status`: exit 2 from one that predates it (Hermes' parser names the
// unknown command; argparse's wording covers older builds), or exit 69 from a rewrite build that
// has not built it yet. Any other failure is real and gets Retry, not "unsupported".
const WITHOUT_SERVICE_STATUS: Readonly<Record<number, RegExp>> = {
  2: /'service-status' is not a `[^`]*` command|invalid choice|unrecognized arguments/i,
  69: /`hermes gateway service-status` is not in this build of Hermes yet/,
}

const BACKENDS = [
  'launchd',
  'systemd',
  'windows',
] as const satisfies readonly GatewayServiceStatus['backend'][]
const CHOICES = ['install', 'decline'] as const satisfies readonly GatewayServiceStatus['choice'][]

const oneOf = <const V extends readonly string[]>(allowed: V, value: unknown): V[number] | null =>
  s.isOneOf(allowed, value) ? value : null

/** The last JSON object line of `service-status --json`, or null when it is not one. */
export function parseServiceStatus(stdout: string): GatewayServiceStatus | null {
  const line = stdout
    .split(/\r?\n/)
    .map(l => l.trim())
    .findLast(l => l.startsWith('{'))
  const parsed = line === undefined ? null : s.parseJsonText(s.jsonObject, line)
  if (parsed === null || !parsed.ok) return null
  const r = parsed.value
  if (typeof r['available'] !== 'boolean' || typeof r['installed'] !== 'boolean') return null
  return {
    available: r['available'],
    backend: oneOf(BACKENDS, r['backend']),
    installed: r['installed'],
    // A CLI from before `enabled` existed never left an installed unit disabled.
    enabled: typeof r['enabled'] === 'boolean' ? r['enabled'] : r['installed'],
    choice: oneOf(CHOICES, r['choice']),
    managed: r['managed'] === true,
    reason: typeof r['reason'] === 'string' && r['reason'] !== '' ? r['reason'] : null,
  }
}

/** Why a run did not succeed, in words for Settings; null when it exited 0. */
function failureOf(label: string, run: Captured): string | null {
  if (run.kind === 'refused') return run.message
  if (run.kind === 'timeout') return `${label} timed out`
  if (run.code === 0) return null
  const detail = lastLine(run.stderr)
  return `${label} failed (exit ${run.code ?? 'by signal'})${detail === null ? '' : `: ${detail}`}`
}

export interface GatewayServiceDeps {
  readonly children: ChildRegistry
  readonly log: Logger
  readonly locate: () => Located | null
  readonly env: NodeJS.ProcessEnv
  /** The kind of target windows dial now: only `local` is this computer. */
  readonly targetKind: () => TargetKind
  readonly broadcast: (status: GatewayServiceStatus) => void
  readonly timeouts?: { readonly statusMs: number; readonly changeMs: number }
}

export class GatewayService {
  readonly #deps: GatewayServiceDeps
  readonly #timeouts: { readonly statusMs: number; readonly changeMs: number }
  /** The last change; a read or the next change waits for it. Never rejects. */
  #pending: Promise<unknown> = Promise.resolve()

  constructor(deps: GatewayServiceDeps) {
    this.#deps = deps
    this.#timeouts = deps.timeouts ?? TIMEOUTS
  }

  status(): Promise<GatewayServiceResult> {
    return this.#pending.then(() => this.#read())
  }

  set(enabled: boolean): Promise<GatewayServiceResult> {
    const change = this.#pending.then(() => this.#apply(enabled))
    this.#pending = change.catch(() => undefined)
    return change
  }

  handlers(): HandlersOf<typeof gatewayServiceChannels> {
    return {
      'gatewayService.status': () => this.status(),
      'gatewayService.set': ({ enabled }) => this.set(enabled),
    }
  }

  /** Where `hermes` is, or the answer to give when the switch cannot apply here. */
  #hermes(): { readonly command: string } | { readonly unsupported: string } {
    if (this.#deps.targetKind() !== 'local') return { unsupported: NOT_LOCAL }
    const located = this.#deps.locate()
    return located === null ? { unsupported: NOT_INSTALLED } : located
  }

  async #read(): Promise<GatewayServiceResult> {
    const hermes = this.#hermes()
    if ('unsupported' in hermes) return { ok: true, status: UNSUPPORTED }
    const run = await this.#run(hermes.command, STATUS, this.#timeouts.statusMs)
    if (run.kind === 'exited' && WITHOUT_SERVICE_STATUS[run.code ?? -1]?.test(run.stderr) === true) {
      this.#deps.log.info('gateway-service', 'this hermes has no service-status', {
        stderr: lastLine(run.stderr),
      })
      return { ok: true, status: UNSUPPORTED }
    }
    const failure = failureOf(STATUS.label, run)
    if (failure !== null) return { ok: false, message: failure, status: null }
    const status = parseServiceStatus(run.kind === 'exited' ? run.stdout : '')
    if (status === null) {
      return { ok: false, message: `${STATUS.label} returned an unreadable status`, status: null }
    }
    return { ok: true, status }
  }

  async #apply(enabled: boolean): Promise<GatewayServiceResult> {
    const hermes = this.#hermes()
    if ('unsupported' in hermes) return { ok: false, message: hermes.unsupported, status: UNSUPPORTED }
    let command = ENABLE
    if (!enabled) {
      const current = await this.#read()
      if (!current.ok) return current
      // A unit that exists but is disabled is still removed, so nothing is left to re-enable it.
      command = current.status.installed || current.status.enabled ? DISABLE : DECLINE
    }
    const failure = failureOf(
      command.label,
      await this.#run(hermes.command, command, this.#timeouts.changeMs),
    )
    if (failure !== null) {
      this.#deps.log.warn('gateway-service', failure)
      return { ok: false, message: failure, status: null }
    }
    const next = await this.#read()
    if (!next.ok) return next
    // Every window learns the state the machine is actually in, even when the change did not land.
    this.#deps.broadcast(next.status)
    if (next.status.enabled === enabled) return next
    const message = `Start at login is still ${next.status.enabled ? 'on' : 'off'} after trying to turn it ${enabled ? 'on' : 'off'}`
    this.#deps.log.warn('gateway-service', message)
    return { ok: false, message, status: next.status }
  }

  #run(command: string, { label, args }: Command, timeoutMs: number): Promise<Captured> {
    return runCaptured(this.#deps.children, label, command, args, { env: this.#deps.env, timeoutMs })
  }
}
