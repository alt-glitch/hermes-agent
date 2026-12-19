/**
 * The terminal UI's loop: the only module with I/O. Keys and wire events come in; the session state,
 * the draft and the overlay change; the screen is drawn from them by `views/screen.ts` on OpenTUI's
 * buffer. Pages of history are fetched when the reader nears the oldest loaded message.
 */

import { PruneReminder } from '@hermes/terminal-model/prune-reminder'
import { join } from 'node:path'
import {
  parseId,
  type Answer,
  type Event,
  type NewSession,
  type QueuedInput,
  type SessionId,
} from '@hermes/wire'
import { ChatInputs } from './inputs'
import { Journal } from './journal'
import { resolveResume, type SessionStream } from '../wire/session-stream'
import { SecretEntry } from '../model/secret'
import { History } from '@hermes/terminal-model/history'
import type { SessionState } from '../state/session'
import type { Launch } from '../launch'
import type { Viewport } from '../transcript/viewport'
import type { Backend, Connection } from '../wire/backend'
import { layoutOptions, optionsKey, screen, type Look, type Screen } from '../views/screen'
import { nextDetails, type LayoutOptions } from '../transcript/layout'
import type { Key } from './key'
import type { Over } from '../ui/root'
import { Asking, type Told } from './asking'
import { BatteryWatch } from './battery'
import { ProfileFiles } from './profile-files'
import { epilogue, imagePath, newLocalSessionId, nthReply } from './answers'
import { Menu } from './menu'
import { clientCommand, Palette, startHints, type ClientHost } from './commands'
import { Overlays } from './overlays'
import { ComposerKeys } from './composer'
import { prepare, runShell } from './shell'
import { faces, Strings } from '../strings'
import { Confirm } from './confirm'
import { pressed, SPOKEN_GUIDANCE, Voice } from './voice'
import { Wake } from './wake'
import { DEFAULT_SETTINGS, indicatorFrames, readProfile, type Settings } from './settings'
import { ConfigIO } from './config-io'
import { asError } from '../errors'
import { LaunchLatency, trace } from './trace'
import { connectionNotes, notices, over } from './frame'
import { MouseSelection } from './select'
import { runCommand, serverCommand, type ServerCommandHost } from './server-command'
import { Conversation } from './conversation'
import { signalOf } from '../views/turn'
import { Reports, sessionReport } from './reports'
import { NO_CHROME, type Chrome } from './chrome'
import { InlineScrollback } from './inline'
import { ServerStream } from './server-stream'

export class TerminalApp {
  private readonly reminder = new PruneReminder()
  private checkDisk = () =>
    void this.reminder.refresh(this.backend.client, detail => {
      if (!this.stopped && detail) this.note('warning', detail)
      if (!this.stopped) this.render()
    })

  /** The conversation on screen (`./conversation`). */
  private readonly chat: Conversation = new Conversation({
    client: () => this.backend.client,
    inputs: () => this.inputs,
    activeSessionFile: () => this.launch.activeSessionFile,
    left: () => {
      this.secret.focus(null)
      this.history.reset()
      this.overlays.current = null
      this.noticesFrom = 0
      this.composer.disarm()
      this.inputs.route.active = this.launch.creation.model ?? null
    },
    event: e => this.onEvent(e),
    source: () => this.create().source ?? 'cli',
    work: action => this.updateWork(action),
    note: (level, text) => this.note(level, text),
    render: () => this.render(),
    stopped: () => this.stopped,
  })
  private get session(): SessionState {
    return this.chat.session
  }
  private get viewport(): Viewport {
    return this.chat.viewport
  }
  private get stored(): boolean {
    return this.chat.stored
  }
  private get stream(): SessionStream {
    return this.chat.stream
  }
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
  private readonly voice: Voice = new Voice({
    client: () => this.backend.client,
    settings: () => this.settings.voice,
    strings: () => this.strings,
    send: text => this.inputs.send(this.create(), false, text, undefined, SPOKEN_GUIDANCE),
    draft: text => this.draft.set(this.draft.empty ? text : `${this.draft.text()} ${text}`),
    note: (level, text) => this.note(level, text),
    ready: () => this.session.turn.kind === 'idle' && this.session.prompts.length === 0 && !this.stopped,
    taking: () => this.wake.release(),
    interrupt: () => void this.interrupt(false),
    render: () => this.render(),
  })
  private readonly wake: Wake = new Wake({
    client: () => this.backend.client,
    strings: () => this.strings,
    profile: () => this.backend.client.hello?.profile ?? '',
    note: (level, text) => this.note(level, text),
    heard: fresh => void (fresh ? this.host.fresh('') : Promise.resolve()).then(() => this.voice.woken()),
    idle: () => !this.voice.engaged && this.session.turn.kind === 'idle' && !this.stopped,
  })
  private settings: Settings = DEFAULT_SETTINGS
  private readonly files = new ProfileFiles(
    () => this.launch.home,
    () => this.readProfile(),
  )
  private readonly battery = new BatteryWatch(
    () => this.backend.client,
    () => this.render(),
  )
  private readonly config = new ConfigIO(
    () => this.backend.client,
    why => this.note('error', why),
    () => this.readProfile(),
  )
  private drawn: Screen | null = null
  private readonly selecting = new MouseSelection({
    screen: () => this.drawn,
    hold: height => this.viewport.hold(height, this.layout(), optionsKey(this.look)),
    follow: () => this.viewport.toBottom(),
    copy: text => this.chrome.copy(text),
    render: () => this.render(),
    theme: () => this.look.theme,
  })

  private profileRead = false
  private profileReads = 0
  private readonly history: History
  private readonly overlays = new Overlays({
    session: () => this.session,
    client: () => this.backend.client,
    inputs: () => this.inputs,
    stored: () => this.stored,
    stopped: () => this.stopped,
    cols: () => this.size().cols,
    theme: () => this.look.theme,
    open: id => this.chat.open(id),
    work: action => this.updateWork(action),
    jump: (session, message) => this.chat.jump(session, message),
    note: (level, text) => this.note(level, text),
    render: () => this.render(),
  })
  private readonly palette = new Palette(() => ({ session: this.session.id, cwd: this.launch.cwd }))
  private connection: Connection = { s: 'starting' }
  /** Notices before this index were seen before the last send and are no longer shown. */
  private noticesFrom = 0
  private readonly expanded = new Set<string>()
  private timer: ReturnType<typeof setInterval> | null = null
  private lastTick = 0
  private everReady = false
  private readonly launched = new LaunchLatency()
  /** The title, program status, resume record and bells (`./reports`). */
  readonly reports: Reports
  private readonly inlined: InlineScrollback | null
  private readonly server = new ServerStream((level, text) => (this.note(level, text), this.render()))
  /** Set by `stop`: nothing is drawn after it (the renderer is being torn down). */
  private stopped = false
  constructor(
    private readonly launch: Launch,
    private readonly backend: Backend,
    private look: Look,
    private readonly size: () => { readonly cols: number; readonly rows: number },
    private readonly draw: (s: Screen, over: Over) => void,
    private readonly quit: (code: number) => void,
    private readonly chrome: Chrome = NO_CHROME,
  ) {
    this.reports = new Reports(launch, chrome)
    this.inlined = launch.inline ? new InlineScrollback(rows => chrome.scrollback?.(rows)) : null
    this.journal = new Journal(launch.home, Date.now, () => backend.client.hello?.profile)
    this.history = new History(join(launch.home, '.hermes_history'))
  }

  private readonly composer = new ComposerKeys({
    inputs: () => this.inputs,
    history: () => this.history,
    commands: () => this.palette.commands,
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
  })

  /** What the terminal's own commands (`./commands`) may do. */
  private readonly host: ClientHost = {
    quit: code => this.quit(code),
    openWork: tab => this.overlays.work(tab),
    openSessions: () => this.overlays.sessions(),
    resume: target => this.updateWork(this.chat.open(resolveResume(this.backend.client, target))),
    openModels: args => this.updateWork(this.overlays.models(args)),
    fresh: async title => {
      this.chat.activate(newLocalSessionId(), false, 'new')
      this.chat.title = title || null
      await this.chat.follow(this.session.id)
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
    confirm: ask => this.overlays.menu(new Confirm(ask, () => void this.updateWork(ask.onYes()))),
    strings: () => this.strings,
    setting: key => this.config.read(key),
    save: (key, value) => this.config.save(key, value),
    battery: () => ({ watch: this.battery, on: this.settings.battery }),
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
    voice: () => ({
      state: this.voice,
      key: this.settings.recordKey.label,
      stopHint: this.settings.voice.stopPhrases[0] ?? '',
      wake: this.wake,
    }),
  }

  start(): void {
    this.timer = setInterval(() => {
      if (this.voice.watching) void this.voice.peek().then(() => this.render())
      if (this.connection.s === 'ready')
        void Promise.all([this.wake.tick(), this.battery.tick(), this.files.tick(), this.overlays.tick()])
      if (this.session.turn.kind === 'running' || this.overlays.current?.kind === 'work') return this.render()
      // Background work alone moves at 1 Hz, not the spinner's pace: no redraw 4x a second while you read (SPEC §0.4).
      const second = Math.floor(Date.now() / 1000)
      const live = this.session.live() // its clock and spinner keep moving while you read
      if (second !== this.lastTick && (live.agents || live.processes)) {
        this.lastTick = second
        this.render()
      }
    }, 250)
    this.render()
    trace('first-frame')
  }

  /** Stop drawing and leave the conversation for good (main's exit stamp); settles once the server has the leave. */
  stop(): Promise<void> {
    this.stopped = true
    this.composer.disarm()
    if (this.timer !== null) clearInterval(this.timer)
    this.stream.clear(this.chat.endReason('exit'))
    return this.backend.client.unfollowed()
  }

  connectionChanged(c: Connection): void {
    this.secret.clear()
    this.connection = c
    const lost = () => this.session.lost(Date.now() / 1000)
    for (const [level, text] of connectionNotes(c, this.everReady, lost)) this.note(level, text)
    if (c.s === 'ready') {
      void this.updateWork(this.boot(!this.everReady))
      this.everReady = true
    }
    this.render()
  }

  private async boot(first: boolean): Promise<void> {
    const client = this.backend.client
    this.server.follow(client)
    if (first && this.launch.resume !== null)
      await this.updateWork(this.chat.open(resolveResume(client, this.launch.resume)))
    else if (this.stored && this.inputs.needsHistory) await this.chat.open(this.session.id)
    const session = this.session
    if (this.stopped || !(await this.chat.follow(session.id))) return
    this.inputs.reload(this.session)
    const [, info] = await Promise.all([
      this.palette.list(client),
      client.call('session.info', { session: this.session.id, create: this.create() }).catch(() => null),
      this.readProfile(), // the words, settings and skin are the profile's from the first ready frame
    ])
    if (session !== this.session || this.stopped) return
    if (info && !this.inputs.route.selection.model) this.inputs.route.observe(info)
    this.render()
    trace('ready')
    this.launched.ready(this.backend.client)
    this.checkDisk()
    if (first) void startHints(this.host).then(() => this.render())
    if (!first || this.launch.seed === null) return
    await this.inputs.sendSeed(this.create(), this.launch.seed)
    this.render()
  }

  /** The profile's language (`main`'s TUI pack; English carries none), display settings and skin, read at start
   * and again when the config changes. */
  private async readProfile(): Promise<void> {
    // Only the newest read applies, and none begun before a save (which reads again once it lands): no undoing it.
    const [read, mark] = [++this.profileReads, this.config.mark()]
    const profile = await readProfile(this.backend.client, this.launch.theme, this.look.theme)
    if (!profile || this.stopped || read !== this.profileReads || !this.config.still(mark)) return
    if (profile.strings !== null) this.strings = profile.strings
    this.settings = profile.settings
    void this.battery.enable(profile.settings.battery)
    this.reports.config = profile.settings.reports
    const indicator = indicatorFrames(profile.settings.indicator, faces(this.strings))
    // The launch's profile turns mouse tracking off, never on; later reads leave it to `/mouse` (a race with its save).
    if (!this.profileRead && !profile.settings.mouse) this.chrome.mouse?.(false)
    if (!this.profileRead && profile.settings.wake) this.wake.want() // main's wake.start at start-up
    this.profileRead = true
    const { reasoning, reasoningFull, compact, focus } = profile.settings
    const density = compact ? 'compact' : 'comfortable'
    this.look = { ...this.look, theme: profile.theme, indicator, reasoning, reasoningFull, density, focus }
    this.render()
  }

  /** Where a slash command runs: a conversation not stored yet is unknown to the server, which starts one (bare) for
   * a command that sends a turn (a skill), named in its answer and opened; a draft created with more than this
   * terminal's source and folder (an endpoint, a key, a picked model) keeps its own id, so none of that is lost. */
  private commandSession(): SessionId | null {
    const bare =
      Object.keys(this.launch.creation).length + Object.keys(this.inputs.route.selection).length === 0
    return this.stored || !bare ? this.session.id : null
  }

  private create(): NewSession {
    return { source: 'cli', cwd: this.launch.cwd, ...this.launch.creation, ...this.inputs.route.selection }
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

  /** A stream event once the conversation applied it: the profile, a secret's focus, the title, a notification. */
  private onEvent(e: Event): void {
    if (e.kind === 'config.changed') void this.readProfile()
    this.secret.focus(this.session.prompts[0])
    const notify = signalOf(e)
    if (notify !== null) this.chrome.notify(notify)
    if (e.kind === 'turn.finished') {
      this.reports.turnEnded(e.outcome !== 'interrupted' && e.outcome !== 'failed')
      void this.voice.answered(nthReply(this.session.store, 1), e.outcome === 'answered')
    }
    this.render()
  }

  // ---- input ---------------------------------------------------------------------------------

  /** The layout the transcript is drawn with now. */
  private layout(): LayoutOptions {
    return layoutOptions({ cols: this.size().cols, look: this.look, expanded: this.expanded })
  }

  /** A mouse press, drag or release over the screen (transcript selection, `run/select.ts`). */
  pointer(kind: 'down' | 'drag' | 'up', x: number, y: number, button = 0): void {
    if (this.overlays.current === null) this.selecting.on(kind, x, y, button)
  }

  /** A wheel notch scrolls three rows (towards older for `up`). */
  wheel(direction: 'up' | 'down'): void {
    this.selecting.scrolled()
    if (this.overlays.current !== null) return
    this.viewport.scroll(direction === 'up' ? 3 : -3, this.size().rows, this.layout(), optionsKey(this.look))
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
    if ((k.ctrl || k.super) && k.name === 'c' && this.selecting.copy()) return // Ctrl+C or Cmd+C copies a selection
    this.selecting.clear()
    if (this.voice.on && pressed(k, this.settings.recordKey)) {
      this.voice.press()
      return this.render()
    }
    if (k.super) return this.composer.chord(k) ? this.render() : undefined
    // A take that records or a reply read aloud stops first (the classic prompt's Ctrl+C), nothing else.
    if (((k.ctrl && k.name === 'c') || k.name === 'escape') && this.voice.interrupt()) return this.render()
    if (k.alt && k.name === 'g' && !k.ctrl) {
      return void this.editor() // main's fallback where Ctrl+G is taken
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
          return void this.editor()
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
        const { rows } = this.size()
        const page = Math.max(4, rows - 8) * (k.name === 'pageup' ? 1 : -1)
        this.viewport.scroll(page, rows, this.layout(), optionsKey(this.look))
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
    const next = nextDetails(this.look.toolLines, to)
    this.look = { ...this.look, toolLines: next.toolLines }
    this.note('info', next.said)
    this.render()
  }

  /** A key for the open prompt (the composer is empty): whether the prompt took it. */
  private promptKey(id: string, k: Key): boolean {
    const prompt = this.session.prompts.find(p => p.id === id)
    const answer = prompt === undefined ? null : this.asking.key(prompt, k)
    if (prompt === undefined || answer === null) return false
    if (answer === 'moved') this.render()
    else void this.respond(prompt.id, answer)
    return true
  }

  /** Answer a prompt. "No, and tell Hermes…" steers the running turn with what was typed, then denies (main Ink). */
  private async respond(prompt: string, answer: Answer | Told): Promise<void> {
    const id = parseId('PromptId', prompt)
    if (id === null) return
    if (answer.kind === 'tell')
      await this.inputs.send(this.create(), false, answer.text, undefined, undefined, 'steer')
    const sent: Answer = answer.kind === 'tell' ? { kind: 'approval', decision: 'deny' } : answer
    await this.backend.client
      .call('turn.respond', { session: this.session.id, prompt: id, answer: sent })
      .catch(() => null)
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
  private async interrupt(hold = true): Promise<void> {
    const turn = this.session.turn
    if (turn.kind !== 'running') return
    // A person's stop holds what they queued (harness 33); talking over the answer does not: it is the next message.
    await this.backend.client
      .call('turn.interrupt', { session: this.session.id, turn: turn.id, hold })
      .catch(() => null)
  }

  /** Whether `chat` is still the conversation on screen; if so it is drawn again. */
  private readonly shown = (chat: SessionState): boolean => {
    if (chat !== this.session || this.stopped) return false
    this.render()
    return true
  }

  /** Ctrl+G: the draft in `$EDITOR`; what it saves is sent, as main's openEditor submits it. Saved for a chat no
   * longer on screen, it stays that chat's draft. */
  private async editor(): Promise<void> {
    const inputs = this.inputs
    if ((await inputs.editDraft(this.chrome.edit)) && inputs === this.inputs) await this.submit()
    this.render()
  }

  private async submit(): Promise<void> {
    this.editingQueued = false
    const text = this.draft.text()
    const shell = text.startsWith('!') ? text.slice(1).trim() : ''
    const here = text.startsWith('/') || shell !== '' // answered without the conversation's stream
    // Enter on an empty line runs the queue a stop held, oldest first (`turn.resume`).
    if (text.trim() === '' && this.session.held && this.session.turn.kind === 'idle') {
      await this.backend.client.call('turn.resume', { session: this.session.id }).catch(() => null)
      return
    }
    if (text.trim() === '' || (this.stream.problem && !here)) return
    if (this.voice.typed(text)) return this.draft.clear() // a typed stop phrase is not sent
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
      return runShell(this.session, this.backend.client, this.launch.cwd, shell, this.shown)
    }
    const open = this.session.prompts[0]
    const typed = open === undefined ? null : this.asking.typed(open, text)
    if (open !== undefined && typed !== null) {
      this.draft.clear()
      if (typed === 'moved') return this.render()
      return this.respond(open.id, typed)
    }
    const [session, running] = [this.session, prepare(text, this.backend.client, this.launch.cwd)]
    const prepared = running === undefined ? undefined : await running.catch(asError)
    if (prepared instanceof Error) {
      this.note('error', this.strings.t('session.common.interpolationFailed', prepared.message))
      return this.render()
    }
    if (running && (session !== this.session || this.stopped || this.draft.text() !== text)) return
    await this.inputs.send(this.create(), false, undefined, prepared)
    this.render()
  }

  private async command(line: string): Promise<void> {
    // Shared metrics count each typed command once, local ones too; the backend keeps its registry name only.
    this.backend.client.call('shared_metrics.slash_command', { command: line }).catch(() => null)
    const local = clientCommand(this.host, line, this.palette.commands)
    if (local !== null) {
      await local()
      return this.render()
    }
    await this.serverCommand(line)
  }

  /** A slash line the registry answers (`commands.run`): `./server-command`. */
  private readonly forwarded: ServerCommandHost = {
    run: line => runCommand(this.backend.client, line, this.commandSession()),
    navigation: () => this.chat.navigation,
    stopped: () => this.stopped,
    sessionId: () => this.session.id,
    print: text => this.session.addLocal('system', text, Date.now() / 1000),
    notice: text => this.note('info', text),
    draft: text => this.draft.set(text),
    reread: () => void this.readProfile(),
    relist: () => void this.palette.list(this.backend.client).then(() => this.render()),
    quit: () => this.quit(0),
    strings: () => this.strings,
    checkDisk: () => this.checkDisk(),
    open: id => this.chat.open(id),
    adopt: id => this.chat.adopt(id),
  }

  private async serverCommand(line: string): Promise<void> {
    await serverCommand(this.forwarded, line)
    this.render()
  }

  render(): void {
    if (this.stopped) return
    const { cols, rows } = this.size()
    this.inlined?.settle(this.session, this.viewport, this.layout(), optionsKey(this.look))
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
      asked: p => this.asking.state(p),
      viewport: this.viewport,
      expanded: this.expanded,
      draft: this.secret.active
        ? { units: Array.from(this.secret.mask), cursor: 0 }
        : { units: draft.view(), cursor: draft.cursor },
      editingPanel: !!editor,
      completions: editor || this.secret.active ? [] : this.composer.choices(this.inputs.fileChoices()),
      completion: this.composer.completion,
      picker,
      ...(panel === undefined ? {} : { panel }),
      connection: this.connection.s,
      model: this.session.info?.model || this.inputs.route.active?.model || '…',
      window: this.connection.s === 'ready' ? this.chat.window() : null,
      cwd: this.launch.cwd.replace(this.launch.userHome, '~'),
      // A take's words so far (main's voice partial), or one quiet hint on an empty conversation (designer #17).
      placeholder:
        this.voice.partial !== ''
          ? this.voice.partial
          : this.connection.s !== 'ready'
            ? 'starting Hermes…'
            : this.session.store.count === 0 && this.session.turn.kind === 'idle'
              ? 'Ask anything · / for commands · ? for keys'
              : '',
      notices: notices({
        recent: this.session.notices.slice(this.noticesFrom),
        armed: this.composer.armed,
        problem: this.stream.problem,
        error,
        reminder,
        hint: this.reminder.hint,
        recording:
          this.voice.phase === 'recording'
            ? this.strings.t('own.recording', this.settings.recordKey.label)
            : null,
      }),
      attachments: this.inputs.attachmentLabels,
      busyMode: this.settings.busyMode,
      inline: this.launch.inline,
      statusFields: this.settings.statusFields,
      battery: this.battery.shown(),
      voice: this.voice.label(),
    })
    this.drawn = s
    this.draw(
      { ...s, rows: this.selecting.paint(s.rows) },
      over(s, {
        cols,
        rows,
        now: Date.now() / 1000,
        theme: this.look.theme,
        session: this.session,
        work,
        sessions,
        asked: prompt => this.asking.state(prompt),
        help: o === null && draft.text() === '?' ? this.strings : null,
      }),
    )
    const [cwd, model, stored] = [this.launch.cwd, this.inputs.route.active?.model ?? null, this.stored]
    this.reports.update(sessionReport(this.session, { cwd, model, stored, asked: p => this.asking.state(p) }))
    if (this.viewport.anchor.kind === 'at' && this.session.store.more) {
      const win = this.viewport.window(rows, this.layout(), optionsKey(this.look))
      if (win.wantsOlder) void this.chat.older()
    }
  }
}
