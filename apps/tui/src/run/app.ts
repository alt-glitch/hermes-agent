/**
 * The terminal UI's loop: the only module with I/O. Keys and wire events come in; the session state,
 * the draft and the overlay change; the screen is drawn from them by `views/screen.ts` on OpenTUI's
 * buffer. Pages of history are fetched when the reader nears the oldest loaded message.
 */

import { PruneReminder } from '@hermes/terminal-model/prune-reminder'
import { randomUUID } from 'node:crypto'
import { appendFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import {
  newRequestId,
  parseId,
  type Answer,
  type Command,
  type Event,
  type NewSession,
  type SessionId,
} from '@hermes/wire'
import { ChatInputs } from './inputs'
import { Journal } from '../app/journal'
import { readSession, resolveResume, SessionStream } from '../wire/session-stream'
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
  private readonly journal: Journal
  private readonly drafts = new Map<SessionId, ChatInputs>()
  private get inputs(): ChatInputs {
    const id = this.session.id
    const existing = this.drafts.get(id)
    if (existing) return existing
    const inputs = new ChatInputs(id, this.journal, this.backend.client)
    this.drafts.set(id, inputs)
    return inputs
  }

  private get draft() {
    return this.inputs.draft
  }
  private readonly secret = new SecretEntry()
  private readonly history: History
  private overlay: Overlay | null = null
  private commands: readonly Command[] = []
  private completion = 0
  private connection: Connection = { s: 'starting' }
  private readonly stream = new SessionStream(() => this.render())
  private navigation = 0
  private stored = false
  private fetching = false
  private lastEsc = 0
  /** Notices before this index were seen before the last send and are no longer shown. */
  private noticesFrom = 0
  private readonly expanded = new Set<string>()
  private timer: ReturnType<typeof setInterval> | null = null
  private everReady = false
  // Shared metrics' launch-to-ready time, once per TUI process; the backend latches on the launch id too,
  // so a restarted backend never counts it twice (`main`'s startupLatency.ts).
  private readonly launchId = randomUUID()
  private readyReported = false
  /** Set by `stop`: nothing is drawn after it (the renderer is being torn down). */
  private stopped = false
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
    this.journal = new Journal(launch.home, Date.now, () => backend.client.hello?.profile)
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
    this.stream.clear()
  }

  connectionChanged(c: Connection): void {
    this.secret.clear()
    this.connection = c
    switch (c.s) {
      case 'ready':
        if (this.everReady) this.note('info', 'Hermes is back')
        void this.updateWork(this.boot(!this.everReady))
        this.everReady = true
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

  private async boot(first: boolean): Promise<void> {
    const client = this.backend.client
    if (first && this.launch.resume !== null)
      await this.updateWork(this.open(resolveResume(client, this.launch.resume)))
    else if (this.stored && this.inputs.needsHistory) await this.open(this.session.id)
    const session = this.session
    if (this.stopped || !(await this.stream.select(client, session.id, e => this.onEvent(e)))) return
    this.inputs.reload(this.session)
    const [commands, info] = await Promise.all([
      client.call('commands.list').catch(() => null),
      client.call('session.info', { session: this.session.id, create: this.create() }).catch(() => null),
    ])
    if (session !== this.session || this.stopped) return
    if (commands !== null) this.commands = commands.commands
    if (info && !this.inputs.route.selection.model) this.inputs.route.observe(info)
    this.render()
    this.trace('ready')
    this.reportReady()
    this.checkDisk()
  }

  /** Node's process start is the earliest moment the TUI owns: its uptime at the first ready is the launch
   *  latency. The backend buckets it and drops it unless the profile opted in; fire and forget. */
  private reportReady(): void {
    if (this.readyReported) return
    this.readyReported = true
    const elapsed = Math.round(process.uptime() * 1000)
    const report = { surface: 'tui', elapsed_ms: elapsed, launch_id: this.launchId } as const
    this.backend.client.call('shared_metrics.startup_latency', report).catch(() => null)
  }

  private create(): NewSession {
    return { source: 'cli', cwd: this.launch.cwd, ...this.launch.creation, ...this.inputs.route.selection }
  }

  private activate(id: SessionId, stored: boolean): void {
    this.navigation++
    this.stream.clear()
    this.secret.focus(null)
    this.history.reset()
    this.overlay = null
    this.noticesFrom = 0
    this.session = new SessionState(id)
    this.viewport = this.makeViewport()
    this.stored = stored
    this.inputs.route.active = this.launch.creation.model ?? null
  }

  /** Open a stored session: its newest page, then follow its stream. */
  private async open(target: SessionId | Promise<SessionId>): Promise<void> {
    const client = this.backend.client
    const request = ++this.navigation
    const { info, page } = await readSession(client, target, PAGE)
    if (this.stopped || request !== this.navigation) return
    const id = info.id
    this.activate(id, true)
    this.session.info = info
    this.inputs.route.observe(info)
    this.session.page(page.messages, page.more, false)
    if (!(await this.stream.select(client, id, e => this.onEvent(e)))) return
    this.inputs.reload(this.session)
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
    if (e.kind === 'reset' && this.stream.subscribed && this.stored)
      void this.updateWork(this.session.work.reset(this.backend.client))
    this.session.apply(e, Date.now() / 1000)
    if (e.kind === 'session.updated') this.inputs.route.observe(e.session)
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
    const session = this.session
    const before = session.oldest()
    if (this.fetching || before === undefined || !this.session.store.more) return
    this.fetching = true
    try {
      const page = await this.backend.client.call('sessions.messages', {
        session: this.session.id,
        before,
        limit: PAGE,
      })
      if (session !== this.session) return
      session.page(page.messages, page.more, true)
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
    await this.inputs.attach(path)
    this.render()
  }

  key(k: Key): void {
    if (this.secret.active) {
      this.secret.key(k, this.session.id, this.backend.client)
      return this.render()
    }
    if (this.overlay !== null) return this.overlayKey(k)
    if (k.alt && k.name === 'k' && this.inputs.reminder) {
      if (this.stream.problem) return
      void this.inputs.send(this.create(), true).then(() => this.render())
      return
    }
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
          void this.inputs.editDraft(this.chrome.edit).then(() => this.render())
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
        const files = this.inputs.fileChoices()
        const token = this.inputs.atToken()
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
          if (twice) {
            const chat = this.session
            void this.inputs.editPrevious(chat, () => this.session === chat).then(() => this.render())
          } else this.note('info', 'esc again to edit your last message')
        }
        this.lastEsc = twice ? 0 : now
        break
      }
      case 'backspace':
        if (this.draft.empty && this.inputs.attached.length > 0)
          this.inputs.attached = this.inputs.attached.slice(0, -1)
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
        if (this.inputs.fileChoices().length > 0) {
          const n = this.inputs.fileChoices().length
          this.completion = (this.completion + n - 1) % n
        } else if (matches.length > 0)
          this.completion = (this.completion + matches.length - 1) % matches.length
        else if (this.draft.empty && this.session.queue.length > 0) void this.unqueueLast()
        else if (this.draft.empty || this.draft.onFirstLine()) this.recall(-1)
        else this.draft.vertical(-1)
        break
      case 'down':
        if (this.inputs.fileChoices().length > 0)
          this.completion = (this.completion + 1) % this.inputs.fileChoices().length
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

  private async refreshFiles(): Promise<void> {
    const inputs = this.inputs
    if ((await inputs.refreshFiles(this.launch.cwd)) && inputs === this.inputs) {
      this.completion = 0
      this.render()
    }
  }

  /** Up on an empty composer with messages queued: take the newest back into the draft to edit. */
  private async unqueueLast(): Promise<void> {
    const last = this.session.queue.at(-1)
    if (last === undefined) return
    const current = this.session
    await this.inputs.takeBack(last, () => current === this.session)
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
    if (text.trim() === '' || (this.stream.problem && !text.startsWith('/'))) return
    const pending = this.stream.pending
    if (pending && !text.startsWith('/')) {
      const session = this.session
      if (
        !(await pending) ||
        session !== this.session ||
        this.stopped ||
        this.draft.text() !== text ||
        session.prompts.length
      )
        return
    }
    this.noticesFrom = this.session.notices.length
    this.history.add(text)
    this.viewport.toBottom()
    if (text.startsWith('/')) {
      this.draft.clear()
      return this.command(text)
    }
    const clarify = this.session.prompts.find(p => p.kind === 'clarify')
    if (clarify?.kind === 'clarify' && clarify.questions[0] !== undefined) {
      this.draft.clear()
      return this.respond(clarify.id, { kind: 'clarify', answers: { [clarify.questions[0].id]: text } })
    }
    await this.inputs.send(this.create())
    this.render()
  }

  private async command(line: string): Promise<void> {
    const [word = ''] = line.slice(1).split(/\s+/)
    // Shared metrics count each command a person types once, locally handled ones too; the backend keeps
    // only its registry name (`main`'s reportSlashCommand). Fire and forget.
    this.backend.client.call('shared_metrics.slash_command', { command: line }).catch(() => null)
    switch (word) {
      case 'quit':
      case 'exit':
      case 'q':
        return this.quit(0)
      case 'ps':
        return this.openWork('processes')
      case 'agents':
        return this.openWork('agents')
      case 'resume': {
        const target = line.slice(7).trim()
        if (!target) return this.openSessions()
        return this.updateWork(this.open(resolveResume(this.backend.client, target)))
      }
      case 'sessions':
        return this.openSessions()
      case 'model':
        return this.updateWork(this.openModels(line.slice(6).trim()))
      case 'new':
      case 'clear':
        this.activate(newLocalSessionId(), false)
        await this.stream.select(this.backend.client, this.session.id, e => this.onEvent(e))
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
    const owner = this.navigation
    const result = await this.backend.client
      .call('commands.run', { request: newRequestId(), line, session: this.session.id })
      .catch((error: unknown) => ({
        output: error instanceof Error ? error.message : String(error),
        session: null,
      }))
    if (this.stopped || owner !== this.navigation) return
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
    const owner = this.session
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
    if (!sw || this.stopped || owner !== this.session || this.overlay) return
    this.overlay = { kind: 'sessions', switcher: sw }
    this.render()
  }

  private async openModels(args: string): Promise<void> {
    const session = this.session
    const route = this.inputs.route
    const stored = this.stored
    const owner = this.inputs.owner(
      session,
      stored,
      () => !this.stopped && session === this.session && this.stored === stored,
    )
    const menu = await Menu.modelCommand(owner, route, args, p => void this.updateWork(p))
    if (menu && owner.current() && !this.overlay) this.overlay = { kind: 'menu', menu }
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
    const { error, reminder } = this.inputs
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
          : this.inputs.fileChoices().length > 0
            ? this.inputs.fileChoices().map(f => ({
                name: `@${f}`,
                description: f.endsWith('/') ? 'directory' : '',
              }))
            : this.matches().map(c => ({ name: `/${c.name}`, description: c.description })),
      completion: this.completion,
      picker,
      ...(panel === undefined ? {} : { panel }),
      connection: this.connection.s,
      model: this.session.info?.model || this.inputs.route.active?.model || '…',
      cwd: this.launch.cwd.replace(this.launch.userHome, '~'),
      placeholder: this.connection.s === 'ready' ? '' : 'starting Hermes…',
      notices: [
        ...this.session.notices.slice(this.noticesFrom).slice(-3),
        ...(this.stream.problem ? [{ level: 'error' as const, text: this.stream.problem }] : []),
        ...(error ? [{ level: 'error' as const, text: error }] : []),
        ...(reminder ? [{ level: 'warning' as const, text: reminder }] : []),
        ...(this.reminder.hint ? [{ level: 'warning' as const, text: this.reminder.hint }] : []),
      ],
      attachments: this.inputs.attachmentLabels,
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
