/**
 * The terminal UI's loop: the only module with I/O. Keys and wire events come in; the session state,
 * the draft and the overlay change; the screen is drawn from them by `views/screen.ts` on OpenTUI's
 * buffer. Pages of history are fetched when the reader nears the oldest loaded message.
 */

import { appendFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import {
  newRequestId,
  parseId,
  type Attachment,
  type Command,
  type Event,
  type MessageId,
  type NewSession,
  type Session,
  type SessionId,
} from '@hermes/wire'
import { Draft } from '../model/composer'
import { History } from '../model/history'
import { sanitize } from '../text/sanitize'
import { SessionState } from '../state/session'
import type { Launch } from '../launch'
import { Viewport } from '../transcript/viewport'
import type { Backend, Connection } from '../wire/backend'
import { layoutOptions, optionsKey, screen, type Look, type Picker, type Screen } from '../views/screen'
import { markedMatch, switcher } from '../views/switcher'
import type { ConversationRow, Match } from '../views/values'

type Preview = readonly (readonly ['user' | 'assistant', string])[]

export interface Key {
  readonly name: string
  readonly text: string
  readonly ctrl: boolean
  readonly alt: boolean
  readonly shift: boolean
}

type Overlay =
  | {
      readonly kind: 'sessions'
      readonly all: readonly Session[]
      filter: string
      index: number
      hits: readonly { session: Session; match: Match }[] | null
      tookMs: number | null
      /** A conversation Ctrl+D was pressed on once: a second press deletes it. */
      deleting: string | null
      /** The last exchange of each conversation looked at, fetched once (null while it loads). */
      readonly previews: Map<string, Preview | null>
    }
  | { readonly kind: 'history'; filter: string; index: number }
  | {
      readonly kind: 'models'
      readonly all: readonly { label: string; detail: string; provider: string; model: string }[]
      filter: string
      index: number
    }

const PAGE = 200

/**
 * A new conversation's id as `main` names a chat at this terminal: `local-` and 64 hex digits. With
 * `source: cli` the server files it as `main`'s prompt did (`local` / `cli`, its chat columns).
 */
function newLocalSessionId(): SessionId {
  const hex = Array.from(crypto.getRandomValues(new Uint8Array(32)), b =>
    b.toString(16).padStart(2, '0'),
  ).join('')
  const id = parseId('SessionId', `local-${hex}`)
  if (id === null) throw new Error('a local session id did not parse')
  return id
}

export class TerminalApp {
  private session: SessionState
  private viewport: Viewport
  private readonly draft = new Draft()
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
      if (this.session.turn.kind === 'running') this.render()
    }, 250)
    this.render()
    this.trace('first-frame')
  }

  stop(): void {
    if (this.timer !== null) clearInterval(this.timer)
    this.unfollow?.()
  }

  connectionChanged(c: Connection): void {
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
  }

  private create(): NewSession {
    return { source: 'cli', cwd: this.launch.cwd }
  }

  /** Open a stored session: its newest page, then follow its stream. */
  private async open(target: string): Promise<void> {
    const client = this.backend.client
    let id: SessionId | null
    if (target === 'latest') id = (await client.call('sessions.list', { limit: 1 })).sessions[0]?.id ?? null
    else id = parseId('SessionId', target)
    if (id === null) return
    this.unfollow?.()
    this.unfollow = null
    const [info, page] = await Promise.all([
      client.call('sessions.get', { session: id }),
      client.call('sessions.messages', { session: id, limit: PAGE }),
    ])
    this.session = new SessionState(id)
    this.session.info = info
    this.session.page(page.messages, page.more, false)
    this.viewport = this.makeViewport()
    this.stored = true
    this.unfollow = await client.follow(id, e => this.onEvent(e)).catch(() => null)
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

  private onEvent(e: Event): void {
    this.session.apply(e, Date.now() / 1000)
    if (e.kind === 'turn.started') this.stored = true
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
          this.overlay = { kind: 'history', filter: this.draft.text(), index: 0 }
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

  /** y/n/1-4 answer an approval; 1-9 pick a clarify choice. */
  private promptKey(id: string, k: Key): boolean {
    const prompt = this.session.prompts.find(p => p.id === id)
    if (prompt === undefined || k.ctrl) return false
    const respond = (answer: Parameters<TerminalApp['respond']>[1]): boolean => {
      void this.respond(prompt.id, answer)
      return true
    }
    switch (prompt.kind) {
      case 'approval': {
        const n = Number(k.text)
        const choice =
          k.text === 'y' ? 'once' : k.text === 'n' || k.name === 'escape' ? 'deny' : prompt.choices[n - 1]
        return choice === undefined ? false : respond({ kind: 'approval', decision: choice })
      }
      case 'clarify': {
        const q = prompt.questions[0]
        const n = Number(k.text)
        const pick = q?.choices[n - 1]
        if (q === undefined || pick === undefined)
          return k.name === 'escape' ? respond({ kind: 'clarify', answers: {} }) : false
        return respond({ kind: 'clarify', answers: { [q.id]: pick } })
      }
      case 'secret':
        return k.name === 'escape' ? respond({ kind: 'secret', value: null }) : false
      default: {
        const _exhaustive: never = prompt
        return _exhaustive
      }
    }
  }

  private async respond(
    prompt: string,
    answer:
      | { kind: 'approval'; decision: 'once' | 'session' | 'always' | 'deny' }
      | { kind: 'clarify'; answers: Record<string, string> }
      | { kind: 'secret'; value: string | null },
  ): Promise<void> {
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

  /**
   * The last exchange as plain lines, for the normal screen after exit (the alternate screen takes
   * the conversation with it; the prompt kept it in scrollback): your last message and the replies
   * after it, the reply's end kept when it is long.
   */
  epilogue(maxLines = 40): string {
    const store = this.session.store
    const said: string[] = []
    for (let i = store.count - 1; i >= 0; i--) {
      const id = store.idAt(i)
      const m = id === undefined ? undefined : store.body(id)
      if (m === undefined || (m.role !== 'user' && m.role !== 'assistant')) continue
      const text = sanitize(m.parts.map(p => (p.kind === 'text' ? p.text : '')).join('')).trim()
      if (text === '') continue
      said.unshift(m.role === 'user' ? `❯ ${text}` : text)
      if (m.role === 'user') break
    }
    if (said.length === 0) return ''
    const lines = said.join('\n\n').split('\n')
    const kept = lines.length > maxLines ? [lines[0] ?? '', '…', ...lines.slice(-(maxLines - 2))] : lines
    return `${kept.join('\n')}\n`
  }

  /** The text of the n-th newest assistant reply held in the transcript. */
  private lastReply(n: number): string | null {
    const store = this.session.store
    let seen = 0
    for (let i = store.count - 1; i >= 0; i--) {
      const id = store.idAt(i)
      const m = id === undefined ? undefined : store.body(id)
      const text = m?.role === 'assistant' ? m.parts.map(p => (p.kind === 'text' ? p.text : '')).join('') : ''
      if (text !== '' && ++seen === n) return text
    }
    return null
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
    const secret = this.session.prompts.find(p => p.kind === 'secret')
    if (secret !== undefined) return this.respond(secret.id, { kind: 'secret', value: text })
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
        const text = this.lastReply(Number.isInteger(n) && n > 0 ? n : 1)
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
    if (result.output !== '')
      this.session.notices = [...this.session.notices, { level: 'info', text: result.output }]
    if (result.session !== null && result.session !== this.session.id) await this.open(result.session)
    this.render()
  }

  // ---- overlays ------------------------------------------------------------------------------

  private async openSessions(): Promise<void> {
    const t0 = performance.now()
    const page = await this.backend.client.call('sessions.list', { limit: 200 }).catch(() => null)
    if (page === null) return
    this.overlay = {
      kind: 'sessions',
      all: page.sessions,
      filter: '',
      index: 0,
      hits: null,
      deleting: null,
      tookMs: performance.now() - t0,
      previews: new Map(),
    }
    this.render()
    void this.preview()
  }

  private async openModels(): Promise<void> {
    const cat = await this.backend.client.call('models.list').catch(() => null)
    if (cat === null) return
    const all = cat.providers.flatMap(p =>
      p.models.map(m => ({
        label: m.name,
        detail: `${p.name}${p.configured ? '' : ' (no key)'}`,
        provider: p.id,
        model: m.id,
      })),
    )
    this.overlay = { kind: 'models', all, filter: '', index: 0 }
    this.render()
  }

  /** Three letters or more: search every message of every session (the store's full-text index). */
  private async search(o: Extract<Overlay, { kind: 'sessions' }>): Promise<void> {
    const query = o.filter
    if (query.length < 3) {
      o.hits = null
      return
    }
    const t0 = performance.now()
    const result = await this.backend.client.call('sessions.search', { query, limit: 50 }).catch(() => null)
    if (result === null || this.overlay !== o || o.filter !== query) return
    const seen = new Set<string>()
    const hits: { session: Session; match: Match }[] = []
    for (const h of result.hits) {
      if (seen.has(h.session.id)) continue
      seen.add(h.session.id)
      hits.push({ session: h.session, match: markedMatch(h.snippet, h.message, h.role, h.at) })
    }
    o.hits = hits
    o.tookMs = performance.now() - t0
    this.render()
    void this.preview()
  }

  /** Titles and first messages that contain the filter, then sessions found by full-text search. */
  private sessionsShown(
    o: Extract<Overlay, { kind: 'sessions' }>,
  ): { session: Session; match: Match | null }[] {
    const f = o.filter.toLowerCase()
    const titled = o.all
      .filter(x => `${x.title ?? ''} ${x.preview}`.toLowerCase().includes(f))
      .map(x => ({ session: x, match: o.hits?.find(h => h.session.id === x.id)?.match ?? null }))
    if (o.hits === null) return titled
    const ids = new Set(titled.map(x => x.session.id))
    return [...titled, ...o.hits.filter(h => !ids.has(h.session.id))]
  }

  /** A wire session as the switcher's row (the catalogue's `ConversationRow`, from what the wire has today). */
  private row(x: Session, match: Match | null): ConversationRow {
    return {
      root: x.id,
      tip: x.id,
      title: x.title,
      title_source: 'derived',
      source: x.source,
      profile: '',
      model: x.model ?? '',
      started_at: x.started_at,
      last_active_at: x.last_active_at,
      counts: { messages: x.message_count, user_turns: 0, tool_calls: 0, segments: 1 },
      cost_usd: x.usage.cost_usd,
      pinned: x.pinned,
      parent: x.parent,
      cwd: x.cwd,
      preview: x.preview,
      match,
      live: x.id === this.session.id && this.session.turn.kind === 'running',
    }
  }

  /** Ctrl+D on a conversation asks; a second Ctrl+D deletes it (`sessions.delete`). The open one is not deleted. */
  private async deleteKey(o: Extract<Overlay, { kind: 'sessions' }>): Promise<void> {
    const target = this.sessionsShown(o)[o.index]?.session
    if (target === undefined) return
    if (target.id === this.session.id) {
      this.note('warning', 'this is the open conversation: /new first, then delete it')
      this.render()
      return
    }
    if (o.deleting !== target.id) {
      o.deleting = target.id
      this.render()
      return
    }
    o.deleting = null
    const done = await this.backend.client.call('sessions.delete', { session: target.id }).catch(() => null)
    if (done === null) this.note('warning', 'could not delete that conversation')
    else {
      const all = o.all.filter(x => x.id !== target.id)
      const hits = o.hits?.filter(h => h.session.id !== target.id) ?? null
      if (this.overlay === o) this.overlay = { ...o, all, hits, index: Math.max(0, o.index - 1) }
    }
    this.render()
  }

  /** Fetch the selected conversation's last exchange for the preview pane (wide terminals only). */
  private async preview(): Promise<void> {
    const o = this.overlay
    if (o?.kind !== 'sessions' || this.size().cols < 110) return
    const id = this.sessionsShown(o)[o.index]?.session.id
    if (id === undefined || o.previews.has(id)) return
    o.previews.set(id, null)
    const page = await this.backend.client
      .call('sessions.messages', { session: id, limit: 12 })
      .catch(() => null)
    if (page === null) return
    const said: ['user' | 'assistant', string][] = []
    for (const m of page.messages) {
      const text = m.parts.map(p => (p.kind === 'text' ? p.text : '')).join('')
      if ((m.role === 'user' || m.role === 'assistant') && text.trim() !== '') said.push([m.role, text])
    }
    const lastUser = said.findLastIndex(([role]) => role === 'user')
    o.previews.set(id, lastUser < 0 ? said.slice(-2) : said.slice(lastUser, lastUser + 2))
    if (this.overlay === o) this.render()
  }

  private visible(): { label: string; detail: string }[] {
    const o = this.overlay
    if (o === null) return []
    const f = o.filter.toLowerCase()
    if (o.kind === 'models') return o.all.filter(x => `${x.label} ${x.detail}`.toLowerCase().includes(f))
    if (o.kind === 'history')
      return this.history.search(o.filter).map(h => ({ label: h.replace(/\s+/g, ' '), detail: '' }))
    return this.sessionsShown(o).map(x => ({ label: x.session.title ?? x.session.preview, detail: '' }))
  }

  private overlayKey(k: Key): void {
    const o = this.overlay
    if (o === null) return
    const n = this.visible().length
    if (o.kind === 'sessions' && k.ctrl && k.name === 'd') {
      void this.deleteKey(o)
      return
    }
    if (o.kind === 'sessions') o.deleting = null
    if (k.name === 'escape' || (k.ctrl && k.name === 'c')) this.overlay = null
    else if (k.name === 'up') o.index = (o.index + n - 1) % Math.max(1, n)
    else if (k.name === 'down') o.index = (o.index + 1) % Math.max(1, n)
    else if (k.name === 'backspace') o.filter = o.filter.slice(0, -1)
    else if (k.name === 'return' || k.name === 'enter') void this.choose()
    else if (k.text !== '' && !k.ctrl && k.text >= ' ') {
      o.filter += k.text
      o.index = 0
    }
    if (o.kind === 'sessions') {
      void this.search(o)
      void this.preview()
    }
    this.render()
  }

  private async choose(): Promise<void> {
    const o = this.overlay
    this.overlay = null
    if (o === null) return
    const f = o.filter.toLowerCase()
    if (o.kind === 'history') {
      const pick = this.history.search(o.filter)[o.index]
      if (pick !== undefined) this.draft.set(pick)
    } else if (o.kind === 'sessions') {
      const s = this.sessionsShown(o)[o.index]
      if (s !== undefined) await this.open(s.session.id)
    } else {
      const m = o.all.filter(x => `${x.label} ${x.detail}`.toLowerCase().includes(f))[o.index]
      if (m !== undefined) {
        await this.backend.client
          .call('sessions.update', {
            session: this.session.id,
            model: { provider: m.provider, model: m.model },
          })
          .catch(() => null)
        this.model = m.model
      }
    }
    this.render()
  }

  // ---- drawing -------------------------------------------------------------------------------

  render(): void {
    const { cols, rows } = this.size()
    const o = this.overlay
    const picker: Picker | null =
      o === null || o.kind === 'sessions'
        ? null
        : {
            title: o.kind === 'history' ? 'history  ·  enter puts it in the composer' : 'model',
            items: this.visible(),
            index: o.index,
            filter: o.filter,
            style: 'popup',
          }
    const panel =
      o?.kind === 'sessions'
        ? (height: number) => {
            const shown = this.sessionsShown(o)
            const selected = shown[o.index]?.session.id
            return switcher({
              rows: shown.map(x => this.row(x.session, x.match)),
              total: o.all.length,
              query: o.filter,
              filters: [],
              selected: o.index,
              now: Date.now() / 1000,
              theme: this.look.theme,
              width: cols - 1,
              height,
              layout: 'split',
              preview: selected === undefined ? null : (o.previews.get(selected) ?? null),
              tookMs: o.tookMs,
              keys:
                o.deleting === null
                  ? '↑↓ select · enter open · ctrl+d delete · esc'
                  : 'ctrl+d again to delete it · any key keeps it',
            })
          }
        : undefined
    const s = screen({
      cols,
      rows,
      now: Date.now() / 1000,
      look: this.look,
      session: this.session,
      viewport: this.viewport,
      expanded: this.expanded,
      draft: { units: this.draft.view(), cursor: this.draft.cursor },
      completions:
        this.fileChoices().length > 0
          ? this.fileChoices().map(f => ({ name: `@${f}`, description: f.endsWith('/') ? 'directory' : '' }))
          : this.matches().map(c => ({ name: `/${c.name}`, description: c.description })),
      completion: this.completion,
      picker,
      ...(panel === undefined ? {} : { panel }),
      connection: this.connection.s,
      model: this.model === '' ? '…' : this.model,
      cwd: this.launch.cwd.replace(this.launch.userHome, '~'),
      placeholder: this.connection.s === 'ready' ? '' : 'starting Hermes…',
      notices: this.session.notices.slice(this.noticesFrom).slice(-3),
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

const IMAGE = /\.(png|jpe?g|gif|webp|bmp|heic)$/i

/** A paste that is one path to an image file (a drop from a file manager), unquoted; else null. */
function imagePath(text: string): string | null {
  const t = text.trim().replace(/^file:\/\//, '')
  const unquoted = /^(['"]).*\1$/.test(t) ? t.slice(1, -1) : t.replace(/\\ /g, ' ')
  return unquoted.includes('\n') || !unquoted.startsWith('/') || !IMAGE.test(unquoted) ? null : unquoted
}
