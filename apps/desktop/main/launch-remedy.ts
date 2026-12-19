/**
 * Recovery from a launch that cannot render: the GPU process dying while the app starts, a
 * sandbox that cannot start its children, or launches that end before any window shows. One
 * table of remedies and one record (`launch-remedy.json` in the user-data dir) replace the four
 * separate ladders of the old app:
 *
 * | signal | remedy |
 * |---|---|
 * | the GPU process dies while booting (or within a minute of the first window) | `--use-angle=swiftshader` on NVIDIA, else `--disable-gpu` |
 * | a child fails to launch (the sandbox) | `--no-sandbox` |
 * | two launches in a row end before a window shows | the next untried of `--disable-gpu`, `--no-sandbox` |
 *
 * A remedy sticks for this app version only: an update tries the GPU and the sandbox again. One
 * process relaunches at most once, whatever happens after. A GPU death after the grace is the
 * GPU process restarting at run time (a driver reset, the OOM killer), which Chromium recovers
 * from itself: it never pins software rendering. `HERMES_DESKTOP_DISABLE_GPU=1` turns the GPU
 * off for the launch, `=0` keeps it on whatever happens; a remote display turns it off.
 *
 * `plan()` and `LaunchRemedy.on()` are pure transitions over the record; entry and app apply them.
 */

import { renameSync, writeFileSync } from 'node:fs'
import { s } from '@hermes/desktop-ipc'
import type { Switch } from './desktop-config.ts'
import { readJson } from './json-file.ts'

const REMEDIES = ['disable-gpu', 'no-sandbox', 'swiftshader'] as const
export type Remedy = (typeof REMEDIES)[number]

export const SWITCH: Readonly<Record<Remedy, Switch>> = {
  'disable-gpu': { name: 'disable-gpu' },
  'no-sandbox': { name: 'no-sandbox' },
  swiftshader: { name: 'use-angle', value: 'swiftshader' },
}

/** What the user-data file holds. */
export interface RemedyRecord {
  readonly version: string
  readonly remedies: readonly Remedy[]
  /** Launches started since the last one that showed a window (this one included). */
  readonly unrevealed: number
}

export interface LaunchFacts {
  readonly platform: NodeJS.Platform
  readonly version: string
  readonly nvidia: boolean
  /** `HERMES_DESKTOP_DISABLE_GPU`: `off` turns the GPU off, `on` keeps it on, null decides. */
  readonly gpu: 'off' | 'on' | null
  readonly remoteDisplay: boolean
  /** Switches already on the command line. */
  readonly argv: readonly string[]
}

export const GPU_GRACE_MS = 60_000
const ABORTS_BEFORE_REMEDY = 2
const ABORT_LADDER: readonly Remedy[] = ['disable-gpu', 'no-sandbox']

export interface Plan {
  /** The record to write before anything else, so a crash from here on is counted. */
  readonly record: RemedyRecord
  readonly switches: readonly Switch[]
  /** `--no-sandbox` must be on the command line itself: relaunch with it before opening anything. */
  readonly relaunchWith: readonly string[] | null
  readonly reason: string | null
}

const gpuRemedies = (facts: LaunchFacts): readonly Remedy[] =>
  facts.gpu === 'on' ? [] : facts.nvidia ? ['swiftshader', 'disable-gpu'] : ['disable-gpu']

/** What this launch starts with, from the last record. */
export function plan(saved: RemedyRecord | null, facts: LaunchFacts): Plan {
  const current = saved !== null && saved.version === facts.version ? saved : null
  let remedies = current?.remedies ?? []
  let reason: string | null = null
  if ((current?.unrevealed ?? 0) >= ABORTS_BEFORE_REMEDY) {
    const next = ABORT_LADDER.find(
      remedy => !remedies.includes(remedy) && (remedy !== 'disable-gpu' || facts.gpu !== 'on'),
    )
    if (next !== undefined) {
      remedies = [...remedies, next]
      reason = `${current?.unrevealed ?? 0} launches ended before a window showed`
    }
  }
  const record: RemedyRecord = {
    version: facts.version,
    remedies,
    unrevealed: reason === null ? (current?.unrevealed ?? 0) + 1 : 1,
  }
  const active = new Set(remedies.filter(remedy => facts.gpu !== 'on' || remedy === 'no-sandbox'))
  if (facts.gpu === 'off' || (facts.remoteDisplay && facts.gpu !== 'on')) active.add('disable-gpu')
  const switches = [...active].map(remedy => SWITCH[remedy])
  const sandboxed = !facts.argv.includes('--no-sandbox')
  const relaunchWith =
    facts.platform === 'linux' && active.has('no-sandbox') && sandboxed ? ['--no-sandbox'] : null
  return { record, switches, relaunchWith, reason }
}

export type Signal =
  | { readonly kind: 'gpu-gone'; readonly atMs: number }
  | { readonly kind: 'launch-failed' }
  | { readonly kind: 'revealed'; readonly atMs: number }
  | { readonly kind: 'quit' }

export interface Outcome {
  readonly record: RemedyRecord
  /** Relaunch now, with these remedies in force; at most once per process. */
  readonly relaunch: { readonly remedy: Remedy; readonly reason: string } | null
}

/** One process's view: the record and whether this process already asked to relaunch. */
export class LaunchRemedy {
  readonly #facts: LaunchFacts
  #record: RemedyRecord
  #revealedAt: number | null = null
  #relaunching = false

  constructor(record: RemedyRecord, facts: LaunchFacts) {
    this.#record = record
    this.#facts = facts
  }

  get record(): RemedyRecord {
    return this.#record
  }

  on(signal: Signal): Outcome {
    if (this.#relaunching) return { record: this.#record, relaunch: null }
    switch (signal.kind) {
      case 'revealed':
        this.#revealedAt ??= signal.atMs
        return this.#keep({ ...this.#record, unrevealed: 0 })
      case 'quit':
        return this.#keep({ ...this.#record, unrevealed: 0 })
      case 'launch-failed':
        return this.#add('no-sandbox', 'a child process could not start (the sandbox)')
      case 'gpu-gone': {
        const late = this.#revealedAt !== null && signal.atMs - this.#revealedAt > GPU_GRACE_MS
        if (late) return this.#keep(this.#record)
        const remedy = gpuRemedies(this.#facts).find(candidate => !this.#record.remedies.includes(candidate))
        return remedy === undefined
          ? this.#keep(this.#record)
          : this.#add(remedy, 'the GPU process died while the app started')
      }
    }
  }

  #keep(record: RemedyRecord): Outcome {
    this.#record = record
    return { record, relaunch: null }
  }

  #add(remedy: Remedy, reason: string): Outcome {
    if (this.#record.remedies.includes(remedy)) return this.#keep(this.#record)
    this.#relaunching = true
    this.#record = { ...this.#record, remedies: [...this.#record.remedies, remedy], unrevealed: 0 }
    return { record: this.#record, relaunch: { remedy, reason } }
  }
}

/** Parses the user-data file; anything unexpected reads as no record. */
export function parseRecord(value: unknown): RemedyRecord | null {
  if (!s.isRecord(value)) return null
  const { version, remedies, unrevealed } = value
  if (typeof version !== 'string' || !Array.isArray(remedies)) return null
  return {
    version,
    remedies: remedies.filter((remedy): remedy is Remedy => s.isOneOf(REMEDIES, remedy)),
    unrevealed: typeof unrevealed === 'number' && Number.isInteger(unrevealed) ? Math.max(0, unrevealed) : 0,
  }
}

/**
 * Why this session's display is not this machine's (no GPU worth trying), or null (main's
 * `detectRemoteDisplay`; the page says it once per launch). Linux: started from SSH, which can
 * forward the display (only there: macOS and Windows apps inherit SSH variables while showing
 * locally, main eb49b8920a), a DISPLAY with a host part (`localhost:10.0`; a local server is
 * `:0`; WSLg is local), or an xrdp session; Windows: a Remote Desktop session.
 */
export function remoteDisplayReason(platform: NodeJS.Platform, env: NodeJS.ProcessEnv): string | null {
  const set = (name: string): boolean => (env[name] ?? '') !== ''
  if (platform === 'linux') {
    if (set('SSH_CONNECTION') || set('SSH_CLIENT') || set('SSH_TTY')) return 'ssh-session'
    const display = env['DISPLAY'] ?? ''
    if (display.includes(':') && display.split(':')[0] !== '') return `x11-forwarding (DISPLAY=${display})`
    if (set('XRDP_SESSION')) return 'xrdp (XRDP_SESSION)'
  }
  const session = env['SESSIONNAME'] ?? ''
  if (platform === 'win32' && /^rdp-/i.test(session)) return `rdp (SESSIONNAME=${session})`
  return null
}

export const isRemoteDisplay = (platform: NodeJS.Platform, env: NodeJS.ProcessEnv): boolean =>
  remoteDisplayReason(platform, env) !== null

export const REMEDY_FILE = 'launch-remedy.json'

export function readRecord(path: string): RemedyRecord | null {
  return parseRecord(readJson(path, s.unknown))
}

/** Synchronous: it runs before `ready` and must be on disk before anything can crash. */
export function writeRecord(path: string, record: RemedyRecord): void {
  try {
    writeFileSync(`${path}.tmp`, `${JSON.stringify(record)}\n`)
    renameSync(`${path}.tmp`, path)
  } catch {
    // A record that cannot be written costs only the recovery, never the launch.
  }
}
