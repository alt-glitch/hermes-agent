/**
 * Telling the user how an update the app handed to `hermes update` ended.
 *
 * The hand-off runs after the app has quit, with no window of its own, so the next launch is the
 * only place its result can be shown (`main` `update-handoff-report.ts`: "previously a failed
 * detached update was indistinguishable from nothing happened"). Before quitting, the app records
 * when it handed off (`update-handoff.json` in the user-data folder). On the next launch it reads
 * the receipt `hermes update` wrote for that run (`<home>/logs/update_receipts/`, `main`'s schema 1:
 * `argv`, `started_at`, `outcome`, `exit_code`, `steps[{name, ok, detail}]`), reports it once,
 * and forgets the record: success is a log line, a failure a dialog in `main`'s words with its
 * three ways out (try again, open the log, close).
 */

import { readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import type { Logger } from './log.ts'

const RECORD = 'update-handoff.json'
/** A hand-off with no receipt after this long never ran (it could not start): forget it. */
const GIVE_UP_MS = 60 * 60_000
/** The receipt's clock is whole seconds; the record's is not. */
const SLACK_S = 5

export const handoffLog = (home: string): string => join(home, 'logs', 'desktop-update-handoff.log')

export function recordHandoff(userData: string, pid: number, now = Date.now()): void {
  writeFileSync(join(userData, RECORD), `${JSON.stringify({ startedAt: now, pid })}\n`)
}

export interface HandoffOutcome {
  readonly ok: boolean
  /** What failed, in the updater's words (the failed step's detail), or null. */
  readonly detail: string | null
}

interface Receipt {
  readonly argv?: unknown
  readonly started_at?: unknown
  readonly outcome?: unknown
  readonly exit_code?: unknown
  readonly steps?: unknown
}

/** The newest finished `--desktop-handoff` receipt started after `since` (Unix ms), or null. */
export function handoffOutcome(home: string, since: number): HandoffOutcome | null {
  const folder = join(home, 'logs', 'update_receipts')
  let names: string[]
  try {
    names = readdirSync(folder).filter(name => name.startsWith('update_') && name.endsWith('.json'))
  } catch {
    return null
  }
  for (const name of names.toSorted().toReversed()) {
    let receipt: Receipt
    try {
      receipt = JSON.parse(readFileSync(join(folder, name), 'utf8')) as Receipt
    } catch {
      continue
    }
    const started = Date.parse(String(receipt.started_at ?? ''))
    const handoff = Array.isArray(receipt.argv) && receipt.argv.includes('--desktop-handoff')
    if (!handoff || !Number.isFinite(started) || started < since - SLACK_S * 1000) continue
    if (receipt.outcome === 'running') return null
    const steps = Array.isArray(receipt.steps) ? (receipt.steps as { ok?: unknown; detail?: unknown }[]) : []
    const failed = steps.findLast(step => step.ok === false)
    const ok = receipt.outcome === 'success'
    return {
      ok,
      detail: ok
        ? null
        : typeof failed?.detail === 'string' && failed.detail !== ''
          ? failed.detail
          : `hermes update exited with ${String(receipt.exit_code ?? 'an error')}`,
    }
  }
  return null
}

export interface ReportDeps {
  readonly userData: string
  readonly home: string
  readonly log: Logger
  readonly now: () => number
  /** Shows the failure; resolves with the button index (0 try again, 1 open log, 2 close). */
  readonly ask: (options: {
    readonly type: 'error'
    readonly title: string
    readonly message: string
    readonly detail: string
    readonly buttons: string[]
    readonly defaultId: number
    readonly cancelId: number
    readonly noLink: boolean
  }) => Promise<number>
  readonly openUpdates: () => void
  readonly reveal: (path: string) => void
}

/** Reports the last hand-off once, if this launch follows one. */
export async function reportHandoff(deps: ReportDeps): Promise<void> {
  const path = join(deps.userData, RECORD)
  let since: number
  try {
    since = Number((JSON.parse(readFileSync(path, 'utf8')) as { startedAt?: unknown }).startedAt)
  } catch {
    return
  }
  const outcome = Number.isFinite(since) ? handoffOutcome(deps.home, since) : null
  if (outcome === null) {
    if (!Number.isFinite(since) || deps.now() - since > GIVE_UP_MS) {
      deps.log.warn('updates', 'a handed-off update left no receipt; forgetting it')
      rmSync(path, { force: true })
    }
    return
  }
  rmSync(path, { force: true })
  if (outcome.ok) {
    deps.log.info('updates', 'the handed-off update finished OK')
    return
  }
  deps.log.warn('updates', 'the handed-off update FAILED', { detail: outcome.detail })
  const answer = await deps.ask({
    type: 'error',
    title: 'Hermes update',
    message: 'Hermes couldn’t finish updating',
    detail:
      'You’re still on the previous version and can keep using it. Try the update again, or open the update log to report the problem.' +
      `\n\nDetails: ${outcome.detail ?? ''}`,
    buttons: ['Try again', 'Open log', 'Close'],
    defaultId: 0,
    cancelId: 2,
    noLink: true,
  })
  if (answer === 0) deps.openUpdates()
  else if (answer === 1) deps.reveal(handoffLog(deps.home))
}
