/**
 * Which guide greets a first launch (main `lib/existing-user.ts`, `store/rename-splash.ts`,
 * `store/first-time-splash.ts`): someone who used Hermes before (a chat, a second agent or a routine
 * is prior use) meets "Hermes got a new look", someone new meets "Welcome to Hermes". The answer
 * waits for the first-run provider setup to settle (its outcome is not prior use) and is decided
 * once per machine in the guidance ledger (`hermes.desktop.guidance.v1`, main's topics
 * `renameSplash` / `firstTimeSplash`); the tray reopens either guide at will.
 */

import { isJsonObject, parseJson, type WireClient } from '@hermes/wire'
import { useEffect } from 'react'

import { useServices } from '../app/services'
import type { Guide } from '../menus/introduction'
import { LEDGER_KEY, useOnboardingSettled } from '../telemetry/consent'

export interface Evidence {
  readonly chats: number
  /** Every agent the machine lists, the default one included. */
  readonly agents: number
  readonly routines: number
}

export type Verdict = 'existing' | 'fresh'

export const verdictOf = ({ chats, agents, routines }: Evidence): Verdict =>
  chats > 0 || agents > 1 || routines > 0 ? 'existing' : 'fresh'

type Mark = 'seen' | 'not_applicable'

const readMark = (value: unknown): Mark | null =>
  value === 'seen' || value === 'not_applicable' ? value : null

const marks = (
  raw: string | undefined,
): { readonly rename: Mark | null; readonly firstTime: Mark | null } => {
  const ledger = parseJson(raw ?? '')
  return isJsonObject(ledger)
    ? { rename: readMark(ledger['renameSplash']), firstTime: readMark(ledger['firstTimeSplash']) }
    : { rename: null, firstTime: null }
}

/** The guide this launch opens and the ledger it leaves, or null when both are decided. Main: a
 *  verdict marks the other topic `not_applicable` for good, so a newcomer's later chats never make
 *  them an "existing" user. */
export const firstSplash = (
  raw: string | undefined,
  verdict: Verdict,
): { readonly guide: Guide; readonly ledger: string } | null => {
  const { rename, firstTime } = marks(raw)
  if (rename !== null && firstTime !== null) return null
  const ledger = parseJson(raw ?? '')
  const base = isJsonObject(ledger) ? ledger : {}
  if (verdict === 'existing') {
    if (rename !== null) return null
    return {
      guide: 'rename',
      ledger: JSON.stringify({
        ...base,
        renameSplash: 'seen',
        firstTimeSplash: firstTime ?? 'not_applicable',
      }),
    }
  }
  if (firstTime !== null || rename === 'seen') return null
  return {
    guide: 'first-time',
    ledger: JSON.stringify({ ...base, renameSplash: 'not_applicable', firstTimeSplash: 'seen' }),
  }
}

const evidence = async (client: WireClient, home: string): Promise<Evidence> => {
  const [chats, profiles, routines] = await Promise.all([
    client.call('sessions.list', { profile: home, limit: 1 }),
    client.call('profiles.list'),
    client.call('cron.list'),
  ])
  return { chats: chats.sessions.length, agents: profiles.profiles.length, routines: routines.jobs.length }
}

/** Open the first launch's guide once the machine's first settled look decides it. */
export const useFirstSplash = (show: (guide: Guide) => void): void => {
  const { backends, prefs, writePrefs } = useServices()
  const settled = useOnboardingSettled()
  useEffect(() => {
    if (!settled) return
    const raw = prefs.get()[LEDGER_KEY]
    const { rename, firstTime } = marks(raw)
    if (rename !== null && firstTime !== null) return
    let live = true
    const decide = (found: Evidence): void => {
      const next = live ? firstSplash(prefs.get()[LEDGER_KEY], verdictOf(found)) : null
      if (next === null) return
      void writePrefs({ [LEDGER_KEY]: next.ledger })
      show(next.guide)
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
  }, [backends, prefs, settled, show, writePrefs])
}
