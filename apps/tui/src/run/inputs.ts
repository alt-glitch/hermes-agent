/** Each chat owns its draft and attachments. Only a deliberate retry can resubmit a pending input. */
import {
  newRequestId,
  parseId,
  type Attachment,
  type MessageId,
  type NewSession,
  type QueuedInput,
  type RequestId,
  type SessionId,
  type WireClient,
} from '@hermes/wire'
import { deliver, type Journal, triage, type PendingInput } from '../app/journal'
import { errorMessage } from '../errors'
import { Draft } from '../model/composer'
import { UNCONFIRMED_PREFIX } from '../model/queue'
import type { SessionState } from '../state/session'

export class ChatInputs {
  readonly draft = new Draft()
  attached: readonly Attachment[] = []
  private readonly pending = new Map<RequestId, PendingInput>()
  private readonly busy = new Set<RequestId>()
  private adding = 0
  error: string | null = null

  /** `@path` completions for the token being typed: the token they answer, and the entries. */
  private files: { readonly token: string; readonly items: readonly string[] } | null = null

  constructor(
    readonly session: SessionId,
    private readonly journal: Journal,
    private readonly client: WireClient,
  ) {}

  get reminder(): string | null {
    const input = this.pending.values().next().value
    return input ? UNCONFIRMED_PREFIX + input.display : null
  }

  reload(chat: SessionState): void {
    if (chat.id !== this.session) return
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

  async editDraft(edit: (text: string) => Promise<string | null>): Promise<void> {
    const before = this.draft.text()
    const text = await edit(before)
    if (this.draft.text() !== before) return
    if (text !== null) this.draft.set(text.replace(/\n+$/, ''))
    else this.error = 'the editor did not finish: set $VISUAL or $EDITOR'
  }

  /** Esc Esc on an empty composer: the last message you sent, and everything after it, leaves the
   * conversation and comes back into the composer to edit (`sessions.rewind`). */
  async editPrevious(chat: SessionState): Promise<void> {
    const store = chat.store
    let through: MessageId | undefined
    for (let i = store.count - 1; i >= 0 && through === undefined; i--) {
      const id = store.idAt(i)
      if (id !== undefined && store.body(id)?.role === 'user') through = id
    }
    if (through === undefined) return
    const r = await this.client.call('sessions.rewind', { session: this.session, through }).catch(() => null)
    if (r === null) this.error = 'could not take the last message back'
    else if (this.draft.empty) this.draft.set(r.text)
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

  async attach(path: string): Promise<void> {
    this.adding++
    const hello = this.client.hello
    try {
      const added = await this.client.call('attachments.add_path', { path })
      if (hello !== this.client.hello) throw new Error('Connection changed')
      this.attached = [...this.attached, added]
    } catch (error) {
      this.error = 'could not attach ' + path + ': ' + errorMessage(error)
    } finally {
      this.adding--
    }
  }

  private item(text: string, files: readonly Attachment[], replaces: RequestId | null): PendingInput {
    return {
      request: newRequestId(),
      session: this.session,
      text,
      display: text,
      prepared: text,
      createdAt: this.journal.stamp(),
      replaces,
      ...(files.length ? { attachments: files.map(file => file.id) } : {}),
    }
  }

  async send(create: NewSession, retry = false): Promise<void> {
    if (!retry && this.adding) {
      this.error = 'Waiting for attachments. Send again once they are ready.'
      return
    }
    const item = retry
      ? this.pending.values().next().value
      : this.item(this.draft.text(), this.attached, null)
    if (!item || this.busy.has(item.request)) return
    this.busy.add(item.request)
    this.error = null
    try {
      await deliver(this.journal, this.journal.home, item, {
        clear: () => {
          if (!retry) {
            this.draft.clear()
            this.attached = []
          }
        },
        send: async () => {
          const receipt = await this.client.call('turn.send', {
            session: this.session,
            request: item.request,
            text: item.prepared ?? item.text,
            mode: 'queue',
            create,
            ...(item.attachments ? { attachments: item.attachments } : {}),
          })
          if (receipt.request !== item.request) throw new Error('Receipt belongs to another submission')
        },
        confirmed: () => {
          this.pending.delete(item.request)
        },
        failed: error => {
          this.pending.set(item.request, item)
          this.error = errorMessage(error)
        },
      })
    } catch (error) {
      this.error = 'input not saved: ' + errorMessage(error)
    } finally {
      this.busy.delete(item.request)
    }
  }

  /** Save before taking it out. On a lost reply, only a replay can settle the original request. */
  async takeBack(row: QueuedInput, current: () => boolean): Promise<void> {
    if (this.busy.has(row.request)) return
    this.busy.add(row.request)
    const item = this.item(row.text, row.attachments, row.request)
    try {
      this.journal.save(item, this.journal.home)
      const receipt = await this.client.call('turn.unqueue', { session: this.session, request: row.request })
      if (receipt.removed) {
        if (!current() || !this.draft.empty || this.attached.length || this.adding) {
          this.pending.set(item.request, item)
          return
        }
        this.draft.set(row.text)
        this.attached = row.attachments
      }
      this.journal.remove(item.request)
    } catch (error) {
      this.error = 'could not take back input: ' + errorMessage(error)
    } finally {
      this.busy.delete(row.request)
    }
  }
}
