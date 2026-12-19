/** Each chat owns its draft and attachments. Only a deliberate retry can resubmit a pending input. */
import {
  newRequestId,
  parseId,
  RpcError,
  field,
  isJson,
  type Attachment,
  type BusyMode,
  type NewSession,
  type QueuedInput,
  type RequestId,
  type SessionId,
  type WireClient,
} from '@hermes/wire'
import { deliver, type Journal, triage, type PendingInput } from './journal'
import { errorMessage } from '../errors'
import { ModelRoute, type ModelOwner } from '../model/route'
import { Draft } from '../model/composer'
import { UNCONFIRMED_PREFIX } from '../model/queue'
import type { SessionState } from '../state/session'
import type { Seed } from '../launch'

/** A resent message the server had and died while answering (`Receipt` `unknown`); after main's TUI's "Hermes
 * stopped unexpectedly … (the reply in progress was lost)". */
const LOST =
  'Hermes stopped while answering this · it was not run again · ↑ then enter sends it as a new message'

// History supplies a server attachment token, filename and media type, but no byte count.
type DraftFile = Pick<Attachment, 'id' | 'name' | 'mime'> & { readonly size?: number }

export class ChatInputs {
  readonly draft = new Draft()
  readonly route = new ModelRoute()
  attached: readonly DraftFile[] = []
  private readonly pending = new Map<RequestId, PendingInput>()
  private readonly busy = new Set<RequestId>()
  private adding = 0
  error: string | null = null
  /** `hermes pause` held the last message (main's words); it is back in the composer, to send after `hermes resume`. */
  private held: string | null = null
  needsHistory = false

  /** `@path` completions for the token being typed: the token they answer, and the entries. */
  private files: { readonly token: string; readonly items: readonly string[] } | null = null

  constructor(
    readonly session: SessionId,
    private readonly journal: Journal,
    private readonly client: WireClient,
    /** `display.busy_input_mode`: what a message sent while a turn runs does (see `Settings.busyMode`). */
    private readonly busyMode: () => BusyMode,
  ) {}

  owner(chat: SessionState, stored: boolean, current: () => boolean): ModelOwner {
    const before = chat.info
    return {
      client: this.client,
      session: chat.id,
      stored,
      current,
      pending: () => this.busy.size > 0 || this.pending.size > 0,
      updated: row => {
        // A session.updated event may already have delivered a newer row.
        if (chat.info === before) chat.info = row
      },
      note: text => {
        chat.notices = [...chat.notices, { level: 'info', text }]
      },
    }
  }

  /** What waits unsent, with Alt+K to send it; above it, when `hermes pause` held a send, main's words why. */
  get reminder(): string | null {
    const input = this.pending.values().next().value
    const unsent = input ? UNCONFIRMED_PREFIX + input.display : null
    return this.held !== null && unsent !== null ? `${this.held}\n${unsent}` : (this.held ?? unsent)
  }

  reload(chat: SessionState): void {
    if (chat.id !== this.session) return
    if (this.needsHistory) {
      this.error = null
      this.needsHistory = false
    }
    const { inputs, invalid } = this.journal.load(this.session)
    const { settled, pending } = triage(inputs, request => {
      const message = parseId('MessageId', request)
      return (
        chat.queue.some(q => q.request === request) ||
        (message !== null && chat.store.stub(message)?.role === 'user')
      )
    })
    this.pending.clear()
    for (const item of settled) this.journal.remove(item.request)
    for (const item of pending) if (!this.busy.has(item.request)) this.pending.set(item.request, item)
    if (invalid.length) this.error = 'Invalid pending input record: ' + invalid.join(', ')
  }

  /** Ctrl+G: the draft through `edit` (`$EDITOR`); whether the draft is now what it saved, to be sent. */
  async editDraft(edit: (text: string) => Promise<string | null>): Promise<boolean> {
    const before = this.draft.text()
    const text = await edit(before)
    if (this.draft.text() !== before) return false
    if (text === null) {
      this.error = 'the editor did not finish: set $VISUAL or $EDITOR'
      return false
    }
    // An editor that saved nothing leaves the draft as it was (main's openEditor).
    if (text.trimEnd() === '') return false
    this.draft.set(text.trimEnd())
    return true
  }

  /** Esc Esc on an empty composer: the last message you sent, and everything after it, leaves the
   * conversation and comes back into the composer to edit (`sessions.rewind`). */
  async editPrevious(chat: SessionState, current: () => boolean): Promise<void> {
    if (chat.id !== this.session || !this.draft.empty || this.attached.length || this.adding) return
    const store = chat.store
    for (let i = store.count - 1; i >= 0; i--) {
      const id = store.idAt(i)
      if (id === undefined) continue
      const row = store.body(id)
      if (row?.role !== 'user') continue
      const request = parseId('RequestId', id)
      if (!request) return
      const files = row.parts.flatMap(p =>
        p.kind === 'attachment' ? [{ id: p.attachment, name: p.name, mime: p.mime }] : [],
      )
      const text = row.parts
        .filter(p => p.kind === 'text')
        .map(p => p.text)
        .join('')
      return this.withdraw(request, text, files, current, async () => {
        const result = await this.client.call('sessions.rewind', { session: this.session, through: id })
        // The backend's plain string may contain an image description or a placeholder.
        if (!result.removed.includes(id)) return null
        return files.length ? text : result.text
      })
    }
  }

  get attachmentLabels(): string[] {
    return this.attached.map(({ name, size }) => {
      if (size === undefined) return name
      return (
        name +
        ' · ' +
        (size >= 1024 * 1024 ? `${(size / 1024 / 1024).toFixed(1)} MB` : `${Math.ceil(size / 1024)} KB`)
      )
    })
  }

  /** The `@` token at the end of the draft (`@src/he`), or null. */
  atToken(): string | null {
    const m = /(?:^|\s)(@[^\s]*)$/.exec(this.draft.text())
    return m?.[1] ?? null
  }

  /** Ask the server for entries under the `@` token being typed (once per token). */
  async refreshFiles(cwd: string): Promise<boolean> {
    const token = this.atToken()
    if (token === null) {
      this.files = null
      return false
    }
    if (this.files?.token === token) return false
    const r = await this.client
      .call('files.complete', { prefix: token.slice(1), cwd, limit: 8 })
      .catch(() => null)
    if (this.atToken() !== token) return false
    this.files = { token, items: r?.items ?? [] }
    return true
  }

  fileChoices(): readonly string[] {
    const token = this.atToken()
    return token !== null && this.files?.token === token ? this.files.items : []
  }

  /** Adds every path at once; the draft keeps them in the order given, and the first failure is the error. */
  async attach(...paths: readonly string[]): Promise<void> {
    this.adding++
    const hello = this.client.hello
    const added = await Promise.all(
      paths.map(path =>
        this.client.call('attachments.add_path', { path }).then(
          file => ({ file, path, problem: null }),
          (error: unknown) => ({ file: null, path, problem: errorMessage(error) }),
        ),
      ),
    )
    this.adding--
    const failed = added.find(result => result.problem !== null)
    if (failed) this.error = 'could not attach ' + failed.path + ': ' + failed.problem
    else if (hello !== this.client.hello)
      this.error = 'could not attach ' + paths.join(', ') + ': Connection changed'
    else this.attached = [...this.attached, ...added.flatMap(result => (result.file ? [result.file] : []))]
  }

  private item(
    text: string,
    files: readonly DraftFile[],
    replaces: RequestId | null,
    prepared = text,
    guidance?: string,
  ): PendingInput {
    return {
      request: newRequestId(),
      session: this.session,
      text,
      display: text,
      prepared,
      createdAt: this.journal.stamp(),
      replaces,
      ...(files.length ? { attachments: files.map(file => file.id) } : {}),
      ...(guidance ? { guidance } : {}),
    }
  }

  /** `hermes -q TEXT [--image PATH]`: the images attached, then the text sent as typed (main's Ink TUI). */
  async sendSeed(create: NewSession, seed: Seed): Promise<void> {
    this.error = null
    if (seed.images.length) await this.attach(...seed.images)
    if (this.error === null) await this.send(create, false, seed.text)
  }

  /**
   * Send the draft (or, with `literal`, that text: the launcher's `-q`, never parsed as a command, the
   * draft left as typed) with the attached files. `retry` resends the input the last attempt kept. `prepared`
   * is what the model gets instead of the text (`{!cmd}` spliced); the journal keeps both. `mode` overrides
   * `display.busy_input_mode` (the approval card's "tell" always steers).
   */
  async send(
    create: NewSession,
    retry = false,
    literal?: string,
    prepared?: string,
    guidance?: string,
    mode?: BusyMode,
  ): Promise<void> {
    if (this.route.changing) {
      this.error = 'Changing models. Send again once the model is ready.'
      return
    }
    if (!retry && this.adding) {
      this.error = 'Waiting for attachments. Send again once they are ready.'
      return
    }
    const item = retry
      ? this.pending.values().next().value
      : this.item(literal ?? this.draft.text(), this.attached, null, prepared, guidance)
    if (!item || this.busy.has(item.request)) return
    this.busy.add(item.request)
    this.error = null
    this.held = null
    const files = this.attached
    let lost = false
    try {
      await deliver(this.journal, this.journal.home, item, {
        clear: () => {
          if (!retry) {
            if (literal === undefined) this.draft.clear()
            this.attached = []
          }
        },
        send: async () => {
          const receipt = await this.client.call('turn.send', {
            session: this.session,
            request: item.request,
            text: item.prepared ?? item.text,
            mode: mode ?? this.busyMode(),
            create,
            ...(item.attachments ? { attachments: item.attachments } : {}),
            ...(item.guidance ? { guidance: item.guidance } : {}),
          })
          if (receipt.request !== item.request) throw new Error('Receipt belongs to another submission')
          lost = receipt.status === 'unknown'
        },
        confirmed: () => {
          this.pending.delete(item.request)
          // the server had it, and died while it ran: it is not run again (what it did is unknown), so the person
          // decides whether to send it again, as a new message (harness 34; main fences such a turn `unknown`)
          if (lost) this.error = LOST
        },
        failed: error => {
          // `hermes pause` holds new work: the server refused it outright (nothing ran; main GW-1, #134889).
          const paused = heldByPause(error)
          // Typed and the composer still empty: the words go back there and nothing is kept to resend. Anything
          // else (a retry, a spoken or launch message, or the person typing again meanwhile) stays pending as
          // any unsent message does, so no words are lost; main's words say why either way.
          if (paused !== null && !retry && literal === undefined && this.draft.empty) {
            this.journal.remove(item.request)
            this.pending.delete(item.request)
            this.draft.set(item.text)
            this.attached = files
            this.held = paused
            return
          }
          this.pending.set(item.request, item)
          if (paused !== null) this.held = paused
          else this.error = errorMessage(error)
        },
      })
    } catch (error) {
      this.error = 'input not saved: ' + errorMessage(error)
    } finally {
      this.busy.delete(item.request)
    }
  }

  takeBack(row: QueuedInput, current: () => boolean): Promise<void> {
    return this.withdraw(row.request, row.text, row.attachments, current, async () => {
      const receipt = await this.client.call('turn.unqueue', { session: this.session, request: row.request })
      return receipt.removed ? row.text : null
    })
  }

  /** Save before taking it out. On a lost reply, only a replay can settle the original request. */
  private async withdraw(
    original: RequestId,
    text: string,
    files: readonly DraftFile[],
    current: () => boolean,
    remove: () => Promise<string | null>,
  ): Promise<void> {
    if (this.busy.has(original)) return
    this.busy.add(original)
    const item = this.item(text, files, original)
    let staged = false
    try {
      this.journal.save(item, this.journal.home)
      staged = true
      const restored = await remove()
      if (restored !== null) {
        if (!current() || !this.draft.empty || this.attached.length || this.adding) {
          this.pending.set(item.request, item)
          return
        }
        this.draft.set(restored)
        this.attached = files
      }
      this.journal.remove(item.request)
    } catch (error) {
      if (
        staged &&
        error instanceof RpcError &&
        ['busy', 'not_found', 'conflict', 'invalid_params'].includes(error.kind)
      ) {
        this.journal.remove(item.request)
      } else if (staged) {
        // Re-following after a backend restart does not replay a lost history.rewound event.
        // A cached original is not evidence that the withdrawal failed.
        this.needsHistory = true
        this.error = 'Take-back unconfirmed. Reopen the chat to check the original message.'
        return
      }
      this.error = 'could not take back input: ' + errorMessage(error)
    } finally {
      this.busy.delete(original)
    }
  }
}

/** main's words when `hermes pause` held a new message (`turn.send` refused: `data.paused`), else null. */
function heldByPause(error: unknown): string | null {
  return error instanceof RpcError && isJson(error.data) && field(error.data, 'paused') === true
    ? error.message
    : null
}
