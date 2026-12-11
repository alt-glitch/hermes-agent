/**
 * How an install made by the installer (a checkout pm set up; stamp `self`) updates: `hermes
 * update` owns the swap, since it must replace the code the app's backend runs from, and it can
 * only do that once the app is gone. So a check asks `hermes update --check --json`, and applying
 * starts `hermes update --desktop-handoff --desktop-pid <pid> --relaunch <app>` detached (it
 * outlives the app on purpose: it waits for this process to exit, updates, then starts the app
 * again) and quits. The two `hermes update` forms are an interface this app needs from the
 * `hermes update` owner (`notes/plans/desktop-main.md`, "Interfaces I need").
 */

import type { UpdateStatus } from '@hermes/desktop-ipc'
import { s } from '@hermes/desktop-ipc'
import type { Logger } from '../log.ts'
import type { UpdateMechanism } from './updater.ts'

export interface HandoffDeps {
  readonly current: string
  /** The `hermes` command, found when the update runs (an install may have moved it). */
  readonly hermes: () => string | null
  /** Runs `hermes` with args to completion (a registry child), returning its stdout. */
  readonly run: (command: string, args: readonly string[]) => Promise<{ code: number | null; stdout: string }>
  /** Starts `hermes` with args, detached from the app. */
  readonly runDetached: (command: string, args: readonly string[]) => void
  /** Notes the hand-off, so the next launch reports how it ended (`updates/report.ts`). */
  readonly recordHandoff: () => void
  readonly pid: number
  /** The executable and arguments that start this app again. */
  readonly relaunch: { readonly command: string; readonly args: readonly string[] }
  readonly quit: () => void
  readonly log: Logger
}

/** `hermes update --check --json`: `{"available": bool, "current": str, "latest": str | null}`. */
export function parseCheck(stdout: string): { available: boolean; latest: string | null } | null {
  const line = stdout.trim().split('\n').at(-1) ?? ''
  const parsed = s.parseJsonText(s.jsonObject, line)
  if (!parsed.ok) return null
  const value = parsed.value
  if (typeof value['available'] !== 'boolean') return null
  return {
    available: value['available'],
    latest: typeof value['latest'] === 'string' ? value['latest'] : null,
  }
}

export class HandoffMechanism implements UpdateMechanism {
  readonly #deps: HandoffDeps
  #latest: string | null = null

  constructor(deps: HandoffDeps) {
    this.#deps = deps
  }

  async check(): Promise<UpdateStatus> {
    const { current } = this.#deps
    const hermes = this.#deps.hermes()
    if (hermes === null)
      return { state: 'failed', current, code: 'check-failed', message: 'Hermes is not installed.' }
    const { code, stdout } = await this.#deps.run(hermes, ['update', '--check', '--json'])
    const result = code === 0 ? parseCheck(stdout) : null
    if (result === null) {
      return {
        state: 'failed',
        current,
        code: 'check-failed',
        message: '`hermes update --check` did not answer.',
      }
    }
    this.#latest = result.available ? (result.latest ?? 'a newer version') : null
    return this.#latest === null
      ? { state: 'idle', current, checkedAt: Date.now() }
      : { state: 'available', current, next: this.#latest, notes: null }
  }

  apply(): Promise<UpdateStatus> {
    const { current, relaunch } = this.#deps
    const hermes = this.#deps.hermes()
    if (hermes === null || this.#latest === null)
      return Promise.resolve({ state: 'idle', current, checkedAt: null })
    const args = [
      'update',
      '--desktop-handoff',
      '--desktop-pid',
      String(this.#deps.pid),
      '--relaunch',
      relaunch.command,
    ]
    // One token per argument: `hermes update`'s parser reads a separate value that starts with `-` (the
    // app's own `--profile`) as an option and refuses it.
    for (const arg of relaunch.args) args.push(`--relaunch-arg=${arg}`)
    try {
      this.#deps.runDetached(hermes, args)
    } catch (error) {
      return Promise.resolve({ state: 'failed', current, code: 'apply-failed', message: String(error) })
    }
    this.#deps.log.info('updates', 'handing the update to `hermes update`', { args })
    this.#deps.recordHandoff()
    this.#deps.quit()
    return Promise.resolve({ state: 'ready', current, next: this.#latest })
  }
}
