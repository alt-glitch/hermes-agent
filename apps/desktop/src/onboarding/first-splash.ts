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

import { isJsonObject, parseJson, type WireClient } from '@hermes/wire'
import { useEffect } from 'react'
import { useStore } from '../core/react'

import { useServices } from '../app/services'
import { LEDGER_KEY } from '../telemetry/consent'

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

const ledgerOf = (raw: string | undefined): Readonly<Record<string, unknown>> => {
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

const evidence = async (client: WireClient, home: string): Promise<Evidence> => {
  const [chats, profiles, routines] = await Promise.all([
    client.call('sessions.list', { profile: home, limit: 1 }),
    client.call('profiles.list'),
    client.call('cron.list'),
  ])
  return { chats: chats.sessions.length, agents: profiles.profiles.length, routines: routines.jobs.length }
}

/** The splash over the chat area and why it is there: it showed itself, or the tray reopened it. */
export interface ShownSplash {
  readonly kind: Splash
  readonly reason: 'shown' | 'reopened'
}

/** Open the first launch's splash once the machine's first settled look decides it, and mark a
 *  splash `seen` whenever it closes (any close: its buttons, Escape, a click in the nav). */
export const useSplashTriggers = (): void => {
  const { backends, prefs, writePrefs, splash } = useServices()
  useEffect(() => {
    if (splashesSettled(prefs.get()[LEDGER_KEY])) return
    let live = true
    const decide = (found: Evidence): void => {
      if (!live) return
      const { open, ledger } = considerSplashes(prefs.get()[LEDGER_KEY], verdictOf(found))
      // The decision is stored before the splash shows, so a quit while it is up keeps it.
      const before = prefs.get()[LEDGER_KEY] ?? null
      const stored =
        ledger === null
          ? Promise.resolve()
          : writePrefs({ [LEDGER_KEY]: ledger }, { [LEDGER_KEY]: before }).catch(() => undefined)
      const showIt = (): void => {
        if (live && open !== null && splash.get() === null) splash.set({ kind: open, reason: 'shown' })
      }
      void stored.then(showIt)
    }
    // A backend that cannot answer yet decides nothing: the next launch looks again.
    const undecided = (): void => {}
    void backends
      .client()
      .then(client => evidence(client, backends.home()))
      .then(decide, undecided)
    return () => {
      live = false
    }
  }, [backends, prefs, splash, writePrefs])
  useEffect(() => {
    let previous = splash.get()
    return splash.subscribe(() => {
      const next = splash.get()
      if (previous !== null && next?.kind !== previous.kind) {
        const before = prefs.get()[LEDGER_KEY] ?? null
        const ledger = withSplashMark(before ?? undefined, previous.kind, 'seen')
        void writePrefs({ [LEDGER_KEY]: ledger }, { [LEDGER_KEY]: before }).catch(() => undefined)
      }
      previous = next
    })
  }, [prefs, splash, writePrefs])
}

/** The splash the tray can reopen (main notification-tray.tsx: a returning user's rename splash, else
 *  a newcomer's welcome), once it has been seen; null before. */
export const useReopenableSplash = (): Splash | null => {
  const { prefs } = useServices()
  const raw = useStore(prefs, values => values[LEDGER_KEY])
  return reopenable(raw, 'rename') ? 'rename' : reopenable(raw, 'first-time') ? 'first-time' : null
}
