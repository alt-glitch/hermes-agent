/** The first launch's splash in the app: the hooks over the ledger rules in guidance.ts. */

import type { WireClient } from '@hermes/wire'
import { useEffect } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import {
  considerSplashes,
  LEDGER_KEY,
  reopenable,
  splashesSettled,
  verdictOf,
  withSplashMark,
  type Evidence,
  type Splash,
} from './guidance'

const evidence = async (client: WireClient, home: string): Promise<Evidence> => {
  const [chats, profiles, routines] = await Promise.all([
    client.call('sessions.list', { profile: home, limit: 1 }),
    client.call('profiles.list'),
    client.call('cron.list'),
  ])
  return { chats: chats.sessions.length, agents: profiles.profiles.length, routines: routines.jobs.length }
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
