/**
 * The shared metrics the main process keeps for the renderer (`ipc/features/telemetry.ts`): the
 * once-per-launch startup time, and the consent-gated renderer-crash record the renderer drains
 * once a backend is attached (`main`'s `startup-latency-ipc.ts` and `renderer-crash-metrics.ts`).
 *
 * A crash is kept only when the crashed window's focused profile collects (each window reports
 * its profile and switch), tagged with a hash of that profile so only a window of the same profile
 * drains it, and that profile turning off drops only its records. At most 20 wait.
 */

import { createHash } from 'node:crypto'
import { mkdirSync, renameSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import type { HandlersOf, RendererCrashReason } from '@hermes/desktop-ipc'
import { s } from '@hermes/desktop-ipc'
import type { telemetryChannels } from '../ipc/features/telemetry.ts'
import { readJson } from './json-file.ts'

export const CRASH_FILE = 'renderer-crash-pending.json'
export const MAX_CRASHES = 20
const REASONS: Readonly<Record<string, RendererCrashReason>> = {
  crashed: 'crash',
  oom: 'oom',
  killed: 'killed',
}

const entrySchema = s.object({
  profile: s.string({ max: 64 }),
  reason: s.literal('crash', 'oom', 'killed', 'other'),
})
const fileSchema = s.array(entrySchema, { max: MAX_CRASHES })
type Entry = s.Infer<typeof entrySchema>

export const crashReason = (electron: string): RendererCrashReason => REASONS[electron] ?? 'other'

const profileKey = (profile: string): string =>
  createHash('sha256').update(profile).digest('hex').slice(0, 16)

export class Telemetry {
  readonly #file: string
  readonly #uptime: () => number
  #claimed = false
  /** Window id -> profile key, only for windows whose focused profile collects. */
  readonly #consent = new Map<number, string>()
  /** Profile key -> the window holding an unacknowledged take and how many records it took. */
  readonly #claims = new Map<string, { readonly windowId: number; readonly count: number }>()

  constructor(userData: string, uptime: () => number = () => process.uptime()) {
    this.#file = join(userData, CRASH_FILE)
    this.#uptime = uptime
  }

  /** Launch -> the first renderer that reached a backend, once per app launch (null after). */
  claimStartup(): number | null {
    if (this.#claimed) return null
    this.#claimed = true
    // The main process's uptime starts at Electron's launch, before any window or backend.
    return Math.max(0, Math.round(this.#uptime() * 1000))
  }

  setEnabled(windowId: number, profile: string, on: boolean): void {
    const key = profileKey(profile)
    if (on) {
      this.#consent.set(windowId, key)
      return
    }
    this.#consent.delete(windowId)
    this.#claims.delete(key)
    this.#write(this.#read().filter(entry => entry.profile !== key))
  }

  /** A window's renderer went away; a clean exit is a renderer shutting down, not a crash. */
  rendererGone(windowId: number, reason: string): void {
    const profile = this.#consent.get(windowId)
    if (profile === undefined || reason === 'clean-exit') return
    const entries = this.#read()
    if (entries.length >= MAX_CRASHES) return
    this.#write([...entries, { profile, reason: crashReason(reason) }])
  }

  take(windowId: number): { readonly reasons: readonly RendererCrashReason[] } | null {
    const profile = this.#consent.get(windowId)
    if (profile === undefined) return null
    const claim = this.#claims.get(profile)
    if (claim !== undefined && claim.windowId !== windowId) return null
    const reasons = this.#read()
      .filter(entry => entry.profile === profile)
      .map(entry => entry.reason)
    if (reasons.length === 0) return null
    this.#claims.set(profile, { windowId, count: reasons.length })
    return { reasons }
  }

  /** `sent` drops the records taken (keeping any recorded since); false keeps them for the next attach. */
  ack(windowId: number, sent: boolean): void {
    const found = [...this.#claims].find(([, claim]) => claim.windowId === windowId)
    if (found === undefined) return
    const [profile, claim] = found
    this.#claims.delete(profile)
    if (!sent) return
    let drop = claim.count
    this.#write(this.#read().filter(entry => entry.profile !== profile || drop-- <= 0))
  }

  #read(): Entry[] {
    return [...(readJson(this.#file, fileSchema) ?? [])]
  }

  #write(entries: readonly Entry[]): void {
    mkdirSync(dirname(this.#file), { recursive: true })
    const temporary = `${this.#file}.${process.pid}.tmp`
    writeFileSync(temporary, `${JSON.stringify(entries)}\n`, 'utf8')
    renameSync(temporary, this.#file)
  }
}

export const telemetryHandlers = (telemetry: Telemetry): HandlersOf<typeof telemetryChannels> => ({
  'telemetry.startup.claim': () => telemetry.claimStartup(),
  'telemetry.setEnabled': ({ profile, on }, caller) => telemetry.setEnabled(caller.windowId, profile, on),
  'telemetry.crash.take': (_params, caller) => telemetry.take(caller.windowId),
  'telemetry.crash.ack': ({ sent }, caller) => telemetry.ack(caller.windowId, sent),
})
