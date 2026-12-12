/**
 * The terminal UI's loop: the only module with I/O. Keys and wire events come in; the session state,
 * the draft and the overlay change; the screen is drawn from them by `views/screen.ts` on OpenTUI's
 * buffer. Pages of history are fetched when the reader nears the oldest loaded message.
 */

import { PruneReminder } from '@hermes/terminal-model/prune-reminder'
import { appendFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import {
  newRequestId,
  parseId,
  type Answer,
  type Attachment,
  type Command,
  type Event,
  type MessageId,
  type NewSession,
  type SessionId,
} from '@hermes/wire'
import { Draft } from '../model/composer'
import { SecretEntry } from '../model/secret'
import { History } from '@hermes/terminal-model/history'
import { SessionState } from '../state/session'
import type { Launch } from '../launch'
import { Viewport } from '../transcript/viewport'
import type { Backend, Connection } from '../wire/backend'
import { layoutOptions, optionsKey, screen, type Look, type Screen } from '../views/screen'
import type { Key } from './key'
import { answerKey, epilogue, imagePath, newLocalSessionId, nthReply } from './answers'
import { Switcher } from './switcher'
import { Menu } from './menu'
import { WorkPanel } from './work'

type Overlay =
  | { readonly kind: 'work'; readonly panel: WorkPanel }
  | { readonly kind: 'sessions'; readonly switcher: Switcher }
  | { readonly kind: 'menu'; readonly menu: Menu }

const PAGE = 200

export class TerminalApp {
  private readonly reminder = new PruneReminder()
  private checkDisk(): void {
    void this.reminder.refresh(this.backend.client, detail => {
      if (this.stopped) return
      if (detail) this.note('warning', detail)
      this.render()
    })
  }

  private session: SessionState
  private viewport: Viewport
  private readonly draft = new Draft()
  private readonly secret = new SecretEntry()
  private readonly history: History
  private overlay: Overlay | null = null
  private commands: readonly Command[] = []
  private completion = 0
  private connection: Connection = { s: 'starting' }
  private unfollow: (() => void) | null = null
  private stored = false
  private model = ''
  private fetching = false
  private lastEsc = 0
  /** Notices before this index were seen before the last send and are no longer shown. */
  private noticesFrom = 0
  private readonly expanded = new Set<string>()
  private timer: ReturnType<typeof setInterval> | null = null
  private everReady = false
  /** Set by `stop`: nothing is drawn after it (the renderer is being torn down). */
  private stopped = false
  /** `@path` completions for the token being typed: the token they answer, and the entries. */
  private files: { readonly token: string; readonly items: readonly string[] } | null = null
  /** Images attached to the next message (`attachments.add_path`), in the order added. */
  private attached: Attachment[] = []

  constructor(
    private readonly launch: Launch,
    private readonly backend: Backend,
    private look: Look,
    private readonly size: () => { readonly cols: number; readonly rows: number },
    private readonly draw: (s: Screen) => void,
    private readonly quit: (code: number) => void,
    private readonly chrome: {
      readonly title: (text: string) => void
      readonly notify: (text: string) => void
      readonly copy: (text: string) => boolean
      /** Stop the process as a shell's job (Ctrl+Z); the terminal is restored first and taken back on `fg`. */
      readonly suspend: () => void
      /** The draft in `$VISUAL`/`$EDITOR`; the edited text, or null when the editor failed. */
      readonly edit: (text: string) => Promise<string | null>
    } = { title: () => {}, notify: () => {}, copy: () => false, suspend: () => {}, edit: async () => null },
  ) {
    this.session = new SessionState(newLocalSessionId())
    this.viewport = this.makeViewport()
    this.history = new History(join(launch.home, '.hermes_history'))
  }

  private makeViewport(): Viewport {
    const s = this.session
    return new Viewport(s.store, {
      tool: call => s.tool(call, Date.now() / 1000),
      calls: id => s.callsOf(id),
    })
  }

  /** Milestones for the benchmark (`HERMES_TERMINAL_TRACE=<file>`): wall-clock ms since the epoch. */
  private trace(name: string): void {
    const file = process.env['HERMES_TERMINAL_TRACE']
    if (file === undefined || file === '') return
    appendFileSync(
      file,
      `${JSON.stringify({ name, at: performance.timeOrigin + performance.now(), rss: process.memoryUsage().rss })}\n`,
    )
  }

  start(): void {
    this.timer = setInterval(() => {
      if (this.session.turn.kind === 'running' || this.overlay?.kind === 'work') this.render()
    }, 250)
    this.render()
    this.trace('first-frame')
  }

  stop(): void {
    this.stopped = true
    if (this.timer !== null) clearInterval(this.timer)
    this.unfollow?.()
  }

  connectionChanged(c: Connection): void {
    this.secret.clear()
    this.connection = c
    switch (c.s) {
      case 'ready':
        if (this.everReady) this.note('info', 'Hermes is back')
        this.everReady = true
        void this.boot()
        break
      case 'lost':
        this.note(
          'warning',
          `Hermes's backend stopped (${c.code === null ? 'a signal' : `exit ${c.code}`}); restarting…`,
        )
        break
      case 'failed':
        this.note('error', `${c.reason}. /logs shows what it said; restart hermes to try again`)
        break
      case 'starting':
        break
      default: {
        const _exhaustive: never = c
        return _exhaustive
      }
    }
    this.render()
  }

  private async boot(): Promise<void> {
    const client = this.backend.client
    if (this.launch.resume !== null && !this.stored) await this.open(this.launch.resume)
    if (this.unfollow === null)
      this.unfollow = await client.follow(this.session.id, e => this.onEvent(e)).catch(() => null)
    const [commands, info] = await Promise.all([
      client.call('commands.list').catch(() => null),
      client.call('session.info', { session: this.session.id, create: this.create() }).catch(() => null),
    ])
    if (commands !== null) this.commands = commands.commands
    if (info !== null) this.model = info.model
    this.render()
    this.trace('ready')
    this.checkDisk()
  }

  private create(): NewSession {
    return { source: 'cli', cwd: this.launch.cwd, ...this.launch.creation }
  }

  /** Open a stored session: its newest page, then follow its stream. */
  private async open(target: string): Promise<void> {
    const client = this.backend.client
    let id: SessionId | null
    if (target === 'latest') id = (await client.call('sessions.list', { limit: 1 })).sessions[0]?.id ?? null
    else id = parseId('SessionId', target)
    if (id === null) return
    const [info, page] = await Promise.all([
      client.call('sessions.get', { session: id }),
      client.call('sessions.messages', { session: id, limit: PAGE }),
    ])
    this.unfollow?.()
    this.unfollow = null
    this.secret.focus(null)
    this.session = new SessionState(id)
    this.session.info = info
    this.session.page(page.messages, page.more, false)
    this.viewport = this.makeViewport()
    this.stored = true
    this.unfollow = await client.follow(id, e => this.onEvent(e)).catch(() => null)
    void this.updateWork(this.session.work.reset(client))
    this.recordActive(id)
    this.render()
    this.trace('session-drawn')
  }

  private recordActive(id: SessionId): void {
    if (this.launch.activeSessionFile === null) return
    try {
      writeFileSync(this.launch.activeSessionFile, JSON.stringify({ session_id: id }), { mode: 0o600 })
    } catch {
      // the launcher's epilogue is best effort
    }
  }

  private async updateWork(action: Promise<void>): Promise<void> {
    const session = this.session
    try {
      await action
    } catch (error) {
      if (session === this.session) this.note('error', String(error))
    }
    if (session === this.session) this.render()
  }

  private onEvent(e: Event): void {
    if (e.kind === 'reset' && this.unfollow !== null && this.stored)
      void this.updateWork(this.session.work.reset(this.backend.client))
    this.session.apply(e, Date.now() / 1000)
    this.secret.focus(this.session.prompts[0])
    if (e.kind === 'turn.started' && !this.stored) {
      this.stored = true
      this.recordActive(this.session.id) // the launcher's resume epilogue names it after exit
    }
    const name = this.session.info?.title ?? 'Hermes'
    if (e.kind === 'turn.started') this.chrome.title(`⏳ ${name}`)
    if (e.kind === 'prompt.opened') {
      this.chrome.title(`⚠ ${name}`)
      this.chrome.notify('Hermes is waiting for your answer')
    }
    if (e.kind === 'turn.finished') {
      this.chrome.title(`✓ ${name}`)
      this.chrome.notify(e.error === null ? 'Hermes finished' : 'Hermes stopped with an error')
    }
    this.render()
  }

  private async older(): Promise<void> {
    const before = this.session.oldest()
    if (this.fetching || before === undefined || !this.session.store.more) return
    this.fetching = true
    try {
      const page = await this.backend.client.call('sessions.messages', {
        session: this.session.id,
        before,
        limit: PAGE,
      })
      this.session.page(page.messages, page.more, true)
    } finally {
      this.fetching = false
    }
    this.render()
  }

  // ---- input ---------------------------------------------------------------------------------

  /** A wheel notch scrolls three rows (towards older for `up`). */
  wheel(direction: 'up' | 'down'): void {
    if (this.overlay !== null) return
    const { cols, rows } = this.size()
    const opts = layoutOptions({ cols, look: this.look, expanded: this.expanded })
    this.viewport.scroll(direction === 'up' ? 3 : -3, rows, opts, optionsKey(this.look))
    this.render()
  }

  paste(text: string): void {
    if (this.secret.active) {
      this.secret.insert(text)
      return this.render()
    }
    if (this.overlay?.kind === 'work' && this.overlay.panel.editor) {
      this.overlay.panel.editor.paste(text)
      return this.render()
    }
    if (this.overlay !== null) return
    const path = imagePath(text)
    if (path !== null) {
      void this.attach(path)
      return
    }
    this.draft.paste(text)
    this.render()
  }

  /** An image file on this machine attached to the next message. */
  private async attach(path: string): Promise<void> {
    const a = await this.backend.client.call('attachments.add_path', { path }).catch((error: unknown) => {
      this.note(
        'warning',
        `could not attach ${path}: ${error instanceof Error ? error.message : String(error)}`,
      )
      return null
    })
    if (a !== null) this.attached = [...this.attached, a]
    this.render()
  }

  key(k: Key): void {
    if (this.secret.active) {
      this.secret.key(k, this.session.id, this.backend.client)
      return this.render()
    }
    if (this.overlay !== null) return this.overlayKey(k)
    const prompt = this.session.prompts[0]
    if (prompt !== undefined && this.draft.empty && this.promptKey(prompt.id, k)) return
    const { rows } = this.size()
    const page = Math.max(4, rows - 8)
    const opts = layoutOptions({ cols: this.size().cols, look: this.look, expanded: this.expanded })
    const okey = optionsKey(this.look)
    const busy = this.session.turn.kind === 'running'
    const matches = this.matches()
    if (k.text === '\x1f') {
      this.draft.undo() // Ctrl+_ (readline's undo); Ctrl+Z suspends
      return this.render()
    }
    if (k.ctrl) {
      switch (k.name) {
        case 'c':
          if (!this.draft.empty) this.draft.clear()
          else if (busy) void this.interrupt()
          else return this.quit(0)
          break
        case 'd':
          if (this.draft.empty) return this.quit(0)
          break
        case 'b':
          return this.openWork('processes')
        case 'x':
          void this.openSessions()
          return
        case 'a':
          this.draft.home()
          break
        case 'e':
          this.draft.end()
          break
        case 'u':
          this.draft.killToLineStart()
          break
        case 'k':
          this.draft.killToLineEnd()
          break
        case 'w':
          this.draft.deleteWordBack()
          break
        case 'z':
          return this.chrome.suspend()
        case 'r':
          this.overlay = {
            kind: 'menu',
            menu: Menu.history(this.history, this.draft.text(), text => this.draft.set(text)),
          }
          break
        case 'o':
          return this.cycleDetails()
        case 'g':
          void this.editDraft()
          return
        case 'y':
          this.draft.redo()
          break
        case 'p':
          this.draft.toggleChip()
          break
        case 'l':
          break
        default:
          return
      }
      return this.render()
    }
    switch (k.name) {
      case 'return':
      case 'enter':
        if (k.shift || k.alt) this.draft.insert('\n')
        else if (matches.length > 0 && !this.draft.text().includes(' ')) {
          const pick = matches[this.completion % matches.length]
          if (pick !== undefined) this.draft.set(`/${pick.name}`)
          void this.submit()
        } else void this.submit()
        break
      case 'linefeed':
        this.draft.insert('\n')
        break
      case 'tab': {
        const files = this.fileChoices()
        const token = this.atToken()
        const pick = files[this.completion % Math.max(1, files.length)]
        if (pick !== undefined && token !== null) {
          const text = this.draft.text()
          this.draft.set(
            `${text.slice(0, text.length - token.length)}@${pick}${pick.endsWith('/') ? '' : ' '}`,
          )
          this.completion = 0
          void this.refreshFiles()
          break
        }
        const m = matches[this.completion % Math.max(1, matches.length)]
        if (m !== undefined) this.draft.set(`${m.name} `)
        break
      }
      case 'escape': {
        const now = Date.now()
        const twice = now - this.lastEsc < 800
        if (busy && twice) void this.interrupt()
        else if (!this.draft.empty && twice) {
          this.history.add(this.draft.text())
          this.draft.clear()
        } else if (!busy && this.draft.empty && this.stored) {
          if (twice) void this.editPrevious()
          else this.note('info', 'esc again to edit your last message')
        }
        this.lastEsc = twice ? 0 : now
        break
      }
      case 'backspace':
        if (this.draft.empty && this.attached.length > 0) this.attached = this.attached.slice(0, -1)
        else this.draft.backspace()
        void this.refreshFiles()
        break
      case 'delete':
        this.draft.deleteForward()
        break
      case 'left':
        if (k.alt) this.draft.wordLeft()
        else this.draft.left()
        break
      case 'right':
        if (k.alt) this.draft.wordRight()
        else this.draft.right()
        break
      case 'up':
        if (this.fileChoices().length > 0) {
          const n = this.fileChoices().length
          this.completion = (this.completion + n - 1) % n
        } else if (matches.length > 0)
          this.completion = (this.completion + matches.length - 1) % matches.length
        else if (this.draft.empty && this.session.queue.length > 0) void this.unqueueLast()
        else if (this.draft.empty || this.draft.onFirstLine()) this.recall(-1)
        else this.draft.vertical(-1)
        break
      case 'down':
        if (this.fileChoices().length > 0) this.completion = (this.completion + 1) % this.fileChoices().length
        else if (matches.length > 0) this.completion = (this.completion + 1) % matches.length
        else if (this.draft.onLastLine()) this.recall(1)
        else this.draft.vertical(1)
        break
      case 'pageup':
        this.viewport.scroll(page, rows, opts, okey)
        break
      case 'pagedown':
        this.viewport.scroll(-page, rows, opts, okey)
        break
      case 'home':
        if (this.draft.empty) this.viewport.toTop()
        else this.draft.home()
        break
      case 'end':
        if (this.draft.empty) this.viewport.toBottom()
        else this.draft.end()
        break
      default:
        if (k.text !== '' && !k.alt && k.text >= ' ') {
          this.draft.insert(k.text)
          this.completion = 0
          void this.refreshFiles()
        }
    }
    this.render()
  }

  /** Tool results folded to three lines, shown whole, or not at all (Ctrl+O, `/details`). */
  private cycleDetails(to?: 'some' | 'all' | 'none'): void {
    const order = { some: 3, all: 100_000, none: 0 } as const
    const now = this.look.toolLines === 3 ? 'some' : this.look.toolLines === 0 ? 'none' : 'all'
    const next = to ?? (now === 'some' ? 'all' : now === 'all' ? 'none' : 'some')
    this.look = { ...this.look, toolLines: order[next] }
    this.note(
      'info',
      `details: ${next === 'some' ? 'tool results folded to 3 lines' : next === 'all' ? 'tool results in full' : 'tool results hidden'}`,
    )
    this.render()
  }

  private async editDraft(): Promise<void> {
    const text = await this.chrome.edit(this.draft.text())
    if (text !== null) this.draft.set(text.replace(/\n+$/, ''))
    else this.note('warning', 'the editor did not finish: set $VISUAL or $EDITOR')
    this.render()
  }

  /** Esc Esc on an empty composer: the last message you sent, and everything after it, leaves the
   * conversation and comes back into the composer to edit (`sessions.rewind`). */
  private async editPrevious(): Promise<void> {
    const store = this.session.store
    let through: MessageId | undefined
    for (let i = store.count - 1; i >= 0 && through === undefined; i--) {
      const id = store.idAt(i)
      if (id !== undefined && store.body(id)?.role === 'user') through = id
    }
    if (through === undefined) return
    const r = await this.backend.client
      .call('sessions.rewind', { session: this.session.id, through })
      .catch(() => null)
    if (r === null) this.note('warning', 'could not take the last message back')
    else if (this.draft.empty) this.draft.set(r.text)
    this.render()
  }

  /** The `@` token at the end of the draft (`@src/he`), or null. */
  private atToken(): string | null {
    const m = /(?:^|\s)(@[^\s]*)$/.exec(this.draft.text())
    return m?.[1] ?? null
  }

  /** Ask the server for entries under the `@` token being typed (once per token). */
  private async refreshFiles(): Promise<void> {
    const token = this.atToken()
    if (token === null) {
      this.files = null
      return
    }
    if (this.files?.token === token) return
    const r = await this.backend.client
      .call('files.complete', { prefix: token.slice(1), cwd: this.launch.cwd, limit: 8 })
      .catch(() => null)
    if (this.atToken() !== token) return
    this.files = { token, items: r?.items ?? [] }
    this.completion = 0
    this.render()
  }

  private fileChoices(): readonly string[] {
    const token = this.atToken()
    return token !== null && this.files?.token === token ? this.files.items : []
  }

  /** Up on an empty composer with messages queued: take the newest back into the draft to edit. */
  private async unqueueLast(): Promise<void> {
    const last = this.session.queue.at(-1)
    if (last === undefined) return
    const r = await this.backend.client
      .call('turn.unqueue', { session: this.session.id, request: last.request })
      .catch(() => null)
    if (r?.removed === true && this.draft.empty) this.draft.set(last.text)
    this.render()
  }

  private recall(direction: -1 | 1): void {
    const text = this.history.step(direction, this.draft.text())
    if (text !== null) this.draft.set(text)
  }

  private promptKey(id: string, k: Key): boolean {
    const prompt = this.session.prompts.find(p => p.id === id)
    const answer = prompt === undefined ? null : answerKey(prompt, k)
    if (prompt === undefined || answer === null) return false
    void this.respond(prompt.id, answer)
    return true
  }

  private async respond(prompt: string, answer: Answer): Promise<void> {
    const id = parseId('PromptId', prompt)
    if (id === null) return
    await this.backend.client
      .call('turn.respond', { session: this.session.id, prompt: id, answer })
      .catch(() => null)
  }

  private matches(): readonly Command[] {
    const text = this.draft.text()
    if (!text.startsWith('/') || text.includes(' ')) return []
    const word = text.slice(1)
    return this.commands
      .filter(c => c.name.startsWith(word) || c.aliases.some(a => a.startsWith(word)))
      .slice(0, 8)
  }

  private note(level: 'info' | 'warning' | 'error', text: string): void {
    this.session.notices = [...this.session.notices, { level, text }]
  }

  /** The last exchange as plain lines, for the normal screen after a quit. */
  epilogue(): string {
    return epilogue(this.session.store)
  }

  private async interrupt(): Promise<void> {
    await this.backend.client.call('turn.interrupt', { session: this.session.id }).catch(() => null)
  }

  private async submit(): Promise<void> {
    const text = this.draft.text()
    if (text.trim() === '') return
    this.draft.clear()
    this.noticesFrom = this.session.notices.length
    this.history.add(text)
    this.viewport.toBottom()
    if (text.startsWith('/')) return this.command(text)
    // a prompt that may answer a clarify question in words
    const clarify = this.session.prompts.find(p => p.kind === 'clarify')
    if (clarify !== undefined && clarify.kind === 'clarify' && clarify.questions[0] !== undefined)
      return this.respond(clarify.id, { kind: 'clarify', answers: { [clarify.questions[0].id]: text } })
    const sending = this.attached
    this.attached = []
    await this.backend.client
      .call('turn.send', {
        session: this.session.id,
        request: newRequestId(),
        text,
        ...(sending.length > 0 ? { attachments: sending.map(a => a.id) } : {}),
        mode: 'queue',
        create: this.create(),
      })
      .catch((error: unknown) => {
        this.session.notices = [
          ...this.session.notices,
          { level: 'error', text: error instanceof Error ? error.message : String(error) },
        ]
      })
    this.render()
  }

  private async command(line: string): Promise<void> {
    const [word = ''] = line.slice(1).split(/\s+/)
    switch (word) {
      case 'quit':
      case 'exit':
      case 'q':
        return this.quit(0)
      case 'ps':
        return this.openWork('processes')
      case 'agents':
        return this.openWork('agents')
      case 'resume':
      case 'sessions':
        return this.openSessions()
      case 'model':
        if (line.trim() === '/model') return this.openModels()
        break
      case 'new':
      case 'clear':
        this.unfollow?.()
        this.unfollow = null
        this.session = new SessionState(newLocalSessionId())
        this.viewport = this.makeViewport()
        this.stored = false
        this.unfollow = await this.backend.client
          .follow(this.session.id, e => this.onEvent(e))
          .catch(() => null)
        return this.render()
      case 'copy': {
        const n = Number(line.trim().split(/\s+/)[1] ?? '1')
        const text = nthReply(this.session.store, Number.isInteger(n) && n > 0 ? n : 1)
        const ok = text !== null && this.chrome.copy(text)
        this.note(ok ? 'info' : 'warning', ok ? `copied ${text.length} characters` : 'nothing to copy')
        return this.render()
      }
      case 'details': {
        const arg = line.trim().split(/\s+/)[1]
        return this.cycleDetails(arg === 'all' || arg === 'none' || arg === 'some' ? arg : undefined)
      }
      case 'image': {
        const path = line.trim().slice('/image'.length).trim()
        if (path === '') this.note('info', 'usage: /image PATH (or paste or drop an image file)')
        else await this.attach(path.replace(/^~(?=\/)/, this.launch.userHome))
        return this.render()
      }
      case 'logs': {
        const lines = this.backend.lines()
        this.note('info', lines.length === 0 ? 'the backend has said nothing' : lines.slice(-12).join('\n'))
        return this.render()
      }
      case 'compact':
        this.look = { ...this.look, density: this.look.density === 'compact' ? 'comfortable' : 'compact' }
        return this.render()
      default:
        break
    }
    const result = await this.backend.client
      .call('commands.run', { request: newRequestId(), line, session: this.session.id })
      .catch((error: unknown) => ({
        output: error instanceof Error ? error.message : String(error),
        session: null,
      }))
    if (/^\/autoprune(?:\s|$)/i.test(line)) this.checkDisk()
    if (result.output !== '')
      this.session.notices = [...this.session.notices, { level: 'info', text: result.output }]
    if (result.session !== null && result.session !== this.session.id) await this.open(result.session)
    this.render()
  }

  // ---- overlays ------------------------------------------------------------------------------

  private openWork(tab: WorkPanel['tab']): void {
    this.overlay = { kind: 'work', panel: new WorkPanel(tab) }
    this.render()
  }

  private workKey(panel: WorkPanel, k: Key): void {
    const { activity, work } = this.session
    const action = panel.key(activity, k)
    if (action?.kind === 'close' || action?.kind === 'open') this.overlay = null
    if (action?.kind === 'open') void this.updateWork(this.open(action.session))
    if (action?.kind === 'stop') void this.updateWork(work.stop(this.backend.client, action.process))
    if (action?.kind === 'control') void this.updateWork(panel.send(work, this.backend.client, action))
    this.render()
  }

  private async openSessions(): Promise<void> {
    const sw = await Switcher.open({
      client: this.backend.client,
      current: () => ({ id: this.session.id, running: this.session.turn.kind === 'running' }),
      cols: () => this.size().cols,
      theme: () => this.look.theme,
      note: (level, text) => this.note(level, text),
      render: () => this.render(),
      open: async id => {
        if (this.overlay?.kind === 'sessions') this.overlay = null
        await this.open(id)
      },
    })
    if (sw === null) return
    this.overlay = { kind: 'sessions', switcher: sw }
    this.render()
  }

  private async openModels(): Promise<void> {
    const cat = await this.backend.client.call('models.list').catch(() => null)
    if (cat === null) return
    const session = this.session.id
    const menu = Menu.models(cat, model => {
      void this.backend.client
        .call('sessions.update', { session, model })
        .then(() => {
          if (this.session.id === session) this.model = model.model
          return this.render()
        })
        .catch((error: unknown) => {
          this.note('error', String(error))
          this.render()
        })
    })
    this.overlay = { kind: 'menu', menu }
    this.render()
  }

  private overlayKey(k: Key): void {
    const o = this.overlay
    if (o === null) return
    if (o.kind === 'work') return this.workKey(o.panel, k)
    const menu = o.kind === 'sessions' ? o.switcher : o.menu
    if (!menu.key(k) && this.overlay === o) this.overlay = null
    this.render()
  }

  // ---- drawing -------------------------------------------------------------------------------

  render(): void {
    if (this.stopped) return
    const { cols, rows } = this.size()
    const o = this.secret.active ? null : this.overlay
    const picker = o?.kind === 'menu' ? o.menu : null
    const panel =
      o?.kind === 'sessions'
        ? (height: number) => o.switcher.panel(height)
        : o?.kind === 'work'
          ? (height: number) =>
              o.panel.panel(this.session.activity, Math.max(1, cols - 1), height, this.look.theme)
          : undefined
    const editor = o?.kind === 'work' ? o.panel.editor : undefined
    const draft = editor ?? this.draft
    const s = screen({
      cols,
      rows,
      now: Date.now() / 1000,
      look: this.look,
      session: this.session,
      viewport: this.viewport,
      expanded: this.expanded,
      draft: this.secret.active
        ? { units: Array.from(this.secret.mask), cursor: 0 }
        : { units: draft.view(), cursor: draft.cursor },
      editingPanel: !!editor,
      completions:
        editor || this.secret.active
          ? []
          : this.fileChoices().length > 0
            ? this.fileChoices().map(f => ({
                name: `@${f}`,
                description: f.endsWith('/') ? 'directory' : '',
              }))
            : this.matches().map(c => ({ name: `/${c.name}`, description: c.description })),
      completion: this.completion,
      picker,
      ...(panel === undefined ? {} : { panel }),
      connection: this.connection.s,
      model: this.model === '' ? '…' : this.model,
      cwd: this.launch.cwd.replace(this.launch.userHome, '~'),
      placeholder: this.connection.s === 'ready' ? '' : 'starting Hermes…',
      notices: [
        ...this.session.notices.slice(this.noticesFrom).slice(-3),
        ...(this.reminder.hint ? [{ level: 'warning' as const, text: this.reminder.hint }] : []),
      ],
      attachments: this.attached.map(
        a =>
          `${a.name} · ${a.size >= 1024 * 1024 ? `${(a.size / 1024 / 1024).toFixed(1)} MB` : `${Math.ceil(a.size / 1024)} KB`}`,
      ),
    })
    this.draw(s)
    if (this.viewport.anchor.kind === 'at' && this.session.store.more) {
      const win = this.viewport.window(
        rows,
        layoutOptions({ cols, look: this.look, expanded: this.expanded }),
        optionsKey(this.look),
      )
      if (win.wantsOlder) void this.older()
    }
  }
}
