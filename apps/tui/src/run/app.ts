/**
 * The terminal UI's loop: the only module with I/O. Keys and wire events come in; the session state,
 * the draft and the overlay change; the screen is drawn from them by `views/screen.ts` on OpenTUI's
 * buffer. Pages of history are fetched when the reader nears the oldest loaded message.
 */

import { appendFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import {
  newRequestId,
  newSessionId,
  parseId,
  type Command,
  type Event,
  type NewSession,
  type Session,
  type SessionId,
} from '@hermes/wire'
import { Draft } from '../model/composer'
import { History } from '../model/history'
import { SessionState } from '../state/session'
import type { Launch } from '../launch'
import { Viewport } from '../transcript/viewport'
import type { Backend, Connection } from '../wire/backend'
import { layoutOptions, optionsKey, screen, type Look, type Picker, type Screen } from '../views/screen'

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
      hits: readonly { session: Session; snippet: string }[] | null
    }
  | {
      readonly kind: 'models'
      readonly all: readonly { label: string; detail: string; provider: string; model: string }[]
      filter: string
      index: number
    }

const PAGE = 200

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
    } = { title: () => {}, notify: () => {}, copy: () => false },
  ) {
    this.session = new SessionState(newSessionId())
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
    if (c.s === 'ready') void this.boot()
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
    return { source: 'tui', cwd: this.launch.cwd }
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
    this.draft.paste(text)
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
          this.draft.undo()
          break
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
          this.draft.set(matches[this.completion % matches.length]?.name ?? this.draft.text())
          void this.submit()
        } else void this.submit()
        break
      case 'linefeed':
        this.draft.insert('\n')
        break
      case 'tab': {
        const m = matches[this.completion % Math.max(1, matches.length)]
        if (m !== undefined) this.draft.set(`${m.name} `)
        break
      }
      case 'escape': {
        const now = Date.now()
        if (busy && now - this.lastEsc < 500) void this.interrupt()
        else if (!this.draft.empty && now - this.lastEsc < 500) {
          this.history.add(this.draft.text())
          this.draft.clear()
        }
        this.lastEsc = now
        break
      }
      case 'backspace':
        this.draft.backspace()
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
        if (matches.length > 0) this.completion = (this.completion + matches.length - 1) % matches.length
        else if (this.draft.empty && this.session.queue.length > 0) void this.unqueueLast()
        else if (this.draft.empty || this.draft.onFirstLine()) this.recall(-1)
        else this.draft.vertical(-1)
        break
      case 'down':
        if (matches.length > 0) this.completion = (this.completion + 1) % matches.length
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
        }
    }
    this.render()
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
    await this.backend.client
      .call('turn.send', {
        session: this.session.id,
        request: newRequestId(),
        text,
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
        this.session = new SessionState(newSessionId())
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
    const page = await this.backend.client.call('sessions.list', { limit: 200 }).catch(() => null)
    if (page === null) return
    this.overlay = { kind: 'sessions', all: page.sessions, filter: '', index: 0, hits: null }
    this.render()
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
    const result = await this.backend.client.call('sessions.search', { query, limit: 50 }).catch(() => null)
    if (result === null || this.overlay !== o || o.filter !== query) return
    const seen = new Set<string>()
    const hits: { session: Session; snippet: string }[] = []
    for (const h of result.hits) {
      if (seen.has(h.session.id)) continue
      seen.add(h.session.id)
      hits.push({ session: h.session, snippet: h.snippet })
    }
    o.hits = hits
    this.render()
  }

  private sessionsShown(o: Extract<Overlay, { kind: 'sessions' }>): { session: Session; detail: string }[] {
    const f = o.filter.toLowerCase()
    const titled = o.all
      .filter(s => `${s.title ?? ''} ${s.preview}`.toLowerCase().includes(f))
      .map(s => ({ session: s, detail: `${ago(s.last_active_at)} · ${s.message_count} msgs` }))
    if (o.hits === null) return titled
    const ids = new Set(titled.map(t => t.session.id))
    const found = o.hits
      .filter(h => !ids.has(h.session.id))
      .map(h => ({ session: h.session, detail: `“${h.snippet.replace(/\s+/g, ' ')}”` }))
    return [...titled, ...found]
  }

  private visible(): { label: string; detail: string }[] {
    const o = this.overlay
    if (o === null) return []
    const f = o.filter.toLowerCase()
    if (o.kind === 'models') return o.all.filter(x => `${x.label} ${x.detail}`.toLowerCase().includes(f))
    return this.sessionsShown(o).map(x => ({
      label: x.session.title ?? x.session.preview.slice(0, 60),
      detail: x.detail,
    }))
  }

  private overlayKey(k: Key): void {
    const o = this.overlay
    if (o === null) return
    const n = this.visible().length
    if (k.name === 'escape' || (k.ctrl && k.name === 'c')) this.overlay = null
    else if (k.name === 'up') o.index = (o.index + n - 1) % Math.max(1, n)
    else if (k.name === 'down') o.index = (o.index + 1) % Math.max(1, n)
    else if (k.name === 'backspace') o.filter = o.filter.slice(0, -1)
    else if (k.name === 'return' || k.name === 'enter') void this.choose()
    else if (k.text !== '' && !k.ctrl && k.text >= ' ') {
      o.filter += k.text
      o.index = 0
    }
    if (o.kind === 'sessions') void this.search(o)
    this.render()
  }

  private async choose(): Promise<void> {
    const o = this.overlay
    this.overlay = null
    if (o === null) return
    const f = o.filter.toLowerCase()
    if (o.kind === 'sessions') {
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
      o === null
        ? null
        : {
            title: o.kind === 'sessions' ? 'sessions' : 'model',
            items: this.visible(),
            index: o.index,
            filter: o.filter,
            style: 'popup',
          }
    const s = screen({
      cols,
      rows,
      now: Date.now() / 1000,
      look: this.look,
      session: this.session,
      viewport: this.viewport,
      expanded: this.expanded,
      draft: { units: this.draft.view(), cursor: this.draft.cursor },
      completions: this.matches().map(c => ({ name: `/${c.name}`, description: c.description })),
      completion: this.completion,
      picker,
      connection: this.connection.s,
      model: this.model === '' ? '…' : this.model,
      cwd: this.launch.cwd.replace(this.launch.userHome, '~'),
      placeholder: this.connection.s === 'ready' ? '' : 'starting Hermes…',
      notices: this.session.notices.slice(this.noticesFrom).slice(-3),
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

function ago(at: number): string {
  const s = Date.now() / 1000 - at
  if (s < 60) return 'now'
  if (s < 3600) return `${Math.floor(s / 60)}m ago`
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`
  return `${Math.floor(s / 86400)}d ago`
}
