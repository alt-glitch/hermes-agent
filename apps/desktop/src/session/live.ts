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
  UnsentRequestError,
  SessionActivity,
  type Activity,
  type ChildAction,
  type ProcId,
  newRequestId,
  newSessionId,
  type Attachment,
  type Answer,
  type BusyMode,
  type CommandConfirm,
  type CommandPick,
  type CommandResult,
  type NewSession,
  type PromptId,
  type Message,
  type MessageId,
  type Receipt,
  type RequestId,
  type SessionId,
  type TurnId,
  type Event as WireEvent,
  type Json,
  type WireClient,
  type WidgetOrigin,
} from '@hermes/wire'

import type { Draft } from '../composer/draft'
import type { ComposerBuffer } from '../composer/buffer'
import type { Owner } from '../core/ids'
import type { KeyValue } from '../core/kv'
import { recoverSends, type InterruptedSend } from './recovery'
import { createStore, type ReadStore } from '../core/store'
import {
  admit,
  draw,
  emptyTranscript,
  notify,
  receive,
  receivePage,
  receiveWhole,
  refuse,
  stampEnd,
} from '../transcript/reduce'
import type { Transcript } from '../transcript/types'
import { paging, status } from '../transcript/view'

/** A slash command's question: main's confirm before a destructive command, a plugin command's picker. */
export interface CommandQuestion {
  readonly line: string
  /** The command as typed (`/undo`), the name its output shows under. */
  readonly command: string
  readonly ask: CommandConfirm | CommandPick
}

/** What a command leaves the window to do. */
export interface CommandOutcome {
  /** The chat it opened or switched to. */
  readonly session: SessionId | null
  /** Text for the composer (`/undo` hands the taken-back prompt over for editing). */
  readonly draft: string | null
}

export interface LiveSession {
  readonly id: SessionId
  readonly initialCwd: string | null
  readonly transcript: ReadStore<Transcript>
  readonly activity: ReadStore<Activity>
  stopProcess(process: ProcId): Promise<void>
  controlChild(delegation: string, subagent: string, action: ChildAction): Promise<boolean>
  /** Resolves once the stream is followed and the newest page is read. */
  readonly ready: Promise<void>
  readonly recovery: ReadStore<readonly InterruptedSend[]>
  retry(request: RequestId): Promise<void>
  /** Send a lost prompt's words again as a new request (its own id never runs again). */
  sendAgain(request: RequestId): Promise<void>
  dismiss(request: RequestId): void
  restore(request: RequestId, buffer: ComposerBuffer): boolean
  send(prompt: Outgoing): Promise<Receipt | { readonly refused: string; readonly unconfirmed?: true }>
  /** Stop `turn` (or whatever runs); `hold`: a person's Stop, which holds what is queued. */
  interrupt(turn?: TurnId, hold?: boolean): Promise<void>
  /** Run the queue a Stop held. */
  resume(): Promise<void>
  respond(prompt: PromptId, answer: Answer): Promise<boolean>
  /** A new chat holding this one's messages through `through` (all when null); its id. */
  branch(through: MessageId | null): Promise<SessionId>
  /**
   * Take the conversation back from the stored prompt `from` on and send `prompt` in its place
   * (the same words for a restore or a refresh, new ones for an edit). Null: another rerun is
   * already under way, so this one did nothing.
   */
  rerun(
    from: MessageId,
    prompt: Outgoing,
  ): Promise<Receipt | { readonly refused: string; readonly rewound?: boolean } | null>
  /** Take a queued prompt out of the server's queue; false: it had started or left already. */
  unqueue(request: RequestId): Promise<boolean>
  /**
   * Run a server slash command typed in this chat (`commands.run`); its output, or why it failed,
   * shows in the thread under the command's name. A command that asks first (a destructive one's
   * confirm, a plugin's picker) waits in `question` until `answer`. Resolves to what the command
   * leaves the window to do (null when it failed).
   */
  command(line: string): Promise<CommandOutcome | null>
  /** Show a command this window ran itself (`/rollback`) with its output, as a server command's. */
  say(command: string, text: string, level: 'info' | 'error'): void
  /** Read a stored row whole that a page sent as a preview (a tool output's Show all, its Copy); it replaces the
   *  preview in the transcript. Rejects when it cannot. */
  readWhole(message: MessageId): Promise<Message>
  /** The question a command typed here waits on. */
  readonly question: ReadStore<CommandQuestion | null>
  /** Answer `question` with a choice's key; null cancels. */
  answer(key: string | null): Promise<CommandOutcome | null>
  /** Read the next older page, if any. */
  older(): Promise<void>
  /** An external scheduler writes without publishing turn events on this connection. */
  refreshHeader(): Promise<'gone' | void>
  close(): void
}

export interface Outgoing {
  /** Composer sends clear the original draft only after the journal write succeeds. */
  readonly prepared?: () => void
  /** False if the original editor has gone away and cannot accept the draft. */
  readonly restore?: (scope: string, request: RequestId) => boolean | void
  readonly draft?: Draft
  readonly text: string
  readonly widget?: WidgetOrigin
  readonly attachments: readonly Attachment[]
  readonly mode?: BusyMode
  readonly skill?: boolean
  readonly contextPaths?: readonly string[]
  /** Per-turn context. The stored user bubble stays the user's own words. */
  readonly instructions?: string
  /** For a chat not stored yet: how its first send creates it. */
  readonly create?: NewSession
}

const PAGE = 50
/** Long tool outputs in a page come cut to this many characters, read whole on demand (main's desktop, ff763deed2). */
const TOOL_PREVIEW = 2048

/** What a followed conversation tells the desktop plugins (`ctx.onEvent`): a tool call that ended, with the name
 * and arguments it started with, or an event a plugin sent to the clients showing the conversation. */
export type Observed =
  | {
      readonly kind: 'tool'
      readonly call: string
      readonly name: string
      readonly arguments: string
      readonly ok: boolean
      readonly duration: number | null
    }
  | { readonly kind: 'plugin'; readonly plugin: string; readonly event: string; readonly payload: Json }

/** Older history than the first run held: read only when the user scrolls up (`older`). */
const isHistory = (t: Transcript, before: MessageId | null): boolean =>
  before !== null && before === t.runs[0]?.ids[0] && t.stored.has(before)

/** Only offer paging once the latest page and any stream gaps have been read. */
export const historyBefore = (t: Transcript): MessageId | null => {
  const next = paging(t).next
  return next && isHistory(t, next.before) ? next.before : null
}

/**
 * `historyBefore` for a subscriber asked on every change of the transcript. It depends on the runs
 * and the stored rows only, and reading it walks every message id: a streamed delta changes
 * neither, so this reads again only when one of them did (a long reply in a 3,600-message chat is
 * tens of thousands of deltas).
 */
export const historyBeforeReader = (): ((t: Transcript) => MessageId | null) => {
  let seen: Transcript | null = null
  let value: MessageId | null = null
  return t => {
    if (seen === null || t.runs !== seen.runs || t.stored !== seen.stored) value = historyBefore(t)
    seen = t
    return value
  }
}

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
  options: {
    readonly kv: KeyValue
    readonly owner: Owner
    readonly clock: () => number
    readonly answered?: (turn: TurnId) => void
    /** Live events only (never a page of history read back). */
    readonly observe?: (observed: Observed) => void
    readonly fresh?: boolean
    readonly cwd?: string | null
    readonly project?: string | null
  },
): LiveSession => {
  const store = createStore<Transcript>(emptyTranscript(id))
  const activity = createStore<Activity>({ processes: [], delegations: [] })
  const work = new SessionActivity(id, activity.set)
  let known = options.fresh !== true
  let closed = false
  let unfollow: (() => void) | null = null
  let reading: Promise<void> | null = null
  let earlier: { before: MessageId; generation: number; pending: Promise<void> } | null = null
  const original = client.hello
  let missingPage: number | null = null

  const read = async (before: MessageId | null, windowGeneration?: number): Promise<void> => {
    const generation = store.get().generation
    const page = await client
      .call('sessions.messages', { session: id, before, limit: PAGE, tool_preview_chars: TOOL_PREVIEW })
      .catch(error => {
        if (before === null && error instanceof RpcError && error.kind === 'not_found')
          missingPage = generation
        throw error
      })
    if (closed || (windowGeneration !== undefined && store.get().generation !== windowGeneration)) return
    if (page.more && page.messages.length === 0) throw new Error('Empty history page with more messages')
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

  const report = (error: unknown): void => {
    store.update(t => notify(t, { id: newRequestId(), level: 'error', text: reason(error) }))
  }

  const recovery = recoverSends(options.kv, { owner: options.owner, sessionId: id }, store, report)

  // The calls of the turn under way, by id, until they end: `tool.finished` names only the call.
  const calls = new Map<string, { readonly name: string; readonly arguments: string }>()
  const observe = (event: WireEvent, followed: boolean): void => {
    if (event.kind === 'reset') calls.clear()
    if (event.kind === 'tool.started') calls.set(event.call, { name: event.name, arguments: event.arguments })
    if (event.kind === 'tool.finished') {
      const started = calls.get(event.call)
      calls.delete(event.call)
      if (started && followed && !closed)
        options.observe?.({
          kind: 'tool',
          call: event.call,
          ...started,
          ok: !event.is_error,
          duration: event.duration_s,
        })
    }
    if (event.kind === 'plugin.event' && followed && !closed)
      options.observe?.({ kind: 'plugin', plugin: event.plugin, event: event.event, payload: event.payload })
  }

  const start = async (): Promise<void> => {
    let followed = false
    unfollow = await client.follow(id, (_event, frame) => {
      work.receive(frame.event)
      observe(frame.event, followed)
      if (frame.event.kind === 'reset' && followed && known) void work.reset(client).catch(report)
      const before = store.get()
      store.update(t => receive(t, frame))
      const event = frame.event
      if (event.kind === 'turn.finished' && event.failure !== null)
        store.update(t => stampEnd(t, event.turn, Math.floor(options.clock() / 1000)))
      if (
        followed &&
        !closed &&
        event.kind === 'turn.finished' &&
        event.outcome === 'answered' &&
        !event.error &&
        before.turn?.id === event.turn &&
        !before.ended.has(event.turn) &&
        store.get().ended.has(event.turn)
      ) {
        options.answered?.(event.turn)
      }
      // A reset or a stored row the stream named but did not carry: read what is missing. The
      // page to read depends on the runs and the stored rows alone (a delta changes neither).
      const after = store.get()
      const moved = after.runs !== before.runs || after.stored !== before.stored
      if (
        frame.event.kind === 'reset' ||
        (moved && paging(after).next?.before !== paging(before).next?.before)
      )
        void refill().catch(() => undefined)
    })
    if (closed) return unfollow()
    followed = true
    // A chat the server does not have yet has no history to read.
    if (known) {
      void work.reset(client).catch(report)
      await refill()
    }
  }

  // Some observers only subscribe to the transcript. Handle the initial
  // rejection immediately while preserving ready's failure for awaiters.
  const ready = start()
  const missing = ready.then(
    () => false,
    (error: unknown) => {
      if (missingPage !== null && error instanceof RpcError && error.kind === 'not_found') return true
      if (!closed) report(error)
      return false
    },
  )
  const refreshHeader = async (): Promise<'gone' | void> => {
    const current = store.get().header
    if (!known || closed || (current && current.source !== 'cron')) return
    const header = await client.call('sessions.get', { session: id }).catch(async error => {
      if (error instanceof RpcError && error.kind === 'not_found' && (await missing)) return null
      throw error
    })
    if (closed || store.get().header !== current) return
    if (!header) {
      // A switch, reset, turn, interrupted submission or already painted
      // transcript makes the two missing-row replies inconclusive.
      const t = store.get()
      if (
        !options.fresh &&
        original &&
        original === client.hello &&
        original.profile === options.owner.profile &&
        !current &&
        missingPage === t.generation &&
        !t.turn &&
        !t.pending.size &&
        !t.stored.size &&
        !t.extras.size &&
        !t.queue.length &&
        !t.prompts.length &&
        !recovery.pending.get().length
      )
        return 'gone'
      return
    }
    if (header.source === 'cron' && current) await read(null)
    store.update(t => (t.header === current ? { ...t, header } : t))
  }

  const deliver = async (
    { input, attachments, at }: InterruptedSend,
    restore?: Outgoing['restore'],
  ): Promise<Receipt | { readonly refused: string; readonly unconfirmed?: true }> => {
    const { request, text, widget } = input
    store.update(t => draw(t, { request, text, attachments, at, ...(widget && { widget: widget.identity }) }))
    let receipt: Receipt
    try {
      receipt = await client.call('turn.send', input)
      if (receipt.request !== request) throw new Error('The receipt names a different prompt.')
    } catch (error) {
      store.update(t => refuse(t, request))
      const message = reason(error)
      store.update(t => notify(t, { id: request, level: 'error', text: message }))
      // Only the initial submit owns a draft restore callback. An offline
      // Retry tells us nothing about the original request's delivery.
      const uncertain =
        error instanceof UnsentRequestError
          ? !restore
          : !(error instanceof RpcError) ||
            ['disconnected', 'bad_response', 'internal', 'protocol'].includes(error.kind)
      recovery.settle(request, uncertain ? 'unknown' : 'refused', restore)
      return { refused: message, ...(uncertain && { unconfirmed: true }) }
    }
    known = true
    if (receipt.status === 'unknown') {
      // Its turn was lost with a server that died while it ran; it never runs again: not working.
      store.update(t => refuse(t, request))
      recovery.settle(request, 'lost')
      return receipt
    }
    store.update(t => admit(t, request, receipt.status === 'started' ? receipt.turn : null))
    recovery.settle(request, 'admitted')
    return receipt
  }

  const send = async (prompt: Outgoing) => {
    const create =
      !known && options.project
        ? {
            source: 'desktop',
            cwd: options.cwd ?? null,
            ...prompt.create,
            project: options.project,
          }
        : prompt.create
    const entry: InterruptedSend = {
      at: Math.floor(options.clock() / 1000),
      ...(prompt.draft?.segments.some(segment => segment.kind === 'chip') && { draft: prompt.draft }),
      attachments: prompt.attachments,
      input: {
        session: id,
        request: newRequestId(),
        text: prompt.text,
        attachments: prompt.attachments.map(a => a.id),
        ...(prompt.widget ? { widget: prompt.widget } : {}),
        ...(prompt.skill ? { skill: true } : {}),
        ...(prompt.contextPaths?.length ? { context_paths: prompt.contextPaths } : {}),
        ...(prompt.instructions ? { instructions: prompt.instructions } : {}),
        ...(prompt.mode === undefined ? {} : { mode: prompt.mode }),
        ...(create === undefined ? {} : { create }),
      },
    }
    if (prompt.prepared) recovery.prepare(entry, prompt.prepared)
    return deliver(entry, prompt.restore)
  }

  /** `sessions.rewind`, again while the server still says the stopped turn holds the session. */
  const rewind = async (through: MessageId, attempt = 1): Promise<void> => {
    try {
      const result = await client.call('sessions.rewind', { session: id, through })
      // A concurrent edit in another window may already have retired this prompt.
      // A repeated rewind is a no-op. Sending again would append an unrelated turn.
      if (!result.removed.includes(through))
        throw new Error("That message is no longer in this chat's history.")
    } catch (error) {
      if (!(error instanceof RpcError) || error.kind !== 'busy' || attempt >= REWIND_TRIES) throw error
      await pause(REWIND_RETRY_MS * attempt)
      await rewind(through, attempt + 1)
    }
  }

  let rerunning = false

  const question = createStore<CommandQuestion | null>(null)
  /** One `commands.run`; this window draws pickers (`pickers`), so a command may ask before it runs. */
  const runCommand = async (
    line: string,
    more: { readonly answer?: string; readonly picked?: readonly string[] },
  ): Promise<CommandOutcome | null> => {
    const request = newRequestId()
    const command = line.trim().split(/\s/, 1)[0] ?? line
    let result: CommandResult
    try {
      result = await client.call('commands.run', {
        request,
        line,
        session: known ? id : null,
        pickers: true,
        picked: more.picked ?? [],
        ...(more.answer !== undefined && { answer: more.answer }),
      })
    } catch (error) {
      store.update(t => notify(t, { id: request, level: 'error', text: reason(error), command }))
      return null
    }
    const { effect } = result
    const asks = effect?.kind === 'confirm' || effect?.kind === 'pick'
    // A question's own words show on its card (a picker's title is also its reply's line); what the
    // command printed before it, as output.
    const text = asks
      ? result.lines
          .map(spans => spans.map(span => span.text).join(''))
          .filter(said => said !== effect.title)
          .join('\n')
      : result.output
    if (!asks || text.trim() !== '')
      store.update(t => notify(t, { id: request, level: 'info', text, command }))
    if (asks) question.set({ line, command, ask: effect })
    return { session: result.session, draft: effect?.kind === 'draft' ? effect.value : null }
  }
  return {
    id,
    initialCwd: options.cwd ?? null,
    transcript: store,
    activity,
    stopProcess: process => work.stop(client, process).catch(report),
    controlChild: (delegation, subagent, action) => work.control(client, delegation, subagent, action),
    ready,
    refreshHeader,
    recovery: recovery.pending,
    dismiss: recovery.dismiss,
    restore: recovery.restore,
    retry: async request => {
      if (closed) return
      const entry = recovery.claim(request)
      if (entry) await deliver(entry)
    },
    sendAgain: async request => {
      if (closed) return
      const entry = recovery.reissue(request, newRequestId())
      if (entry) await deliver(entry)
    },
    send,
    rerun: async (from, prompt) => {
      if (rerunning) return null
      rerunning = true
      try {
        if (status(store.get()).running) {
          await client.call('turn.interrupt', { session: id, turn: store.get().turn?.id ?? null })
          await until(store, t => !status(t).running, STOP_WAIT_MS)
        }
        await rewind(from)
        const result = await send(prompt)
        return 'refused' in result ? { ...result, rewound: true } : result
      } catch (error) {
        const text = reason(error)
        store.update(t => notify(t, { id: `rerun:${from}:${options.clock()}`, level: 'error', text }))
        return { refused: text }
      } finally {
        rerunning = false
      }
    },
    unqueue: async request => (await client.call('turn.unqueue', { session: id, request })).removed,
    command: line => runCommand(line, {}),
    say: (command, text, level) => store.update(t => notify(t, { id: newRequestId(), level, text, command })),
    readWhole: async message => {
      const whole = await client.call('sessions.message', { session: id, message })
      if (!closed) store.update(t => receiveWhole(t, whole))
      return whole
    },
    question,
    answer: async key => {
      const asked = question.get()
      if (asked === null) return null
      question.set(null)
      const { ask, line } = asked
      return ask.kind === 'confirm'
        ? runCommand(line, { answer: key ?? 'cancel' })
        : runCommand(line, { picked: [...ask.picked, key ?? ''] })
    },
    interrupt: async (turn, hold) => {
      await client.call('turn.interrupt', { session: id, turn: turn ?? null, ...(hold === true && { hold }) })
    },
    resume: async () => {
      await client.call('turn.resume', { session: id })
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
      if (closed) return
      const page = store.get()
      const before = historyBefore(page)
      if (!before) return
      // The timeline and a reveal may request the same page before either has received it.
      if (earlier?.before === before && earlier.generation === page.generation) return earlier.pending
      const pending = read(before, page.generation).finally(() => {
        if (earlier?.pending === pending) earlier = null
      })
      earlier = { before, generation: page.generation, pending }
      return pending
    },
    close: () => {
      closed = true
      recovery.close()
      unfollow?.()
    },
  }
}
