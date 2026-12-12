/** A window's Library. Keep only delivered references and the chat headers used
 * to check them. The durable index is the transcript itself, on its own machine. */

import type { Artifact, ArtifactPage, CronJobs, MessageId, Session } from '@hermes/wire'
import type { Backends, ProfileLifetime } from '../app/backends'
import { cursorPages } from '../core/cursor-pages'
import { createResource, type Resource } from '../core/latest'
import type { LiveSession } from '../session/live'
import { owner, ownerKey, refKey, type SessionRef } from '../core/ids'
import { createStore } from '../core/store'
import { sessionTitle } from '../sessions/title'

export interface LibraryItem extends Artifact {
  readonly key: string
  readonly chat: SessionRef
  /** The serving gateway can inspect a dormant sibling without starting it. */
  readonly reader?: string | undefined
  /** The profile that published this delivery, including a dormant owner. */
  readonly lifetime?: ProfileLifetime | undefined
  /** A failed refresh can keep the label but cannot vouch for a host path. */
  readonly stale?: boolean
  readonly title: string
  readonly cwd: string | null
}

export type Tab = 'all' | Artifact['kind']

interface Chat {
  readonly reader: string
  readonly lifetime: ProfileLifetime
  readonly ref: SessionRef
  readonly session: Session
}

interface Indexed {
  readonly chat: Chat
  readonly items: readonly Artifact[]
  readonly stale?: boolean
}

interface Snapshot {
  readonly busy: boolean
  readonly errors: readonly string[]
  readonly rows: readonly LibraryItem[]
  readonly updated: number | null
}

type ReadPage = (before: MessageId | null) => Promise<ArtifactPage>

/** A transcript is complete only after the last cursor, even across empty pages.
 * We read backwards, so an earlier mention replaces a duplicate on a later page. */
export const readOutputs = async (read: ReadPage, signal: AbortSignal): Promise<readonly Artifact[]> => {
  const items = new Map<string, Artifact>()
  for await (const page of cursorPages(read, row => row.before, { signal })) {
    for (const item of page.items) items.set(item.identity, item)
  }
  return Array.from(items.values()).toSorted((a, b) => b.at - a.at)
}

const recent = 30
const staleAfterMs = 30_000
const reason = (error: unknown) => (error instanceof Error ? error.message : String(error))

const flatten = (entries: Iterable<Indexed>): readonly LibraryItem[] =>
  Array.from(entries)
    .flatMap(({ chat: { ref, session, reader, lifetime }, items, stale = false }) => {
      const title = sessionTitle(session)
      return items.map(item => ({
        ...item,
        chat: ref,
        reader,
        lifetime,
        stale,
        title,
        cwd: session.cwd,
        // A preview is of this delivery, even if the same name reappears.
        key: JSON.stringify([
          refKey(ref),
          lifetime.generation,
          item.message,
          session.cwd,
          item.source,
          item.identity,
        ]),
      }))
    })
    .toSorted((a, b) => b.at - a.at)

/** Keep the latest chat for each location. A terminal's paths are private
 * to its own conversation even when two guests use the same project path. */
export const distinct = (items: readonly LibraryItem[]): readonly LibraryItem[] => {
  const seen = new Set<string>()
  return items.filter(item => {
    // Links and inline data are independent of any filesystem. Use the
    // newest delivery's chat for navigation, even when a photo repeats.
    const { identity, source, chat, cwd } = item
    const scope =
      source && typeof source === 'object'
        ? refKey(chat)
        : source === 'profile'
          ? ownerKey(chat.owner)
          : encodeURIComponent(chat.owner.connection)
    const key = /^(?:https?:|data:)/i.test(identity)
      ? identity
      : JSON.stringify([scope, /^\.\.?[\\/]/.test(identity) ? cwd : null, identity])
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

export const createLibrary = (backends: Backends) => {
  const state = createStore<Snapshot>({ busy: false, errors: [], rows: [], updated: null })
  const held = new Map<string, Indexed>()
  let active: AbortController | undefined
  const schedules = new Map<string, Resource<CronJobs>>()
  const watched = new WeakSet<ProfileLifetime>()
  const observe = (profile: string) => {
    const lifetime = backends.lifetime(profile)
    if (!watched.has(lifetime)) {
      watched.add(lifetime)
      lifetime.signal.addEventListener(
        'abort',
        () => {
          schedules.delete(profile)
          for (const [key, entry] of held) if (entry.chat.lifetime === lifetime) held.delete(key)
          state.update(current => ({
            ...current,
            rows: current.rows.filter(item => item.lifetime !== lifetime),
            updated: null,
          }))
        },
        { once: true },
      )
    }
    return lifetime
  }

  const list = async (profile: string): Promise<Chat[]> => {
    const lifetime = observe(profile)
    const reader = backends.attached(profile).get() ? profile : backends.home()
    const client = await backends.client(reader)
    lifetime.signal.throwIfAborted()
    const result = await client.call('sessions.query', {
      limit: recent,
      ...(reader !== profile && { profile }),
    })
    if (lifetime.signal.aborted) return []
    const who = owner(backends.connection, profile)
    return result.rows.map(({ session }) => ({
      ref: { owner: who, sessionId: session.id },
      session,
      reader,
      lifetime,
    }))
  }

  const read = async (ref: SessionRef, signal: AbortSignal, reader: string = ref.owner.profile) => {
    signal.throwIfAborted()
    if (ref.owner.connection !== backends.connection) throw new Error('This chat belongs to another machine.')
    const client = await backends.client(reader)
    return readOutputs(
      before =>
        client.call('sessions.artifacts', {
          session: ref.sessionId,
          before,
          limit: 100,
          ...(reader !== ref.owner.profile && { profile: ref.owner.profile }),
        }),
      signal,
    )
  }

  const refresh = async (
    profiles: readonly string[],
    clock: () => number,
    cause: 'focus' | 'now' = 'now',
  ) => {
    if (cause === 'focus') {
      const { busy, updated } = state.get()
      if (busy || (updated !== null && clock() - updated <= staleAfterMs)) return
    }
    active?.abort()
    const controller = new AbortController()
    const { signal } = controller
    active = controller
    const errors: string[] = []
    const keep = new Set<string>()
    const publish = (busy: boolean) => {
      state.set({
        busy,
        errors: [...errors],
        rows: flatten(held.values()),
        updated: busy ? state.get().updated : clock(),
      })
    }
    for (const [key, entry] of held) if (!profiles.includes(entry.chat.ref.owner.profile)) held.delete(key)
    publish(true)
    const lists = await Promise.all(
      profiles.map(async profile => {
        try {
          return await list(profile)
        } catch (error) {
          keep.add(profile)
          errors.push(profile + ' · ' + reason(error))
          return []
        }
      }),
    )
    if (signal.aborted) return
    const chats = lists
      .flat()
      .toSorted((a, b) => b.session.last_active_at - a.session.last_active_at)
      .slice(0, recent)
    const keys = new Set(chats.map(chat => refKey(chat.ref)))
    for (const [key, entry] of held) {
      if (keep.has(entry.chat.ref.owner.profile)) held.set(key, { ...entry, stale: true })
      else if (!keys.has(key)) held.delete(key)
    }
    for (const chat of chats) {
      if (chat.lifetime.signal.aborted) continue
      const key = refKey(chat.ref)
      const previous = held.get(key)
      if (
        previous &&
        previous.chat.session.last_active_at === chat.session.last_active_at &&
        previous.chat.session.message_count === chat.session.message_count &&
        previous.chat.session.cwd === chat.session.cwd &&
        // A terminal switch changes the filesystem without appending chat
        // history. Reuse only outputs that never depend on that terminal.
        previous.items.every(item => item.source === 'profile' || /^(?:https?:|data:)/i.test(item.identity))
      ) {
        held.set(key, { chat, items: previous.items })
        continue
      }
      try {
        // oxlint-disable-next-line no-await-in-loop -- avoid loading 30 long transcripts concurrently
        const items = await read(chat.ref, AbortSignal.any([signal, chat.lifetime.signal]), chat.reader)
        if (signal.aborted) return
        if (chat.lifetime.signal.aborted) continue
        held.set(key, { chat, items })
      } catch (error) {
        if (signal.aborted) return
        if (chat.lifetime.signal.aborted) continue
        if (previous) held.set(key, { ...previous, stale: true })
        errors.push(sessionTitle(chat.session) + ' · ' + reason(error))
      }
      publish(true)
    }
    publish(false)
  }
  // Inline MEDIA references and the chat's Items pane share one read per
  // settled turn. Release its snapshot when the owning chat is evicted.
  const snapshot = (ref: SessionRef) => {
    const scope = refKey(ref)
    const lifetime = observe(ref.owner.profile)
    const resource = createResource(async (_, request) => {
      const signal = AbortSignal.any([request, lifetime.signal])
      const items = await read(ref, signal)
      signal.throwIfAborted()
      const client = await backends.client(ref.owner.profile)
      const session = await client.call('sessions.get', { session: ref.sessionId })
      signal.throwIfAborted()
      return flatten([{ chat: { ref, session, lifetime, reader: ref.owner.profile }, items }])
    })
    const retry = () => void resource.load(scope)
    let seen: string | null | undefined
    return {
      scope,
      state: resource.state,
      retry,
      observe(last: string | null) {
        if (seen === last || (last === null && seen !== undefined)) return
        seen = last
        retry()
      },
    }
  }
  const snapshots = new WeakMap<LiveSession, ReturnType<typeof snapshot>>()
  const chat = (live: LiveSession, profile: string) => {
    const ref = { owner: owner(backends.connection, profile), sessionId: live.id }
    const current = snapshots.get(live)
    if (current?.scope === refKey(ref)) return current
    const next = snapshot(ref)
    snapshots.set(live, next)
    return next
  }
  // A draft already owns an agent. Its schedules can be counted without
  // creating a session or starting the agent's gateway.
  const routines = (profile: string) => {
    let jobs = schedules.get(profile)
    if (!jobs) {
      const { signal } = observe(profile)
      jobs = createResource(async () => {
        signal.throwIfAborted()
        const local = backends.attached(profile).get()
        const client = await backends.client(local ? profile : null)
        signal.throwIfAborted()
        const result = local
          ? await client.call('cron.list')
          : await client.call('cron.profile', { name: profile })
        signal.throwIfAborted()
        return result
      })
      schedules.set(profile, jobs)
    }
    return jobs
  }
  return { state, refresh, chat, routines }
}

export const isUpload = (item: Pick<LibraryItem, 'identity'>) => item.identity.startsWith('upload:')

// A dormant profile has no live terminal here. Keep even a listed host
// file behind the serving gateway's fresh source and path checks.
export const localHost = (item: Pick<LibraryItem, 'reader' | 'chat' | 'source'>) =>
  item.source === 'host' &&
  item.chat.owner.connection === 'local' &&
  (item.reader === undefined || item.reader === item.chat.owner.profile)

export const localPath = (item: LibraryItem): string | null => {
  const value = item.value
  if (
    item.lifetime?.signal.aborted ||
    item.stale ||
    !localHost(item) ||
    /^(?:https?:|data:|\\\\|\/\/)/i.test(value)
  )
    return null
  if (/^\.\.?[\\/]/.test(value)) return item.cwd ? item.cwd + '/' + value : null
  return value
}

export const available = (
  item: LibraryItem,
  backends: Backends,
  online = backends.attached(item.reader ?? item.chat.owner.profile).get(),
) =>
  !item.lifetime?.signal.aborted &&
  (/^(?:https?:|data:)/i.test(item.value) ||
    (item.chat.owner.connection === backends.connection && online && !(item.stale && localHost(item))))
