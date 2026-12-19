/**
 * The conversations this window has open, one `LiveSession` per (profile, session), kept while the
 * window lives: switching away from a running chat and back finds it as it went on (its stream
 * stayed followed), and a new chat keeps the session it was given at its first Enter.
 *
 * Also the window's server stream per profile: `sessions.changed` reloads that profile's chat list,
 * and a turn settling in a followed chat does too, even if its title did not change. A `notice` on
 * it (the server's own news, such as the chat-history index build) is shown to the person.
 */

import { newSessionId, type Delegation, type Event, type Notice, type SessionId } from '@hermes/wire'

import type { Backends } from '../app/backends'
import { owner as sessionOwner } from '../core/ids'
import type { KeyValue } from '../core/kv'
import { createResource, type Resource } from '../core/latest'
import { createStore, type ReadStore, type Store } from '../core/store'
import { openSession, type LiveSession, type Observed } from './live'
import { createStatuses, liveState, type Statuses } from './statuses'
import type { Transcript } from '../transcript/types'

export interface Conversations {
  /** Opening a selected tab is shared by its chat, context meter and other observers. */
  opening(profile: string | null, session: SessionId): Resource<LiveSession | null>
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
  retire(profile: string): void
  /** Follow `profile`'s server stream now, before any of its chats opens (a notice can come first). */
  follow(profile: string): void
}

type Trees = ReadonlyMap<SessionId, readonly Delegation[]>

const keyOf = (profile: string, session: SessionId): string => `${profile}\u0000${session}`

export const createConversations = (
  backends: Backends,
  deps: {
    readonly kv: KeyValue
    readonly clock: () => number
    /** A followed turn ended answered (main's "a task finished"), in chat `session`. */
    readonly answered: (turn: string, session: SessionId) => void
    /** Every event of a followed chat of `profile`, with its transcript before and after. */
    readonly observe?: (
      profile: string,
      session: SessionId,
      event: Event,
      before: Transcript,
      after: Transcript,
    ) => void
    /** A tool call ended or a plugin event arrived in an open chat (the desktop plugins' `ctx.onEvent`). */
    readonly observed?: (session: SessionId, observed: Observed) => void
    readonly listChanged: (profile: string) => void
    /** A notice on `profile`'s server stream (no chat of its own). */
    readonly notice: (profile: string, notice: Notice) => void
    readonly turnStarted: (profile: string, cwd: string) => (() => void) | undefined
  },
): Conversations => {
  const open = new Map<string, LiveSession>()
  const openings = new Map<string, Resource<LiveSession | null>>()
  const watched = new Map<string, { controller: AbortController; following: boolean }>()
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

  const watch = (profile: string) => {
    const peer = watched.get(profile) ?? { controller: new AbortController(), following: false }
    const { signal } = peer.controller
    if (peer.following) return signal
    peer.following = true
    watched.set(profile, peer)
    void backends
      .client(profile)
      .then(async client => {
        if (signal.aborted) return undefined
        const stop = await client.follow(null, event => {
          if (signal.aborted) return
          if (event.kind === 'sessions.changed') deps.listChanged(profile)
          if (event.kind === 'notice') deps.notice(profile, event)
        })
        if (signal.aborted) stop()
        else signal.addEventListener('abort', stop)
        return undefined
      })
      .catch(() => {
        peer.following = false
      })
    return signal
  }

  const get = async (
    profile: string | null,
    session: SessionId,
    fresh: boolean,
    cwd: string | null = null,
    project: string | null = null,
  ): Promise<LiveSession> => {
    const owner = profile ?? backends.home()
    const signal = watch(owner)
    const key = keyOf(owner, session)
    const known = open.get(key)
    if (known !== undefined) return known
    const client = await backends.client(owner)
    signal.throwIfAborted()
    const again = open.get(key)
    if (again !== undefined) return again
    const live = openSession(client, session, {
      clock: deps.clock,
      kv: deps.kv,
      owner: sessionOwner(backends.connection, owner),
      fresh,
      cwd,
      project,
      answered: turn => deps.answered(turn, session),
      transition: (event, before, after) => deps.observe?.(owner, session, event, before, after),
      observe: observed => deps.observed?.(session, observed),
    })
    open.set(key, live)
    openings.get(key)?.push(session, live)
    const publishStatus = () => update(owner, session, liveState(live.transcript.get(), live.activity.get()))
    let running: string | undefined
    let finish: (() => void) | undefined
    const stopTranscript = live.transcript.subscribe(() => {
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
    const stopActivity = live.activity.subscribe(publish)
    signal.addEventListener('abort', () => {
      stopTranscript()
      stopActivity()
      finish?.()
      live.close()
      open.delete(key)
      update(owner, session, null)
    })
    publish()
    return live
  }

  return {
    delegations,
    statuses,
    follow: profile => void watch(profile),
    retire: profile => {
      const peer = watched.get(profile)
      watched.delete(profile)
      peer?.controller.abort()
      trees.delete(profile)
      for (const [key, request] of openings) {
        if (!key.startsWith(profile + '\0')) continue
        openings.delete(key)
        request.push(key.slice(profile.length + 1), null)
      }
    },
    opening: (profile, session) => {
      const owner = profile ?? backends.home()
      const key = keyOf(owner, session)
      let request = openings.get(key)
      if (!request) {
        request = createResource<LiveSession | null>(() => get(owner, session, false))
        const known = open.get(key)
        if (known) request.push(session, known)
        openings.set(key, request)
      }
      return request
    },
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
