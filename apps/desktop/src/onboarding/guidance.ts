/**
 * Which splash greets a first launch (main `lib/existing-user.ts`, `store/rename-splash.ts`,
 * `store/first-time-splash.ts`, `app/discovery/splash-layer.tsx`): someone who used Hermes before (a
 * chat, a second agent or a routine is prior use) meets "Hermes got a new look", someone new meets
 * "Welcome to Hermes". The verdict waits for the machine to answer; main also waits for its onboarding
 * chat run and setup guide, which this version does not have, and never for the provider setup card
 * (main draws the splash under it). Each splash has its own topic in the guidance ledger
 * (`hermes.desktop.guidance.v1`, main's `renameSplash` / `firstTimeSplash`):
 *
 * - The verdict settles the rename topic first: `fresh` marks it `not_applicable` (a new install never
 *   gets it, even after it gains chats), `existing` opens it.
 * - The first-time splash opens for a `fresh` verdict or a recorded newcomer (`renameSplash:
 *   not_applicable`), so a newcomer who left without closing it still gets it after a first chat;
 *   anyone else has it marked `not_applicable`.
 * - Only a close marks a splash `seen`: a window that quits while one is up shows it again next launch.
 * - The tray offers a splash again once it is `seen`.
 */

import { isJsonObject, parseJson } from '@hermes/wire'

/** The machine's guidance ledger (main `hermes.desktop.guidance.v1`): one mark per topic. */
export const LEDGER_KEY = 'hermes.desktop.guidance.v1'

export interface Evidence {
  readonly chats: number
  /** Every agent the machine lists, the default one included. */
  readonly agents: number
  readonly routines: number
}

export type Verdict = 'existing' | 'fresh'

export const verdictOf = ({ chats, agents, routines }: Evidence): Verdict =>
  chats > 0 || agents > 1 || routines > 0 ? 'existing' : 'fresh'

export type Splash = 'rename' | 'first-time'
type Mark = 'seen' | 'not_applicable'
const TOPIC: Readonly<Record<Splash, string>> = { rename: 'renameSplash', 'first-time': 'firstTimeSplash' }

export const ledgerOf = (raw: string | undefined): Readonly<Record<string, unknown>> => {
  const ledger = parseJson(raw ?? '')
  return isJsonObject(ledger) ? ledger : {}
}

/** A topic's mark; anything else stored there (main's sanitize) is no mark. */
const markOf = (ledger: Readonly<Record<string, unknown>>, splash: Splash): Mark | null => {
  const value = ledger[TOPIC[splash]]
  return value === 'seen' || value === 'not_applicable' ? value : null
}

/** The ledger with one splash's mark set, every other topic untouched. */
export const withSplashMark = (raw: string | undefined, splash: Splash, mark: Mark): string =>
  JSON.stringify({ ...ledgerOf(raw), [TOPIC[splash]]: mark })

/** Both topics decided: no verdict can open anything. */
export const splashesSettled = (raw: string | undefined): boolean => {
  const ledger = ledgerOf(raw)
  return markOf(ledger, 'rename') !== null && markOf(ledger, 'first-time') !== null
}

/** The tray offers a splash again only once it has been seen. */
export const reopenable = (raw: string | undefined, splash: Splash): boolean =>
  markOf(ledgerOf(raw), splash) === 'seen'

/**
 * Settle both splashes on a verdict, rename first (its `fresh` mark records the newcomer the
 * first-time splash reads). Returns the splash to open (at most one) and the ledger to store, null
 * when nothing changed.
 */
export const considerSplashes = (
  raw: string | undefined,
  verdict: Verdict,
): { readonly open: Splash | null; readonly ledger: string | null } => {
  let ledger: Record<string, unknown> = { ...ledgerOf(raw) }
  let open: Splash | null = null
  if (markOf(ledger, 'rename') === null) {
    if (verdict === 'fresh') ledger = { ...ledger, [TOPIC.rename]: 'not_applicable' }
    else open = 'rename'
  }
  if (markOf(ledger, 'first-time') === null) {
    const newcomer = markOf(ledger, 'rename') === 'not_applicable'
    if (verdict === 'fresh' || newcomer) open = 'first-time'
    else ledger = { ...ledger, [TOPIC['first-time']]: 'not_applicable' }
  }
  const next = JSON.stringify(ledger)
  return { open, ledger: next === JSON.stringify(ledgerOf(raw)) ? null : next }
}

/** The splash over the chat area and why it is there: it showed itself, or the tray reopened it. */
export interface ShownSplash {
  readonly kind: Splash
  readonly reason: 'shown' | 'reopened'
}
