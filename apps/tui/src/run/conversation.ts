/**
 * The conversation on screen: its state, its transcript window, its stream, and the moves between
 * conversations (a new draft, a stored one opened, one a command created, older pages, a jump to a message).
 * What the rest of the screen does when it changes (a secret, an overlay, the window title) is the host's.
 */

import type { Event, MessageId, SessionId, Unfollow, WireClient } from '@hermes/wire'
import { SessionState } from '../state/session'
import { Viewport } from '../transcript/viewport'
import { readSession, SessionStream } from '../wire/session-stream'
import { newLocalSessionId, recordActive } from './answers'
import type { ChatInputs } from './inputs'
import { trace } from './trace'
import { ContextWindows } from './windows'

const PAGE = 200

/** How the person leaves the conversation on screen for good: `/new`, a switch to another one, or the exit. */
export type Leaving = 'new' | 'switch' | 'exit'

/**
 * The stamp `main` writes on a conversation a terminal leaves for good, by its kind: a `tui` one (main's Ink UI,
 * ui-tui useSessionLifecycle) or a chat at this terminal (`cli`, main's prompt: /new, /resume, exit), which is how
 * this terminal files its own. The server applies it only to a row of that kind, once nobody else follows it.
 */
export function endReason(source: string, leaving: Leaving): Unfollow['end_reason'] {
  if (source === 'tui') return leaving === 'exit' ? 'tui_shutdown' : 'tui_close'
  return leaving === 'new' ? 'new_session' : leaving === 'switch' ? 'resumed_other' : 'cli_close'
}

export interface ConversationHost {
  client(): WireClient
  /** The conversation on screen's draft and route. */
  inputs(): ChatInputs
  /** The launcher's file naming the conversation to resume after a quit, if any. */
  activeSessionFile(): string | null
  /** Another conversation is on screen: what belonged to the last one starts over. */
  left(): void
  /** An event on the conversation's stream, after the conversation applied it. */
  event(e: Event): void
  /** The source a new conversation is created with here (`cli`, or the launcher's `HERMES_TUI_SOURCE`). */
  source(): string
  work(action: Promise<void>): Promise<void>
  note(level: 'info' | 'warning' | 'error', text: string): void
  render(): void
  stopped(): boolean
}

export class Conversation {
  session = new SessionState(newLocalSessionId())
  viewport = this.makeViewport()
  /** The server has a row for it (opened, or its first turn started). */
  stored = false
  /** Counts each move to another conversation: a reply that comes back after one is dropped. */
  navigation = 0
  /** `/new TITLE`: the name the next new conversation is stored with. */
  title: string | null = null
  readonly stream: SessionStream
  private fetching: Promise<void> | null = null
  /** The text of every message seen waiting in the queue, by request, until its turn finishes. */
  private readonly waited = new Map<string, string>()

  /** Context windows by conversation and model (`session.info`), asked once each. */
  private readonly windows: ContextWindows

  constructor(private readonly host: ConversationHost) {
    this.stream = new SessionStream(() => host.render())
    this.windows = new ContextWindows(
      session =>
        host
          .client()
          .call('session.info', { session })
          .then(info => info.context_window)
          .catch(() => null),
      session => {
        if (session === this.session.id && !host.stopped()) host.render()
      },
    )
  }

  /** Its context window once it is stored, asked for once (null until it is known). */
  window(): number | null {
    return this.stored ? this.windows.of(this.session.id, this.session.info?.model ?? '') : null
  }

  private makeViewport(): Viewport {
    const s = this.session
    return new Viewport(s.store, {
      tool: call => s.tool(call, Date.now() / 1000),
      calls: id => s.callsOf(id),
      delegated: call => s.delegated(call, Date.now() / 1000),
      ended: message => s.endOf(message),
      background: call => {
        const process = s.processOf(call.call)
        return process === undefined ? undefined : { process, now: Date.now() / 1000 }
      },
    })
  }

  /** Follow *id*'s stream; false when it was refused (the conversation cannot be shown). */
  follow(id: SessionId): Promise<boolean> {
    return this.stream.select(this.host.client(), id, e => {
      this.apply(e)
      this.host.event(e)
    })
  }

  activate(id: SessionId, stored: boolean, leaving?: Leaving): void {
    this.title = null
    this.navigation++
    // Leaving one conversation for another ends it for good, as main's terminals do (`/new`, a switch).
    const left = this.stream.session
    this.stream.clear(left !== null && left !== id && leaving ? this.endReason(leaving) : undefined)
    this.session = new SessionState(id)
    this.viewport = this.makeViewport()
    this.stored = stored
    this.host.left()
  }

  /** The stamp for leaving the conversation on screen: by the kind its row has (a draft has this terminal's). */
  endReason(leaving: Leaving): Unfollow['end_reason'] {
    return endReason(this.session.info?.source ?? this.host.source(), leaving)
  }

  /** Open a stored session: its newest page, then follow its stream. */
  async open(target: SessionId | Promise<SessionId>): Promise<void> {
    const client = this.host.client()
    const request = ++this.navigation
    const { info, page } = await readSession(client, target, PAGE)
    if (this.host.stopped() || request !== this.navigation) return
    const id = info.id
    this.activate(id, true, 'switch')
    this.session.info = info
    this.host.inputs().route.observe(info)
    this.session.page(page.messages, page.more, false)
    if (!(await this.follow(id))) return
    this.host.inputs().reload(this.session)
    void this.host.work(this.session.work.reset(client))
    recordActive(this.host.activeSessionFile(), id)
    this.host.render()
    trace('session-drawn')
  }

  /**
   * The conversation a command started from a draft (a skill sent as its first turn), when its row cannot be
   * read yet: it is followed as a new one, like a first send, and is stored at its `turn.started`.
   */
  async adopt(id: SessionId): Promise<void> {
    const kept = this.session.notices
    this.activate(id, false)
    this.session.notices = kept
    await this.follow(id)
  }

  /** The next older page; a caller while one is on its way waits for that one. */
  older(): Promise<void> {
    this.fetching ??= this.fetchOlder().finally(() => (this.fetching = null))
    return this.fetching
  }

  private async fetchOlder(): Promise<void> {
    const session = this.session
    const before = session.oldest()
    if (before === undefined || !session.store.more) return
    const page = await this.host
      .client()
      .call('sessions.messages', { session: session.id, before, limit: PAGE })
    if (session !== this.session) return
    session.page(page.messages, page.more, true)
    this.host.render()
  }

  /** The transcript opened at *message*, older pages loaded until it is there. */
  async jump(session: SessionState, message: MessageId): Promise<void> {
    if (session !== this.session) return
    if (session.store.stub(message) === undefined) {
      const before = session.oldest()
      if (session.store.more) await this.older()
      if (session.oldest() === before)
        return this.host.note('warning', 'that message is no longer in this chat')
      return this.jump(session, message)
    }
    this.viewport.anchor = { kind: 'at', id: message, row: 0 }
    this.host.render()
  }

  /** What an event on its stream changes in the conversation. */
  private apply(e: Event): void {
    const client = this.host.client()
    if (e.kind === 'reset' && this.stream.subscribed && this.stored)
      void this.host.work(this.session.work.reset(client))
    if (e.kind === 'queue.changed') for (const q of e.queue) this.waited.set(q.request, q.text)
    const queued = e.kind === 'turn.finished' ? this.waited.get(e.request) : undefined
    if (e.kind === 'turn.finished') this.waited.delete(e.request)
    this.session.apply(e, Date.now() / 1000)
    const inputs = this.host.inputs()
    // A queued message the server refused before it ran (a skill changed while it waited) comes back to an
    // empty composer, so it can be checked and sent again; a newer draft is never replaced.
    if (e.kind === 'turn.finished' && e.outcome === 'failed' && queued !== undefined && inputs.draft.empty)
      inputs.draft.set(queued)
    if (e.kind === 'session.updated') inputs.route.observe(e.session)
    if (e.kind === 'turn.started' && !this.stored) {
      this.stored = true
      recordActive(this.host.activeSessionFile(), this.session.id) // the launcher's resume epilogue names it
      // `/new TITLE`: the stored row takes the name a person gave it (the model's title never replaces it).
      const [session, title] = [this.session.id, this.title]
      if (title !== null)
        void this.host.work(client.call('sessions.update', { session, title }).then(() => undefined))
    }
  }
}
