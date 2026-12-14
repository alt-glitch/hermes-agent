/**
 * Sending what the composer holds (`INVENTORY.md` §4.7, §4.8, §12): every message goes through
 * the pending-input journal, then `turn.send` with the busy mode (`display.busy_input_mode`,
 * `/busy`); while a turn runs the server queues it and the strip shows it. Also the strip's edit
 * and delete, Alt+K retry, `/queue`, `/busy`, `!cmd` and `{!cmd}`.
 */

import {
  newRequestId,
  type AttachmentId,
  type BusyMode,
  type QueuedInput,
  type RequestId,
  type SessionId,
} from '@hermes/wire'
import { busy } from '../model/turn'
import { editInPlace, InputQueue, Outbox, type QueuePort } from '../model/queue'
import type { App } from './app'
import { deliver, Journal, triage, type PendingInput } from './journal'
import { hasInterpolation, interpolate, runShell, shellOutput } from './shell'
import { errorMessage } from '../errors'

const MODES: readonly BusyMode[] = ['queue', 'steer', 'interrupt']

/** A `{!cmd}` that could not run: the whole message is refused. */
class InterpolationFailed extends Error {}

const message = errorMessage

const isBusyMode = (value: string): value is BusyMode => MODES.some(mode => mode === value)

const clip = (text: string, max: number): string => {
  const flat = text.replace(/\n/g, ' ')
  return `${flat.slice(0, max)}${flat.length > max ? '…' : ''}`
}

export class Inputs {
  readonly queue = new InputQueue()
  readonly journal: Journal
  /** The TUI's default is `queue` (main: an unintended interrupt loses work being authored). */
  mode: BusyMode = 'queue'
  private readonly outbox = new Outbox()
  /** Records of the inputs not confirmed yet, by request. */
  private readonly pending = new Map<RequestId, PendingInput>()
  private shells = 0
  private sentQueued: QueuedInput[] = []

  constructor(private readonly app: App) {
    this.journal = new Journal(app.launch.home, Date.now, () => app.backend.client.hello?.profile)
  }

  // ---- sending -----------------------------------------------------------------------------------

  get unsettled(): boolean {
    return this.pending.size > 0
  }

  /** The composer's message: journaled before the composer clears, then sent. */
  async submit(text: string, display: string | null, pastes: readonly string[]): Promise<void> {
    if (this.app.stream.problem) return
    if (this.app.route.changing) {
      this.app.transcript.note('warn', 'Changing models. Send again once the model is ready.')
      return
    }
    const app = this.app
    const session = app.session
    if (session === null) {
      app.transcript.note(
        'warn',
        'Hermes is still starting; your message was not sent. Try again in a moment.',
      )
      return
    }
    const awaiting = app.stream.pending
    if (awaiting) {
      const before = app.draft.text()
      if (!(await awaiting) || app.session !== session || app.currentPrompt() || app.draft.text() !== before)
        return
    }
    const input: PendingInput = {
      request: newRequestId(),
      session,
      text,
      display: display ?? text,
      prepared: hasInterpolation(text) ? null : text,
      createdAt: this.journal.stamp(),
      replaces: null,
    }
    try {
      await deliver(this.journal, app.launch.home, input, this.steps(input, pastes, true))
    } catch (error) {
      app.transcript.note('error', `input not saved: ${message(error)} — draft kept`)
      app.status = 'input not saved'
    }
    app.render()
  }

  /** Alt+K (and Ctrl+K, a double Enter when idle): send the first unconfirmed input again. */
  retry(): void {
    if (this.app.stream.problem) return
    const first = this.queue.unconfirmed[0]
    const input = first === undefined ? undefined : this.pending.get(first.request)
    if (input === undefined) return
    void deliver(this.journal, this.app.launch.home, input, this.steps(input, [], false)).catch(
      (error: unknown) => {
        if (this.app.session !== input.session) return
        this.app.transcript.note(
          'error',
          'retry not saved: ' + message(error) + ' — Alt+K retries the same input',
        )
        this.app.render()
      },
    )
  }

  private steps(input: PendingInput, pastes: readonly string[], fromComposer: boolean) {
    const app = this.app
    const idle = !busy(app.turn)
    const hello = app.backend.client.hello
    return {
      clear: () => {
        this.pending.set(input.request, input)
        // A retry stays visible until the same request is safely back on disk.
        if (!fromComposer) this.queue.confirm(input.request)
        if (fromComposer) {
          app.draft.clear()
          app.scroll = 0
        }
      },
      send: async () => {
        const text = await this.prepare(input)
        // An idle send draws its row at once; a queued one shows in the strip until it starts.
        if (idle && app.session === input.session) {
          app.transcript.submit(
            input.request,
            text,
            input.display === input.text ? null : input.display,
            pastes,
          )
          app.startSending(input.request, text)
        }
        app.render()
        await this.outbox.run(() => {
          if (hello !== app.backend.client.hello) throw new Error('Connection changed before submission')
          return this.send(input.session, input.request, text, this.mode, input.attachments)
        })
      },
      confirmed: () => {
        this.pending.delete(input.request)
        this.queue.confirm(input.request)
      },
      failed: (error: unknown) => {
        if (app.session !== input.session) return
        if (idle) app.refused(input.request)
        this.queue.unconfirm({ request: input.request, text: input.display })
        app.transcript.note(
          'system',
          error instanceof InterpolationFailed
            ? `not sent: {!…} could not run (${error.message}) — input retained`
            : `input retained: ${message(error)} — Alt+K retries the same submission`,
        )
        if (!busy(app.turn)) app.status = 'ready'
        app.render()
      },
    }
  }

  /** The text to send: `{!cmd}`s run once, and the result journaled before it goes out. */
  private async prepare(input: PendingInput): Promise<string> {
    if (input.prepared !== null) return input.prepared
    const app = this.app
    app.status = 'interpolating…'
    app.render()
    let prepared: string
    try {
      prepared = await interpolate(input.text, async command =>
        shellOutput(await runShell(command, app.launch.cwd)),
      )
    } catch (error) {
      throw new InterpolationFailed(message(error))
    }
    const done = { ...input, prepared, display: prepared }
    this.journal.save(done, app.launch.home)
    if (app.session === input.session) this.pending.set(input.request, done)
    return prepared
  }

  private async send(
    session: SessionId,
    request: RequestId,
    text: string,
    mode: BusyMode,
    attachments?: readonly AttachmentId[],
  ): Promise<void> {
    const receipt = await this.app.backend.client.call('turn.send', {
      session,
      request,
      text,
      mode,
      ...(attachments ? { attachments } : {}),
      create: this.app.create(),
    })
    if (receipt.request !== request) throw new Error('Receipt belongs to another submission')
    if (this.app.session !== session || attachments?.length) return
    if (receipt.status === 'redirected') {
      this.app.transcript.redirected(request, receipt.turn)
      this.app.render()
    }
    // Held until `queue.changed` shows it: an edit must see every row behind the one it edits.
    if (receipt.status === 'queued' || receipt.status === 'steered')
      this.sentQueued.push({ request, text, mode, attachments: [], held: false })
  }

  /**
   * The server's queue as this client knows it now: the last `queue.changed`, then what this
   * client queued since that the event has not shown yet.
   */
  private queueView(): QueuedInput[] {
    const server = this.queue.server
    const seen = (request: RequestId): boolean =>
      server.some(q => q.request === request) || this.app.transcript.turns().some(t => t.request === request)
    this.sentQueued = this.sentQueued.filter(q => !seen(q.request))
    return [...server, ...this.sentQueued]
  }

  // ---- the strip ---------------------------------------------------------------------------------

  /** Enter while a row is selected: the edited text takes that row's place. */
  async commitEdit(text: string): Promise<void> {
    if (this.app.stream.problem) return
    const app = this.app
    const selected = this.queue.editing
    const session = app.session
    if (selected === null || session === null) return
    const change: PendingInput = {
      request: newRequestId(),
      session,
      text,
      display: text,
      prepared: hasInterpolation(text) ? null : text,
      createdAt: this.journal.stamp(),
      replaces: null,
    }
    const clear = () => {
      this.queue.editing = null
      app.draft.clear()
    }
    try {
      if (this.pending.has(selected) && this.queue.unconfirmed.some(u => u.request === selected)) {
        if (this.pending.get(selected)?.attachments?.length)
          throw new Error('Cannot edit messages with attachments. Your draft is kept.')
        // Only retire the original after the new request has a durable record.
        const steps = this.steps(change, [], false)
        await deliver(this.journal, app.launch.home, change, {
          ...steps,
          clear: () => {
            steps.clear()
            this.queue.confirm(selected)
            this.pending.delete(selected)
            this.journal.remove(selected)
            clear()
          },
        })
        return
      }
      // Inspect the server queue only once all earlier sends have reached it.
      const hello = app.backend.client.hello
      await this.outbox.run(async () => {
        if (app.session !== session || selected !== this.queue.editing || app.draft.text() !== text) return
        if (hello !== app.backend.client.hello) throw new Error('Connection changed before edit')
        const view = this.queueView()
        const at = view.findIndex(q => q.request === selected)
        const target = view[at]
        if (!target) {
          // The turn started during editing. Keep the change as a separate reviewable input.
          this.journal.save(change, app.launch.home)
          this.retain(change)
          clear()
          return
        }
        // This terminal journals only text. Never pull an attachment from a shared queue.
        if (view.slice(at).some(row => row.attachments.length !== 0))
          throw new Error(
            'Cannot reorder messages with attachments. Wait for them to run. Your draft is kept.',
          )
        const staged = new Map<RequestId, PendingInput>()
        try {
          for (const row of view.slice(at)) {
            const body = row === target ? text : row.text
            const item: PendingInput = {
              request: row === target ? change.request : newRequestId(),
              session,
              text: body,
              display: body,
              prepared: body,
              createdAt: this.journal.stamp(),
              // New words need review even if the original starts. Unchanged followers
              // need a retry only when the server no longer has their original.
              replaces: row === target ? null : row.request,
            }
            this.journal.save(item, app.launch.home)
            staged.set(row.request, item)
          }
        } catch (error) {
          // Nothing has been withdrawn. No provisional copy should be proposed on restart.
          for (const item of staged.values()) this.journal.remove(item.request)
          throw error
        }
        clear()
        const result = await editInPlace(
          this.port(session, staged),
          target,
          view.slice(at + 1),
          text,
          row => staged.get(row.request)?.request ?? row.request,
        )
        for (const row of result.started) {
          const item = staged.get(row.request)
          if (item && row !== target) this.journal.remove(item.request)
        }
        if (!result.applied) this.retain(change)
      })
    } catch (error) {
      if (app.session === session) app.transcript.note('error', 'queue edit interrupted: ' + message(error))
    }
    app.render()
  }

  private retain(input: PendingInput): void {
    if (this.app.session !== input.session) return
    this.pending.set(input.request, input)
    this.queue.unconfirm({ request: input.request, text: input.display })
  }

  /** Every replacement is on disk before any withdrawal. Keep it there on an uncertain send. */
  private port(session: SessionId, staged: ReadonlyMap<RequestId, PendingInput>): QueuePort {
    const client = this.app.backend.client
    const hello = client.hello
    const entries = new Map(Array.from(staged.values(), input => [input.request, input]))
    return {
      send: async (request, text, mode) => {
        try {
          if (hello !== client.hello) throw new Error('Connection changed during edit')
          await this.send(session, request, text, mode)
          this.journal.remove(request)
        } catch (error) {
          const input = entries.get(request)
          if (input) this.retain(input)
          if (this.app.session === session)
            this.app.transcript.note(
              'system',
              `input retained: ${message(error)} — Alt+K retries the same submission`,
            )
        }
      },
      unqueue: async request => {
        // Only a negative receipt means the row started. On lost replies stop
        // the reorder and let reload reconcile every staged record after replay.
        if (hello !== client.hello) throw new Error('Connection changed during edit')
        return (await client.call('turn.unqueue', { session, request })).removed
      },
    }
  }

  /** Ctrl+X on the selected row. */
  remove(request: RequestId): void {
    this.queue.editing = null
    if (this.pending.has(request) && this.queue.unconfirmed.some(u => u.request === request)) {
      this.queue.confirm(request)
      this.pending.delete(request)
      this.journal.remove(request)
      return
    }
    const session = this.app.session
    if (session === null) return
    void this.app.backend.client.call('turn.unqueue', { session, request }).catch(() => undefined)
  }

  /** Another session is shown: its queue and its journal records are its own. */
  reset(): void {
    this.queue.server = []
    this.queue.unconfirmed = []
    this.queue.editing = null
    this.pending.clear()
    this.sentQueued = []
  }

  /**
   * At start: records a crashed run left for this session. Delivered ones go; the rest show as
   * unconfirmed rows for Alt+K (a resend under the same request cannot run twice).
   */
  reload(known: (request: RequestId) => boolean): void {
    const session = this.app.session
    if (session === null) return
    const { inputs, invalid } = this.journal.load(session)
    for (const name of invalid) this.app.transcript.note('error', `Invalid pending input record: ${name}`)
    const { settled, pending } = triage(inputs, known)
    for (const input of settled) this.journal.remove(input.request)
    for (const input of pending) {
      this.pending.set(input.request, input)
      this.queue.unconfirm({ request: input.request, text: input.display })
    }
  }

  // ---- commands ----------------------------------------------------------------------------------

  /** `/queue …` and `/busy …`, handled here; false for any other line. */
  command(line: string): boolean {
    const [word = '', ...rest] = line.slice(1).split(' ')
    const name = word.toLowerCase()
    const args = rest.join(' ').trim()
    if (name === 'busy') {
      this.app.transcript.note('slash', line)
      void this.busyCommand(args.toLowerCase())
      return true
    }
    if (name !== 'queue' && name !== 'q') return false
    this.app.transcript.note('slash', line)
    this.queueCommand(args)
    return true
  }

  private async busyCommand(arg: string): Promise<void> {
    const app = this.app
    if (arg === '' || arg === 'status') {
      app.transcript.note('system', `busy input mode: ${this.mode}`)
    } else if (!isBusyMode(arg)) {
      app.transcript.note('system', 'usage: /busy [queue|steer|interrupt|status]')
    } else {
      try {
        await app.backend.client.call('config.set', { changes: { 'display.busy_input_mode': arg } })
        this.mode = arg
        app.transcript.note('system', `busy input mode: ${arg}`)
      } catch (error) {
        app.transcript.note('system', `error: ${message(error)}`)
      }
    }
    app.render()
  }

  private queueCommand(payload: string): void {
    const say = (text: string): void => void this.app.transcript.note('system', text)
    const rows = this.queue.rows()
    const [head = '', ...tail] = payload.split(/\s+/)
    const verb = head.toLowerCase()
    const rest = tail.join(' ').trim()
    const usage =
      'Usage: /queue <prompt> | /queue list | /queue edit N <prompt> | /queue rm N | /queue move FROM TO | /queue clear'
    if (payload === '' || (['list', 'ls', 'show'].includes(verb) && rest === '')) {
      say(
        rows.length === 0
          ? `Queue is empty.  ${usage}`
          : [
              `Queue (${rows.length} pending):`,
              ...rows.map((r, i) => `  ${i + 1}. ${clip(r.text, 80)}`),
            ].join('\n'),
      )
      return
    }
    if (verb === 'clear' && rest === '') {
      for (const row of rows) this.remove(row.request)
      say(`Cleared ${rows.length} queued prompt${rows.length === 1 ? '' : 's'}.`)
      return
    }
    const index = /^\d+$/.test(rest.split(/\s+/)[0] ?? '') ? Number(rest.split(/\s+/)[0]) : null
    if (['rm', 'remove', 'delete', 'del', 'pop'].includes(verb) && index !== null) {
      const row = rows[index - 1]
      if (row === undefined) say(`Queue item ${index} not found. Current size: ${rows.length}`)
      else {
        this.remove(row.request)
        say(`Removed queue item ${index}: ${clip(row.text, 80)}`)
      }
      return
    }
    if ((['edit', 'set', 'move'].includes(verb) && index !== null) || verb === 'move') {
      // Main: the backend runs queued prompts in the order sent; Up and Ctrl+X edit them.
      say('The gateway runs queued prompts in the order they were sent; edit or remove one instead.')
      return
    }
    const text = verb === 'add' ? rest : payload
    if (text === '') {
      say('Usage: /queue add <prompt>')
      return
    }
    say(`queued: "${text.slice(0, 50)}${text.length > 50 ? '…' : ''}"`)
    void this.submit(text, null, [])
  }

  // ---- shell -------------------------------------------------------------------------------------

  get shellRunning(): boolean {
    return this.shells > 0
  }

  /** `!cmd`: run it here, in the session's directory; its output is a system row. */
  async shell(command: string): Promise<void> {
    const app = this.app
    this.shells += 1
    app.transcript.submit(`shell:${newRequestId()}`, `!${command}`)
    app.status = 'running…'
    app.render()
    try {
      const result = await runShell(command, app.launch.cwd)
      const out = shellOutput(result)
      if (out !== '') app.transcript.note('system', out)
      if (result.code !== 0 || out === '') app.transcript.note('system', `exit ${result.code}`)
    } catch (error) {
      app.transcript.note('system', `error: ${message(error)}`)
    } finally {
      this.shells -= 1
      if (!busy(app.turn)) {
        app.status = 'ready'
        app.lastTurnEnded = Date.now()
      }
      app.render()
    }
  }
}
