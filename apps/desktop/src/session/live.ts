/**
 * One conversation as this window holds it: its transcript store fed by the session's event
 * stream and its stored pages, and the user's actions on it (send, stop, answer a prompt).
 *
 * - Following starts on first use and lasts until `close()`; `WireClient` replays from its cursor
 *   after a reconnect, so a session switched away from and back to (or one that kept running in
 *   the background) has every frame exactly once.
 * - Pages are read until the newest page and every gap the stream left are filled; older history
 *   is read on demand (`older()`).
 * - A send draws the prompt at Enter under the request id it carries, then `turn.send`; a refusal
 *   takes the drawn row away and returns the reason. A session the server does not have yet (a
 *   new chat) is created by its first send (`create`).
 * - A rerun (edit, restore, refresh) stops the running turn, waits for the server to say it ended,
 *   takes the conversation back from the prompt (`sessions.rewind`) and sends; one at a time.
 */

import {
  RpcError,
  newRequestId,
  newSessionId,
  type Attachment,
  type Answer,
  type BusyMode,
  type NewSession,
  type PromptId,
  type MessageId,
  type Receipt,
  type RequestId,
  type SessionId,
  type WireClient,
} from '@hermes/wire'

import { createStore, type ReadStore } from '../core/store'
import { admit, draw, emptyTranscript, notify, receive, receivePage, refuse } from '../transcript/reduce'
import type { Transcript } from '../transcript/types'
import { paging, status } from '../transcript/view'

export interface LiveSession {
  readonly id: SessionId
  readonly transcript: ReadStore<Transcript>
  /** Resolves once the stream is followed and the newest page is read. */
  readonly ready: Promise<void>
  send(prompt: Outgoing): Promise<Receipt | { readonly refused: string }>
  interrupt(): Promise<void>
  respond(prompt: PromptId, answer: Answer): Promise<boolean>
  /** A new chat holding this one's messages through `through` (all when null); its id. */
  branch(through: MessageId | null): Promise<SessionId>
  /**
   * Take the conversation back from the stored prompt `from` on and send `prompt` in its place
   * (the same words for a restore or a refresh, new ones for an edit). Null: another rerun is
   * already under way, so this one did nothing.
   */
  rerun(from: MessageId, prompt: Outgoing): Promise<Receipt | { readonly refused: string } | null>
  /** Take a queued prompt out of the server's queue; false: it had started or left already. */
  unqueue(request: RequestId): Promise<boolean>
  /** Read the next older page, if any. */
  older(): Promise<void>
  close(): void
}

export interface Outgoing {
  readonly text: string
  readonly attachments: readonly Attachment[]
  readonly mode?: BusyMode
  /** For a chat not stored yet: how its first send creates it. */
  readonly create?: NewSession
}

const PAGE = 50

/** Older history than the first run held: read only when the user scrolls up (`older`). */
const isHistory = (t: Transcript, before: MessageId | null): boolean =>
  before !== null && before === t.runs[0]?.ids[0] && t.stored.has(before)

const reason = (error: unknown): string =>
  error instanceof RpcError || error instanceof Error ? error.message : String(error)

/** How long a rerun waits for a stopped turn to end, and between refused rewinds. */
const STOP_WAIT_MS = 30_000
const REWIND_RETRY_MS = 250
const REWIND_TRIES = 8

const pause = (ms: number): Promise<void> => new Promise(resolve => setTimeout(resolve, ms))

/** Resolves once `test` holds for the store's value, or after `ms` (false then). */
const until = <T>(store: ReadStore<T>, test: (value: T) => boolean, ms: number): Promise<boolean> =>
  new Promise(resolve => {
    if (test(store.get())) return resolve(true)
    const timer = setTimeout(() => {
      stop()
      resolve(false)
    }, ms)
    const stop = store.subscribe(() => {
      if (!test(store.get())) return
      clearTimeout(timer)
      stop()
      resolve(true)
    })
  })

export const openSession = (
  client: WireClient,
  id: SessionId,
  options: { readonly clock: () => number; readonly fresh?: boolean },
): LiveSession => {
  const store = createStore<Transcript>(emptyTranscript(id))
  let closed = false
  let unfollow: (() => void) | null = null
  let reading: Promise<void> | null = null

  const read = async (before: MessageId | null): Promise<void> => {
    const generation = store.get().generation
    const page = await client.call('sessions.messages', { session: id, before, limit: PAGE })
    store.update(t => receivePage(t, { before, generation }, page))
  }

  /** Read pages until nothing the stream announced is missing. */
  const fill = async (): Promise<void> => {
    for (let round = 0; round < 20; round += 1) {
      if (closed) return
      const t = store.get()
      const next = paging(t).next
      if (next === null || isHistory(t, next.before)) return
      // oxlint-disable-next-line no-await-in-loop -- each page decides the next
      await read(next.before)
    }
  }

  const refill = (): Promise<void> => {
    reading ??= fill().finally(() => {
      reading = null
    })
    return reading
  }

  const start = async (): Promise<void> => {
    unfollow = await client.follow(id, (_event, frame) => {
      const before = store.get()
      store.update(t => receive(t, frame))
      // A reset or a stored row the stream named but did not carry: read what is missing.
      if (frame.event.kind === 'reset' || paging(store.get()).next?.before !== paging(before).next?.before)
        void refill().catch(() => undefined)
    })
    if (closed) unfollow()
    // A chat the server does not have yet has no history to read.
    if (options.fresh !== true) await refill()
  }

  const ready = start()

  const send = async (prompt: Outgoing): Promise<Receipt | { readonly refused: string }> => {
    const request = newRequestId()
    const at = Math.floor(options.clock() / 1000)
    store.update(t => draw(t, { request, text: prompt.text, attachments: prompt.attachments, at }))
    try {
      const receipt = await client.call('turn.send', {
        session: id,
        request,
        text: prompt.text,
        attachments: prompt.attachments.map(a => a.id),
        ...(prompt.mode === undefined ? {} : { mode: prompt.mode }),
        ...(prompt.create === undefined ? {} : { create: prompt.create }),
      })
      store.update(t => admit(t, request))
      return receipt
    } catch (error) {
      store.update(t => refuse(t, request))
      const text = reason(error)
      store.update(t => notify(t, { id: request, level: 'error', text }))
      return { refused: text }
    }
  }

  /** `sessions.rewind`, again while the server still says the stopped turn holds the session. */
  const rewind = async (through: MessageId): Promise<void> => {
    for (let attempt = 1; ; attempt += 1) {
      try {
        // oxlint-disable-next-line no-await-in-loop -- a retry follows the refusal before it
        await client.call('sessions.rewind', { session: id, through })
        return
      } catch (error) {
        if (!(error instanceof RpcError) || error.kind !== 'busy' || attempt >= REWIND_TRIES) throw error
      }
      // oxlint-disable-next-line no-await-in-loop -- each try waits for the one before
      await pause(REWIND_RETRY_MS * attempt)
    }
  }

  let rerunning = false

  return {
    id,
    transcript: store,
    ready,
    send,
    rerun: async (from, prompt) => {
      if (rerunning) return null
      rerunning = true
      try {
        if (status(store.get()).running) {
          await client.call('turn.interrupt', { session: id })
          await until(store, t => !status(t).running, STOP_WAIT_MS)
        }
        await rewind(from)
        return await send(prompt)
      } catch (error) {
        const text = reason(error)
        store.update(t => notify(t, { id: `rerun:${from}:${options.clock()}`, level: 'error', text }))
        return { refused: text }
      } finally {
        rerunning = false
      }
    },
    unqueue: async request => (await client.call('turn.unqueue', { session: id, request })).removed,
    interrupt: async () => {
      await client.call('turn.interrupt', { session: id })
    },
    respond: async (prompt, answer) =>
      (await client.call('turn.respond', { session: id, prompt, answer })).accepted,
    branch: async through =>
      (
        await client.call('sessions.branch', {
          session: id,
          request: newRequestId(),
          new_session: newSessionId(),
          through,
        })
      ).id,
    older: async () => {
      const t = store.get()
      const next = paging(t).next
      if (next !== null && isHistory(t, next.before)) await read(next.before)
    },
    close: () => {
      closed = true
      unfollow?.()
    },
  }
}
