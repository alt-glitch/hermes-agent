/**
 * The terminal UI's loop: the only module with I/O. Keys and wire events come in; the session state,
 * the draft and the overlay change; the screen is drawn from them by `views/screen.ts` on OpenTUI's
 * buffer. Pages of history are fetched when the reader nears the oldest loaded message.
 */

import { PruneReminder } from '@hermes/terminal-model/prune-reminder'
import { randomUUID } from 'node:crypto'
import { join } from 'node:path'
import {
  newRequestId,
  parseId,
  type Answer,
  type Command,
  type Event,
  type NewSession,
  type QueuedInput,
  type MessageId,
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
import { FULL_DETAILS } from '../transcript/layout'
import type { Backend, Connection } from '../wire/backend'
import { layoutOptions, optionsKey, screen, type Look, type Screen } from '../views/screen'
import type { Key } from './key'
import type { Over } from '../ui/root'
import { Asking } from './asking'
import { epilogue, imagePath, newLocalSessionId, nthReply, recordActive } from './answers'
import { Menu } from './menu'
import { clientCommand, palette, type ClientHost } from './commands'
import { Overlays } from './overlays'
import { ComposerKeys } from './composer'
import { hasInterpolation, interpolate, shellText, spliced } from './shell'
import { helpRows } from '../views/help'
import { faces, Strings } from '../strings'
import { Confirm } from './confirm'
import { heard, pressed, Voice } from './voice'
import { DEFAULT_SETTINGS, indicatorFrames, readProfile, type Settings } from './settings'
import { errorMessage } from '../errors'
import { trace } from './trace'
import { notices, over } from './frame'
import { serverCommand, type ServerCommandHost } from './server-command'
import { ContextWindows } from './windows'
import { byPerson } from '../views/turn'

const PAGE = 200

export class TerminalApp {
  private readonly reminder = new PruneReminder()
  private checkDisk = () =>
    void this.reminder.refresh(this.backend.client, detail => {
      if (!this.stopped && detail) this.note('warning', detail)
      if (!this.stopped) this.render()
    })

  private session: SessionState
  private viewport: Viewport
  private readonly journal: Journal
  private readonly drafts = new Map<SessionId, ChatInputs>()
  private get inputs(): ChatInputs {
    const id = this.session.id
    const existing = this.drafts.get(id)
    if (existing) return existing
    const inputs = new ChatInputs(id, this.journal, this.backend.client, () => this.settings.busyMode)
    this.drafts.set(id, inputs)
    return inputs
  }

  private get draft() {
    return this.inputs.draft
  }
  private readonly secret = new SecretEntry()
  private readonly asking = new Asking()
  private strings = new Strings()
  private readonly voice = new Voice()
  private settings: Settings = DEFAULT_SETTINGS
  private profileRead = false
  /** `/new TITLE`: the name the next new conversation is stored with. */
  private title: string | null = null
  private readonly history: History
  private readonly overlays = new Overlays({
    session: () => this.session,
    client: () => this.backend.client,
    inputs: () => this.inputs,
    stored: () => this.stored,
    stopped: () => this.stopped,
    cols: () => this.size().cols,
    theme: () => this.look.theme,
    open: id => this.open(id),
    work: action => this.updateWork(action),
    jump: (session, message) => this.jump(session, message),
    note: (level, text) => this.note(level, text),
    render: () => this.render(),
  })
  private commands: readonly Command[] = []
  private connection: Connection = { s: 'starting' }
  private readonly stream = new SessionStream(() => this.render())
  private navigation = 0
  private stored = false
  private fetching: Promise<void> | null = null
  /** Notices before this index were seen before the last send and are no longer shown. */
  private noticesFrom = 0
  /** The double-Esc hint, shown only while a second Esc would act on it. */
  private armed: { readonly text: string; readonly timer: ReturnType<typeof setTimeout> } | null = null
  private readonly expanded = new Set<string>()
  private timer: ReturnType<typeof setInterval> | null = null
  private lastTick = 0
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
    private readonly draw: (s: Screen, over: Over) => void,
    private readonly quit: (code: number) => void,
    private readonly chrome: {
      readonly title: (text: string) => void
      readonly notify: (text: string) => void
      readonly copy: (text: string) => boolean
      /** Stop the process as a shell's job (Ctrl+Z); the terminal is restored first and taken back on `fg`. */
      readonly suspend: () => void
      /** The draft in `$VISUAL`/`$EDITOR`; the edited text, or null when the editor failed. */
      readonly edit: (text: string) => Promise<string | null>
      /** Mouse tracking on or off (`/mouse`); whether it is now on. */
      readonly mouse?: (on?: boolean) => boolean
      /** `hermes ARGS` in this terminal with the UI suspended (`/setup`): its exit code, or why it did not start. */
      readonly hermes?: (
        args: readonly string[],
      ) => Promise<{ readonly code: number | null; readonly error?: string }>
    } = { title: () => {}, notify: () => {}, copy: () => false, suspend: () => {}, edit: async () => null },
  ) {
    this.session = new SessionState(newLocalSessionId())
    this.viewport = this.makeViewport()
    this.journal = new Journal(launch.home, Date.now, () => backend.client.hello?.profile)
    this.history = new History(join(launch.home, '.hermes_history'))
  }

  private readonly composer = new ComposerKeys({
    inputs: () => this.inputs,
    history: () => this.history,
    commands: () => this.commands,
    cwd: () => this.launch.cwd,
    render: () => this.render(),
    unqueueLast: () => {
      const [last, current] = [this.session.queue.at(-1), this.session]
      if (last !== undefined) void this.takeBackQueued(last, current)
      return last !== undefined
    },
    interrupt: () => void this.interrupt(),
    stored: () => this.stored,
    takeBackLast: () => {
      const chat = this.session
      void this.inputs.editPrevious(chat, () => this.session === chat).then(() => this.render())
    },
    arm: (text, ms) => this.arm(text, ms),
  })

  /** What the terminal's own commands (`./commands`) may do. */
  private readonly host: ClientHost = {
    quit: code => this.quit(code),
    openWork: tab => this.overlays.work(tab),
    openSessions: () => this.overlays.sessions(),
    resume: target => this.updateWork(this.open(resolveResume(this.backend.client, target))),
    openModels: args => this.updateWork(this.overlays.models(args)),
    fresh: async title => {
      this.activate(newLocalSessionId(), false)
      this.title = title || null
      await this.stream.select(this.backend.client, this.session.id, e => this.onEvent(e))
    },
    hermes: async args => {
      const run = this.chrome.hermes
      if (run === undefined) return { code: null, error: 'this terminal cannot hand itself over' }
      const done = await run(args)
      this.render()
      return done
    },
    reread: () => this.readProfile(),
    busy: () => this.session.turn.kind === 'running',
    confirmsDestructive: () => this.settings.confirmDestructive && !this.launch.noConfirm,
    confirm: ask => {
      this.overlays.menu(new Confirm(ask, () => void this.updateWork(ask.onYes())))
    },
    strings: () => this.strings,
    setting: async key => {
      const read = await this.backend.client.call('config.get', { keys: [key] }).catch(() => null)
      return read?.values[key]
    },
    save: async (key, value) => {
      try {
        await this.backend.client.call('config.set', { changes: { [key]: value } })
      } catch (error) {
        this.note('error', errorMessage(error))
        return false
      }
      await this.readProfile()
      return true
    },
    reply: n => nthReply(this.session.store, n),
    copy: text => this.chrome.copy(text),
    cycleDetails: level => this.cycleDetails(level),
    attach: path => this.attach(path),
    logs: () => this.backend.lines(),
    compact: on => {
      this.look = {
        ...this.look,
        density: (on ?? this.look.density !== 'compact') ? 'compact' : 'comfortable',
      }
      return this.look.density === 'compact'
    },
    forward: line => this.serverCommand(line),
    focus: on => {
      if (on !== undefined) this.look = { ...this.look, focus: on }
      return this.look.focus === true
    },
    find: text => this.overlays.find(text),
    note: (level, text) => this.note(level, text),
    userHome: () => this.launch.userHome,
    sessionId: () => this.session.id,
    heapdumps: () => this.launch.heapdumps,
    mouse: on => this.chrome.mouse?.(on) ?? false,
    themeInfo: () => ({
      mode: this.look.theme.name === 'day' || this.look.theme.name === 'light' ? 'light' : 'dark',
      env: this.launch.themeEnv,
      theme: this.look.theme,
    }),
    voice: () => ({ state: this.voice, key: this.settings.recordKey.label }),
  }

  private makeViewport(): Viewport {
    const s = this.session
    return new Viewport(s.store, {
      tool: call => s.tool(call, Date.now() / 1000),
      calls: id => s.callsOf(id),
      delegated: call => s.delegated(call, Date.now() / 1000),
      ended: message => s.endOf(message),
      background: call => {
        const process = s.processOf(call.call, call.arguments)
        return process === undefined ? undefined : { process, now: Date.now() / 1000 }
      },
    })
  }

  start(): void {
    this.timer = setInterval(() => {
      if (this.session.turn.kind === 'running' || this.overlays.current?.kind === 'work') return this.render()
      // Background work alone moves at the clock's pace (1 Hz), not the spinner's: a long-running server
      // started an hour ago must not redraw the screen four times a second while you read (SPEC §0.4).
      const second = Math.floor(Date.now() / 1000)
      if (second !== this.lastTick && this.liveWork()) {
        this.lastTick = second
        this.render()
      }
    }, 250)
    this.render()
    trace('first-frame')
  }

  /** Context windows by session and model (`session.info`), fetched once each. */
  private readonly windows = new ContextWindows(
    session =>
      this.backend.client
        .call('session.info', { session })
        .then(info => info.context_window)
        .catch(() => null),
    session => {
      if (session === this.session.id && !this.stopped) this.render()
    },
  )

  /** The open conversation's context window, asked for once it is stored (null until it is known). */
  private windowOf(): number | null {
    if (!this.stored || this.connection.s !== 'ready') return null
    return this.windows.of(this.session.id, this.session.info?.model ?? '')
  }

  /** A background process or a delegated agent runs: its clock and spinner keep moving while you read. */
  private liveWork(): boolean {
    const { processes, delegations } = this.session.activity
    return (
      processes.some(p => p.state.kind === 'running') ||
      delegations.some(d => d.children.some(c => c.state.kind === 'running' || c.state.kind === 'queued'))
    )
  }

  stop(): void {
    this.stopped = true
    this.arm(null)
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
        if (this.session.lost(Date.now() / 1000))
          this.note(
            'warning',
            '■ the running turn was lost with the backend · ↑ then enter sends your message again',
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
      this.readProfile(), // the words, settings and skin are the profile's from the first ready frame
    ])
    if (session !== this.session || this.stopped) return
    if (commands !== null) this.commands = palette(commands.commands)
    if (info && !this.inputs.route.selection.model) this.inputs.route.observe(info)
    this.render()
    trace('ready')
    this.reportReady()
    this.checkDisk()
    if (!first || this.launch.seed === null) return
    await this.inputs.sendSeed(this.create(), this.launch.seed)
    this.render()
  }

  /** The profile's language (`main`'s TUI pack; English carries none), display settings and skin, read at start
   * and again when the config changes. */
  private async readProfile(): Promise<void> {
    const profile = await readProfile(this.backend.client, this.launch.theme)
    if (this.stopped) return
    if (profile.strings !== null) this.strings = profile.strings
    this.settings = profile.settings
    const indicator = indicatorFrames(profile.settings.indicator, faces(this.strings))
    // The launch's profile turns mouse tracking off (`/mouse off` kept it); it never turns on what the launch
    // turned off. Later reads leave it to `/mouse`: a read its own save started could land after the next
    // `/mouse` and undo it.
    if (!this.profileRead && !profile.settings.mouse) this.chrome.mouse?.(false)
    this.profileRead = true
    const { reasoning, reasoningFull, compact, focus } = profile.settings
    const density = compact ? 'compact' : 'comfortable'
    this.look = { ...this.look, theme: profile.theme, indicator, reasoning, reasoningFull, density, focus }
    this.render()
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

  /** The draft would be created with nothing but this terminal's source and folder. */
  private bareDraft(): boolean {
    return (
      Object.keys(this.launch.creation).length === 0 && Object.keys(this.inputs.route.selection).length === 0
    )
  }

  private create(): NewSession {
    return { source: 'cli', cwd: this.launch.cwd, ...this.launch.creation, ...this.inputs.route.selection }
  }

  private activate(id: SessionId, stored: boolean): void {
    this.title = null
    this.navigation++
    this.stream.clear()
    this.secret.focus(null)
    this.history.reset()
    this.overlays.current = null
    this.noticesFrom = 0
    this.arm(null)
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
    recordActive(this.launch.activeSessionFile, id)
    this.render()
    trace('session-drawn')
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

  private async takeBackQueued(last: QueuedInput, current: SessionState): Promise<void> {
    await this.inputs.takeBack(last, () => current === this.session)
    // main Ink's `editing 1 · Ctrl+X delete · Esc cancel`: say what the keys do now (#38).
    if (current === this.session && !this.draft.empty) {
      this.editingQueued = true
      this.note('info', 'editing a queued message · enter queues it again · ctrl+x deletes it')
    }
    this.render()
  }

  /** The draft holds a queued message taken back with Up: Ctrl+X deletes it instead of opening the switcher. */
  private editingQueued = false

  /** The text of every message seen waiting in the queue, by request, until its turn finishes. */
  private readonly waited = new Map<string, string>()

  private onEvent(e: Event): void {
    if (e.kind === 'reset' && this.stream.subscribed && this.stored)
      void this.updateWork(this.session.work.reset(this.backend.client))
    if (e.kind === 'queue.changed') for (const q of e.queue) this.waited.set(q.request, q.text)
    const queued = e.kind === 'turn.finished' ? this.waited.get(e.request) : undefined
    if (e.kind === 'turn.finished') this.waited.delete(e.request)
    this.session.apply(e, Date.now() / 1000)
    // A queued message the server refused before it ran (a skill changed while it waited) comes back to an
    // empty composer, so it can be checked and sent again; a newer draft is never replaced.
    if (e.kind === 'turn.finished' && e.outcome === 'failed' && queued !== undefined && this.draft.empty)
      this.draft.set(queued)
    if (e.kind === 'session.updated') this.inputs.route.observe(e.session)
    if (e.kind === 'config.changed') void this.readProfile()
    this.secret.focus(this.session.prompts[0])
    if (e.kind === 'turn.started' && !this.stored) {
      this.stored = true
      recordActive(this.launch.activeSessionFile, this.session.id) // the launcher's resume epilogue names it
      // `/new TITLE`: the stored row takes the name a person gave it (the model's title never replaces it).
      const [session, title] = [this.session.id, this.title]
      if (title !== null)
        void this.updateWork(
          this.backend.client.call('sessions.update', { session, title }).then(() => undefined),
        )
    }
    const name = this.session.info?.title ?? 'Hermes'
    if (e.kind === 'turn.started') this.chrome.title(`⏳ ${name}`)
    if (e.kind === 'prompt.opened') {
      this.chrome.title(`⚠ ${name}`)
      this.chrome.notify('Hermes is waiting for your answer')
    }
    if (e.kind === 'turn.finished') {
      this.chrome.title(`✓ ${name}`)
      const words = byPerson(e.outcome, e.error)
        ? 'Hermes stopped'
        : e.error === null && e.outcome === 'answered'
          ? 'Hermes finished'
          : 'Hermes stopped with an error'
      this.chrome.notify(words)
    }
    this.render()
  }

  /** The next older page; a caller while one is on its way waits for that one. */
  private older(): Promise<void> {
    this.fetching ??= this.fetchOlder().finally(() => (this.fetching = null))
    return this.fetching
  }

  private async fetchOlder(): Promise<void> {
    const session = this.session
    const before = session.oldest()
    if (before === undefined || !session.store.more) return
    const page = await this.backend.client.call('sessions.messages', {
      session: session.id,
      before,
      limit: PAGE,
    })
    if (session !== this.session) return
    session.page(page.messages, page.more, true)
    this.render()
  }

  // ---- input ---------------------------------------------------------------------------------

  /** A wheel notch scrolls three rows (towards older for `up`). */
  wheel(direction: 'up' | 'down'): void {
    if (this.overlays.current !== null) return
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
    if (this.overlays.current?.kind === 'work' && this.overlays.current.panel.editor) {
      this.overlays.current.panel.editor.paste(text)
      return this.render()
    }
    if (this.overlays.current !== null) return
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
    if (this.overlays.current !== null) return this.overlays.key(k)
    if (this.voice.on && pressed(k, this.settings.recordKey)) return void this.talk()
    if (k.alt && k.name === 'g' && !k.ctrl) {
      void this.inputs.editDraft(this.chrome.edit).then(() => this.render()) // main's fallback where Ctrl+G is taken
      return
    }
    if (k.alt && k.name === 'k' && this.inputs.reminder) {
      if (this.stream.problem) return
      void this.inputs.send(this.create(), true).then(() => this.render())
      return
    }
    const prompt = this.session.prompts[0]
    if (prompt !== undefined && this.draft.empty && this.promptKey(prompt.id, k)) return
    const busy = this.session.turn.kind === 'running'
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
          return this.overlays.work()
        case 'x':
          if (this.editingQueued && !this.draft.empty) {
            this.editingQueued = false
            this.draft.clear()
            this.note('info', 'deleted the queued message')
            break
          }
          this.overlays.sessions()
          return
        case 'z':
          return this.chrome.suspend()
        case 'r':
          this.overlays.menu(Menu.history(this.history, this.draft.text(), text => this.draft.set(text)))
          return
        case 'o':
          return this.cycleDetails()
        case 'f':
          return this.overlays.find('')
        case 'g':
          void this.inputs.editDraft(this.chrome.edit).then(() => this.render())
          return
        case 'l':
          break
        default:
          if (!this.composer.key(k)) return
      }
      return this.render()
    }
    switch (k.name) {
      case 'return':
      case 'enter':
        if (k.shift || k.alt) this.draft.insert('\n')
        else {
          const picked = this.composer.picked()
          if (picked !== null) this.draft.set(picked)
          void this.submit()
        }
        break
      case 'escape':
        this.composer.escape(busy)
        break
      case 'pageup':
      case 'pagedown': {
        const { cols, rows } = this.size()
        const page = Math.max(4, rows - 8) * (k.name === 'pageup' ? 1 : -1)
        const opts = layoutOptions({ cols, look: this.look, expanded: this.expanded })
        this.viewport.scroll(page, rows, opts, optionsKey(this.look))
        break
      }
      default:
        if (this.composer.key(k)) break
        if (k.name === 'home') this.viewport.toTop()
        else if (k.name === 'end') this.viewport.toBottom()
    }
    this.render()
  }

  /** Tool results folded to three lines, shown whole, or not at all (Ctrl+O, `/details`). */
  private cycleDetails(to?: 'some' | 'all' | 'none'): void {
    const order = { some: 3, all: FULL_DETAILS, none: 0 } as const
    const now = this.look.toolLines === 3 ? 'some' : this.look.toolLines === 0 ? 'none' : 'all'
    const next = to ?? (now === 'some' ? 'all' : now === 'all' ? 'none' : 'some')
    this.look = { ...this.look, toolLines: order[next] }
    this.note(
      'info',
      `details: ${next === 'some' ? 'tool results folded to 3 lines' : next === 'all' ? 'tool results in full' : 'tool results hidden'}`,
    )
    this.render()
  }

  /** Up on an empty composer with messages queued: take the newest back into the draft to edit. */
  private promptKey(id: string, k: Key): boolean {
    const prompt = this.session.prompts.find(p => p.id === id)
    const answer = prompt === undefined ? null : this.asking.key(prompt, k)
    if (prompt === undefined || answer === null) return false
    if (answer === 'moved') this.render()
    else void this.respond(prompt.id, answer)
    return true
  }

  private async respond(prompt: string, answer: Answer): Promise<void> {
    const id = parseId('PromptId', prompt)
    if (id === null) return
    await this.backend.client
      .call('turn.respond', { session: this.session.id, prompt: id, answer })
      .catch(() => null)
  }

  /** The double-Esc hint for *ms*, or none. */
  private arm(text: string | null, ms = 0): void {
    clearTimeout(this.armed?.timer)
    const lapse = () => {
      this.armed = null
      this.render()
    }
    this.armed = text === null ? null : { text, timer: setTimeout(lapse, ms) }
  }

  private note(level: 'info' | 'warning' | 'error', text: string): void {
    this.session.notices = [...this.session.notices, { level, text }]
  }

  /** The last exchange as plain lines, for the normal screen after a quit. */
  epilogue(): string {
    return epilogue(this.session.store)
  }

  /**
   * Stop the turn on screen, by its id: a stop that reaches the server after that turn ended (Esc pressed as it
   * finished) is refused there, so it cannot stop the queued turn that started next (harness 24; main fences
   * its interrupt to the turn's generation, a218e81c0d). Nothing running, nothing to stop.
   */
  private async interrupt(): Promise<void> {
    const turn = this.session.turn
    if (turn.kind !== 'running') return
    await this.backend.client
      .call('turn.interrupt', { session: this.session.id, turn: turn.id })
      .catch(() => null)
  }

  private async submit(): Promise<void> {
    this.editingQueued = false
    const text = this.draft.text()
    const shell = text.startsWith('!') ? text.slice(1).trim() : ''
    const here = text.startsWith('/') || shell !== '' // answered without the conversation's stream
    if (text.trim() === '' || (this.stream.problem && !here)) return
    const pending = this.stream.pending
    if (pending && !here) {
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
    if (shell !== '') {
      this.draft.clear()
      return this.shell(shell)
    }
    const clarify = this.session.prompts.find(p => p.kind === 'clarify')
    const typed = clarify === undefined ? null : this.asking.typed(clarify, text)
    if (clarify !== undefined && typed !== null) {
      this.draft.clear()
      if (typed === 'moved') return this.render()
      return this.respond(clarify.id, typed)
    }
    let prepared: string | undefined
    if (hasInterpolation(text)) {
      const session = this.session
      try {
        prepared = await interpolate(text, async command =>
          spliced(await this.backend.client.call('shell.exec', { command, cwd: this.launch.cwd })),
        )
      } catch (error) {
        this.note('error', this.strings.t('session.common.interpolationFailed', errorMessage(error)))
        return this.render()
      }
      if (session !== this.session || this.stopped || this.draft.text() !== text) return
    }
    await this.inputs.send(this.create(), false, undefined, prepared)
    this.render()
  }

  /** `!command`: run in a shell here (`shell.exec`); it and what it printed stay on this screen only. */
  private async shell(command: string): Promise<void> {
    const session = this.session
    session.addLocal('user', `!${command}`, Date.now() / 1000)
    this.render()
    const result = await this.backend.client
      .call('shell.exec', { command, cwd: this.launch.cwd })
      .catch((error: unknown) => (error instanceof Error ? error : new Error(String(error))))
    if (session !== this.session || this.stopped) return
    session.addLocal('system', shellText(result), Date.now() / 1000)
    this.render()
  }

  /** The record key in voice mode: a take starts (or the running one ends); what was heard is sent. */
  private async talk(): Promise<void> {
    const session = this.session
    const pending = this.voice.press(this.backend.client)
    this.render()
    const outcome = await pending.catch(
      (error: unknown) => ({ kind: 'failed', reason: errorMessage(error) }) as const,
    )
    if (outcome === null || session !== this.session || this.stopped) return this.render()
    const said = heard(outcome, this.strings)
    if (said.kind === 'send') await this.inputs.send(this.create(), false, said.text)
    else if (said.kind === 'note') this.note(said.level, said.text)
    this.render()
  }

  private async command(line: string): Promise<void> {
    // Shared metrics count each command a person types once, locally handled ones too; the backend keeps
    // only its registry name (`main`'s reportSlashCommand). Fire and forget.
    this.backend.client.call('shared_metrics.slash_command', { command: line }).catch(() => null)
    const local = clientCommand(this.host, line)
    if (local !== null) {
      await local()
      return this.render()
    }
    await this.serverCommand(line)
  }

  /** A slash line the registry answers (`commands.run`): `./server-command`. */
  private readonly forwarded: ServerCommandHost = {
    run: line =>
      this.backend.client
        // A conversation not stored yet is unknown to the server: without a session the server starts one for a
        // command that sends a turn (a skill) and names it in `session`, which is then opened. It starts it
        // bare, so a draft carrying launch options (an endpoint, a key, a picked model) keeps its own id: those
        // are never dropped (`commands.run` has no `create` yet: plans/slash.md).
        .call('commands.run', {
          request: newRequestId(),
          line,
          session: this.stored || !this.bareDraft() ? this.session.id : null,
        })
        .catch((error: unknown) => ({ output: errorMessage(error), session: null, effect: null })),
    navigation: () => this.navigation,
    stopped: () => this.stopped,
    sessionId: () => this.session.id,
    print: text => this.session.addLocal('system', text, Date.now() / 1000),
    notice: text => this.note('info', text),
    draft: text => this.draft.set(text),
    reread: () => void this.readProfile(),
    quit: () => this.quit(0),
    checkDisk: () => this.checkDisk(),
    open: id => this.open(id),
    adopt: id => this.adopt(id),
  }

  private async serverCommand(line: string): Promise<void> {
    await serverCommand(this.forwarded, line)
    this.render()
  }

  /**
   * The conversation a command started from a draft (a skill sent as its first turn), when its row cannot be
   * read yet: it is followed as a new one, like a first send, and is stored at its `turn.started`.
   */
  private async adopt(id: SessionId): Promise<void> {
    const kept = this.session.notices
    this.activate(id, false)
    this.session.notices = kept
    await this.stream.select(this.backend.client, id, e => this.onEvent(e))
  }

  // ---- overlays ------------------------------------------------------------------------------

  /** The transcript opened at *message*, older pages loaded until it is there. */
  private async jump(session: SessionState, message: MessageId): Promise<void> {
    if (session !== this.session) return
    if (session.store.stub(message) === undefined) {
      const before = session.oldest()
      if (session.store.more) await this.older()
      if (session.oldest() === before) return this.note('warning', 'that message is no longer in this chat')
      return this.jump(session, message)
    }
    this.viewport.anchor = { kind: 'at', id: message, row: 0 }
    this.render()
  }
  // ---- drawing -------------------------------------------------------------------------------

  render(): void {
    if (this.stopped) return
    const { cols, rows } = this.size()
    const o = this.secret.active ? null : this.overlays.current
    const picker = o?.kind === 'menu' ? o.menu : null
    const work = o?.kind === 'work' ? o.panel.view(this.session.activity) : null
    const sessions = o?.kind === 'sessions' ? o.switcher.view() : null
    const panel = work !== null || sessions !== null ? () => [] : undefined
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
            : this.composer.matches().map(c => ({ name: `/${c.name}`, description: c.description })),
      completion: this.composer.completion,
      picker,
      ...(o === null && draft.text() === '?'
        ? { help: (w: number, h: number) => helpRows(this.look.theme, this.strings, w, h) }
        : {}),
      ...(panel === undefined ? {} : { panel }),
      connection: this.connection.s,
      model: this.session.info?.model || this.inputs.route.active?.model || '…',
      window: this.windowOf(),
      cwd: this.launch.cwd.replace(this.launch.userHome, '~'),
      // One quiet hint on an empty conversation (designer #17; main Ink's `Try "explain this codebase"`).
      placeholder:
        this.connection.s !== 'ready'
          ? 'starting Hermes…'
          : this.session.store.count === 0 && this.session.turn.kind === 'idle'
            ? 'Ask anything · / for commands · ? for keys'
            : '',
      notices: notices({
        recent: this.session.notices.slice(this.noticesFrom),
        armed: this.armed?.text ?? null,
        problem: this.stream.problem,
        error,
        reminder,
        hint: this.reminder.hint,
        recording: this.voice.recording
          ? this.strings.t('own.recording', this.settings.recordKey.label)
          : null,
      }),
      attachments: this.inputs.attachmentLabels,
      busyMode: this.settings.busyMode,
    })
    this.draw(
      s,
      over(s, {
        cols,
        rows,
        now: Date.now() / 1000,
        theme: this.look.theme,
        session: this.session,
        work,
        sessions,
        asked: prompt => this.asking.state(prompt),
      }),
    )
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
