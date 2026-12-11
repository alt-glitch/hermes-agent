/**
 * The conversations this window has open, one `LiveSession` per (profile, session), kept while the
 * window lives: switching away from a running chat and back finds it as it went on (its stream
 * stayed followed), and a new chat keeps the session it was given at its first Enter.
 *
 * Also the window's server stream per profile: `sessions.changed` reloads that profile's chat list,
 * and `session.updated` (a title, a pin) does too, so the list never waits for a poll.
 */

import { newSessionId, type SessionId } from '@hermes/wire'

import type { Backends } from '../app/backends'
import { openSession, type LiveSession } from './live'

export interface Conversations {
  /** The open conversation for `session` of `profile` (null: the window's own profile). */
  open(profile: string | null, session: SessionId): Promise<LiveSession>
  /** A conversation the server does not have yet; its first send creates it. */
  start(profile: string | null): Promise<LiveSession>
  /** Already open, without waiting. */
  peek(profile: string | null, session: SessionId): LiveSession | null
}

const keyOf = (profile: string, session: SessionId): string => `${profile}\u0000${session}`

export const createConversations = (
  backends: Backends,
  deps: { readonly clock: () => number; readonly listChanged: (profile: string) => void },
): Conversations => {
  const open = new Map<string, LiveSession>()
  const watched = new Set<string>()

  const watch = (profile: string): void => {
    if (watched.has(profile)) return
    watched.add(profile)
    void backends
      .client(profile)
      .then(client =>
        client.follow(null, event => {
          if (event.kind === 'sessions.changed') deps.listChanged(profile)
        }),
      )
      .catch(() => watched.delete(profile))
  }

  const get = async (profile: string | null, session: SessionId, fresh: boolean): Promise<LiveSession> => {
    const owner = profile ?? backends.home()
    watch(owner)
    const key = keyOf(owner, session)
    const known = open.get(key)
    if (known !== undefined) return known
    const client = await backends.client(owner)
    const again = open.get(key)
    if (again !== undefined) return again
    const live = openSession(client, session, { clock: deps.clock, fresh })
    open.set(key, live)
    return live
  }

  return {
    open: (profile, session) => get(profile, session, false),
    start: profile => get(profile, newSessionId(), true),
    peek: (profile, session) => open.get(keyOf(profile ?? backends.home(), session)) ?? null,
  }
}
