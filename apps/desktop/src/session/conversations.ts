/**
 * The conversations this window has open, one `LiveSession` per (profile, session), kept while the
 * window lives: switching away from a running chat and back finds it as it went on (its stream
 * stayed followed), and a new chat keeps the session it was given at its first Enter.
 *
 * Also the window's server stream per profile: `sessions.changed` reloads that profile's chat list,
 * and a turn settling in a followed chat does too, even if its title did not change.
 */

import { newSessionId, type Delegation, type SessionId } from '@hermes/wire'

import type { Backends } from '../app/backends'
import { owner as sessionOwner } from '../core/ids'
import type { KeyValue } from '../core/kv'
import { createStore, type ReadStore, type Store } from '../core/store'
import { openSession, type LiveSession } from './live'
import { createStatuses, liveState, type Statuses } from './statuses'

export interface Conversations {
  /** The open conversation for `session` of `profile` (null: the window's own profile). */
  open(profile: string | null, session: SessionId): Promise<LiveSession>
  /** A conversation the server does not have yet; its first send creates it. */
  start(profile: string | null, cwd?: string | null, project?: string | null): Promise<LiveSession>
  /** Already open, without waiting. */
  peek(profile: string | null, session: SessionId): LiveSession | null
  /** Includes conversations still running after the user closed their tab. */
  runningFolders(): readonly string[]
  /** Trees from the conversations this window follows in one profile. */
  delegations(profile: string): ReadStore<Trees>
  statuses(profile: string): ReadStore<Statuses>
}

type Trees = ReadonlyMap<SessionId, readonly Delegation[]>

const keyOf = (profile: string, session: SessionId): string => `${profile}\u0000${session}`

export const createConversations = (
  backends: Backends,
  deps: {
    readonly kv: KeyValue
    readonly clock: () => number
    readonly answered: (turn: string) => void
    readonly listChanged: (profile: string) => void
    readonly turnStarted: (profile: string, cwd: string) => (() => void) | undefined
  },
): Conversations => {
  const open = new Map<string, LiveSession>()
  const watched = new Set<string>()
  const { statuses, update } = createStatuses()
  const trees = new Map<string, Store<Trees>>()

  const delegations = (profile: string): Store<Trees> => {
    let store = trees.get(profile)
    if (!store) {
      store = createStore<Trees>(new Map())
      trees.set(profile, store)
    }
    return store
  }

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

  const get = async (
    profile: string | null,
    session: SessionId,
    fresh: boolean,
    cwd: string | null = null,
    project: string | null = null,
  ): Promise<LiveSession> => {
    const owner = profile ?? backends.home()
    watch(owner)
    const key = keyOf(owner, session)
    const known = open.get(key)
    if (known !== undefined) return known
    const client = await backends.client(owner)
    const again = open.get(key)
    if (again !== undefined) return again
    const live = openSession(client, session, {
      clock: deps.clock,
      kv: deps.kv,
      owner: sessionOwner(backends.connection, owner),
      fresh,
      cwd,
      project,
      answered: deps.answered,
    })
    open.set(key, live)
    const publishStatus = () => update(owner, session, liveState(live.transcript.get(), live.activity.get()))
    let running: string | undefined
    let finish: (() => void) | undefined
    live.transcript.subscribe(() => {
      publishStatus()
      const { turn, header } = live.transcript.get()
      if (running !== turn?.id) {
        finish?.()
        finish = undefined
        if (running) deps.listChanged(owner)
        running = turn?.id
      }
      // A resumed turn can reach the stream before its session header does.
      const folder = header ? header.cwd : live.initialCwd
      if (running && folder && !finish && backends.connection === 'local')
        finish = deps.turnStarted(owner, folder)
    })
    const store = delegations(owner)
    const publish = () => {
      publishStatus()
      const next = live.activity.get().delegations
      const previous = store.get().get(session)
      if (next.length === (previous?.length ?? 0) && next.every((tree, i) => tree === previous?.[i])) return
      const changed = new Map(store.get())
      if (next.length) changed.set(session, next)
      else changed.delete(session)
      store.set(changed)
    }
    live.activity.subscribe(publish)
    publish()
    return live
  }

  return {
    delegations,
    statuses,
    open: (profile, session) => get(profile, session, false),
    start: (profile, cwd, project) => get(profile, newSessionId(), true, cwd, project),
    peek: (profile, session) => open.get(keyOf(profile ?? backends.home(), session)) ?? null,
    runningFolders: () =>
      [...open.values()].flatMap(live => {
        const transcript = live.transcript.get()
        const { header } = transcript
        const cwd = header ? header.cwd : live.initialCwd
        return cwd && liveState(transcript, live.activity.get()) ? [cwd] : []
      }),
  }
}
