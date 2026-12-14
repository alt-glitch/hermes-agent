/**
 * The running UI: owns the state of each feature, turns input and wire events into state changes,
 * and asks for a frame when something visible changed. Drawing is `layout.ts`; what keys do is
 * `keys.ts` (their table `bindings.ts`), the mouse `pointer.ts`, answering a prompt card
 * `prompt-card.ts`; slash commands are `commands.ts`; what was sent and waits is `queue.ts`.
 */

import { PruneReminder } from '@hermes/terminal-model/prune-reminder'
import { createHash, randomUUID } from 'node:crypto'
import { writeFileSync } from 'node:fs'
import { join } from 'node:path'
import {
  newSessionId,
  type Command,
  type Event,
  type NewSession,
  type Prompt,
  type RequestId,
  type SessionId,
  type Skill,
  type Usage,
} from '@hermes/wire'
import type { Launch } from '../launch'
import { ModelRoute, type ModelOwner } from '../model/route'
import { Draft } from '../model/composer'
import { readSession, resolveResume, SessionStream } from '../wire/session-stream'
import { SecretEntry } from '../model/secret'
import { History } from '@hermes/terminal-model/history'
import { Prompts } from '../model/prompts'
import type { Selection } from '../model/selection'
import { Speed } from '../model/speed'
import { Transcript } from '@hermes/terminal-model/transcript'
import { busy, step, type Turn, type TurnMove } from '../model/turn'
import type { InputEvent } from '../term/input'
import { InlineWriter } from '../term/inline'
import { Frame, paint } from '../term/screen'
import type { Terminal } from '../term/terminal'
import { errorMessage } from '../errors'
import type { Backend, Connection } from '../wire/backend'
import type { Line } from '../text/styled'
import type { Toolset } from '../view/intro'
import type { ConfirmState, SwitcherRow } from '../view/overlays'
import { skinned } from '../view/skin'
import { DARK, LIGHT, type Theme } from '../view/theme'
import type { Context } from './bindings'
import { editInEditor } from './editor'
import { draw, drawInline } from './layout'
import { offered, paletteItems, type Item, type PaletteRow } from '@hermes/terminal-model/palette'
import { Inputs } from './queue'
import { Keys } from './keys'
import { Pointer } from './pointer'
import { PromptCard } from './prompt-card'
import { Reports, type Outcome, type ReportState } from '../run/reports'
import { statusSequence } from './status'
import { PLACEHOLDERS } from '../view/chrome'

export interface Facts {
  version: string | null
  model: string | null
  contextMax: number
  toolsets: Toolset[] | null
  skills: Toolset[] | null
  showReasoning: boolean
  title: string | null
  usage: Usage | null
  systemPromptChars: number
}

export interface PromptUi {
  id: string
  selected: number
  question: number
  answers: Map<string, string>
  typing: string | null
}

export interface Picker {
  readonly kind: 'model' | 'sessions' | 'skills' | 'skill-list'
  readonly title: string
  readonly subtitle: readonly string[]
  readonly rows: readonly string[]
  readonly hint: string
  readonly values: readonly string[]
  selected: number
  /** What Enter does on each row, instead of running the row's `values` line. */
  readonly actions?: readonly (() => void | Promise<void>)[]
  /** What Esc does instead of closing: a step back. */
  readonly back?: () => void | Promise<void>
  /** main's fixed-height list (the model picker's steps). */
  readonly slots?: boolean
  /** The model picker's save scope (^g toggles it). */
  scope?: 'session' | 'global'
  /** The session switcher's rows, drawn in its own columns; `armed`: the stored row a `d` armed. */
  readonly switcher?: {
    readonly counts: string
    readonly rows: readonly SwitcherRow[]
    armed: SessionId | null
  }
}

/** main's danger confirmation in the prompt zone (`/new`, `/clear`): Enter, y or n answers. */
export interface Confirm extends ConfirmState {
  selected: 0 | 1
  readonly run: () => void
}

const DEFAULT_CONTEXT = 256_000

export class App {
  private readonly reminder = new PruneReminder()
  checkDisk(): void {
    void this.reminder.refresh(this.backend.client, detail => {
      if (this.exiting) return
      if (detail) this.transcript.note('warn', detail)
      this.render()
    })
  }

  readonly transcript = new Transcript()
  readonly prompts = new Prompts()
  readonly secret = new SecretEntry()
  readonly draft = new Draft()
  /** The model's recent latency and tokens per second (main's agent keeps it per session). */
  readonly speed = new Speed()
  readonly history: History
  /** What was sent and waits: the journal, the queued strip, busy modes, `!cmd`. */
  readonly inputs: Inputs
  readonly keys = new Keys(this)
  readonly pointer = new Pointer(this)
  readonly card = new PromptCard(this)
  readonly startedAt = Date.now()
  readonly facts: Facts = {
    version: null,
    model: null,
    contextMax: DEFAULT_CONTEXT,
    toolsets: null,
    skills: null,
    showReasoning: false,
    title: null,
    usage: null,
    systemPromptChars: 0,
  }
  theme: Theme
  turn: Turn = { p: 'idle' }
  session: SessionId | null = null
  sessionLabel: string | null = null
  status = 'summoning hermes…'
  commands: readonly Command[] = []
  /** The skills the backend lists (the palette offers the ones not bundled when browsing). */
  skillList: readonly Skill[] = []
  private paletteItems: Item[] | null = null
  promptUi: PromptUi | null = null
  picker: Picker | null = null
  confirm: Confirm | null = null
  /** `approvals.destructive_slash_confirm` (and not `HERMES_TUI_NO_CONFIRM`): `/new` asks first. */
  private confirmDestructive = true
  paletteSelected = 0
  scroll = 0
  lastTurnEnded: number | null = null
  /** Main shows `1 session` until this process's first answered turn (its gateway's spare session). */
  liveSessions = 1
  /** What the status rule shows until the backend names the session: the prompt being answered. */
  provisionalTitle: string | null = null
  readonly placeholder = PLACEHOLDERS[Math.floor(Math.random() * PLACEHOLDERS.length)] ?? ''
  busyTick = Math.floor(Math.random() * 15)
  /** Title, program status and resume records, bells. */
  readonly reports: Reports
  /** How the last turn ended (program status), until the next one starts. */
  private outcome: Outcome = null
  /** Sessions the backend has stored (a resume record names only those). */
  private readonly stored = new Set<string>()
  route = new ModelRoute()
  /** An Esc on an idle, empty composer primes the next one (main's backtrack prime). */
  escPrimed = false
  previous: Frame | null = null
  /** Mouse coordinates start at the transcript. The intro above it has negative line numbers. */
  view: { start: number; rows: number; lineAt(line: number): Line; cols: number } | null = null
  /** The transcript text the mouse selected, if any. */
  selection: Selection | null = null
  /** Inline mode's writer (the normal screen and its scrollback), or null for the full screen. */
  private readonly inline: InlineWriter | null
  private scheduled = false
  private ticker: ReturnType<typeof setInterval> | null = null
  readonly stream = new SessionStream(message => {
    this.status = 'error…'
    this.transcript.note('error', message)
    this.render()
  })
  private exiting = false
  // Shared metrics' launch-to-ready time is reported once per TUI process; the backend latches on the
  // launch id too, so a reconnect to the same backend never counts twice (`main`'s startupLatency.ts).
  private readonly launchId = randomUUID()
  private readyReported = false
  private navigation = 0

  /** A new request supersedes outstanding reads, even for the same stored ID. */
  owner(): () => boolean {
    const navigation = this.navigation
    return () => this.navigation === navigation && !this.exiting
  }

  constructor(
    readonly launch: Launch,
    readonly term: Terminal,
    readonly backend: Backend,
    private readonly exit: (code: number) => void,
  ) {
    this.history = new History(join(launch.home, '.hermes_history'))
    this.reports = new Reports(launch, {
      write: bytes => this.term.write(bytes),
      status: record => this.term.write(statusSequence(record)),
    })
    this.inline = launch.inline ? new InlineWriter() : null
    this.theme = launch.theme === 'light' ? LIGHT : DARK
    this.inputs = new Inputs(this)
  }

  start(): void {
    this.term.enter(
      events => this.input(events),
      () => {
        this.previous = null
        this.render()
      },
    )
    this.render()
    this.ticker = setInterval(() => {
      if (busy(this.turn)) this.busyTick += 0.04
      this.render()
    }, 100)
  }

  // ---- drawing -----------------------------------------------------------------------------------

  render(): void {
    if (this.scheduled) return
    this.scheduled = true
    setImmediate(() => {
      this.scheduled = false
      if (this.inline !== null) {
        this.term.write(this.inline.draw(drawInline(this, this.term.cols), this.term.cols, this.term.rows))
      } else {
        const frame = new Frame(this.term.cols, this.term.rows)
        draw(this, frame)
        this.term.write(paint(this.previous, frame))
        this.previous = frame
      }
      this.reports.update(this.reportState())
    })
  }

  private reportState(): ReportState {
    const prompt = this.prompts.current()
    return {
      model: this.session === null ? null : this.facts.model,
      title: this.facts.title,
      cwd: this.launch.cwd,
      prompt,
      question:
        prompt?.kind === 'clarify'
          ? prompt.questions.findIndex(q => this.promptUi?.answers.has(q.id) !== true)
          : 0,
      busy: busy(this.turn),
      outcome: this.outcome,
      stored: this.session !== null && this.stored.has(this.session) ? this.session : null,
    }
  }

  // ---- backend -----------------------------------------------------------------------------------

  connectionChanged(connection: Connection): void {
    this.secret.clear()
    if (connection.s === 'ready') {
      this.facts.version =
        connection.hello.server_version === '' ? null : `v${connection.hello.server_version}`
      void this.boot()
    } else if (connection.s === 'failed') {
      this.status = 'error…'
      this.transcript.note('error', `error: ${connection.reason}. Run \`hermes doctor\`; /quit to leave.`)
    } else if (connection.s === 'lost') {
      this.status = 'reconnecting…'
    }
    this.render()
  }

  private async boot(): Promise<void> {
    const client = this.backend.client
    const resume = this.launch.resume
    if (this.session === null) {
      if (resume !== null) {
        if (!(await this.openStored(resolveResume(client, resume)))) return
      } else this.useSession(newSessionId())
    }
    const session = this.session
    if (session === null || !(await this.stream.select(client, session, event => this.onEvent(event)))) return
    await Promise.all([this.loadFacts(), this.loadCommands()])
    if (session !== this.session || this.exiting) return
    this.inputs.reload(request => this.delivered(request))
    this.status = 'ready'
    this.reportReady()
    this.checkDisk()
    this.render()
  }

  /** Node's process start is the earliest moment the TUI owns: its uptime at the first ready is the launch
   *  latency. The backend buckets it and drops it unless the profile opted in; fire and forget. */
  private reportReady(): void {
    if (this.readyReported) return
    this.readyReported = true
    const report = {
      surface: 'tui',
      elapsed_ms: Math.round(process.uptime() * 1000),
      launch_id: this.launchId,
    } as const
    this.backend.client.call('shared_metrics.startup_latency', report).catch(() => undefined)
  }

  /** The server has this request: stored, running, or waiting in the queue. */
  private delivered(request: RequestId): boolean {
    return (
      this.inputs.queue.server.some(q => q.request === request) ||
      this.transcript.turns().some(t => t.request === request) ||
      this.transcript.rows().some(r => r.kind === 'user' && r.id === request && !r.pending)
    )
  }

  private useSession(id: SessionId): void {
    this.navigation++
    this.session = id
    this.route = new ModelRoute()
    this.route.active = this.launch.creation.model ?? null
    this.sessionLabel = createHash('sha256').update(id).digest('hex').slice(0, 8)
    if (this.launch.activeSessionFile !== null) {
      try {
        writeFileSync(this.launch.activeSessionFile, JSON.stringify({ session_id: id }), { mode: 0o600 })
      } catch {
        // the launcher's epilogue is best effort
      }
    }
  }

  private async openStored(target: SessionId | Promise<SessionId>): Promise<boolean> {
    this.navigation++
    const current = this.owner()
    try {
      const { info, page } = await readSession(this.backend.client, target)
      if (!current()) return false
      this.useSession(info.id)
      this.stored.add(info.id)
      this.route.observe(info)
      this.facts.title = info.title
      this.facts.usage = info.usage
      this.facts.systemPromptChars = info.system_prompt_chars ?? 0
      this.transcript.history(page.messages)
    } catch (error) {
      if (!current()) return false
      this.transcript.note('error', `error: ${errorMessage(error)}`)
      this.useSession(newSessionId())
    }
    return true
  }

  /** How a send creates this session when it is not stored yet (`session.info` takes the same). */
  create(): NewSession {
    return { source: 'tui', cwd: this.launch.cwd, ...this.launch.creation, ...this.route.selection }
  }

  modelOwner(): ModelOwner {
    const session = this.session
    if (!session) throw new Error('Hermes is still starting.')
    const current = this.owner()
    const stored = this.stored.has(session)
    return {
      session,
      stored,
      client: this.backend.client,
      current: () => current() && this.stored.has(session) === stored,
      pending: () => this.inputs.unsettled,
      updated: row => {
        this.facts.model = row.model
      },
      note: text => this.transcript.note('system', text),
    }
  }

  /** An idle send: the turn is the user's from Enter on, titled by the prompt until named. */
  startSending(request: RequestId, text: string): void {
    this.move({ m: 'send', request, at: Date.now() })
    this.provisionalTitle = text.split('\n')[0] ?? text
  }

  /** The send of `request` failed before admission: its row goes and the turn is idle again. */
  refused(request: RequestId): void {
    this.transcript.retract(request)
    this.move({ m: 'refused', request })
  }

  private async loadFacts(): Promise<void> {
    const client = this.backend.client
    const session = this.session
    const currentChat = this.owner()
    const [tools, skills, models, config] = await Promise.allSettled([
      session === null
        ? Promise.reject(new Error('no session'))
        : client.call('session.info', { session, create: this.create() }),
      client.call('skills.list'),
      client.call('models.list'),
      client.call('config.get', {
        keys: [
          'display.show_reasoning',
          'display.tui_theme',
          'display.program_status',
          'display.program_resume',
          'display.bell_on_complete',
          'display.bell_on_prompt',
          'display.busy_input_mode',
          'display.skin',
          'approvals.destructive_slash_confirm',
        ],
      }),
    ])
    if (!currentChat()) return
    if (tools.status === 'fulfilled') {
      if (!this.route.selection.model) this.route.observe(tools.value)
      this.facts.model = this.route.active?.model ?? tools.value.model
      this.facts.toolsets = tools.value.tools
        .map(group => ({ name: group.toolset, tools: group.tools.toSorted() }))
        .toSorted((a, b) => a.name.localeCompare(b.name))
      this.facts.contextMax = tools.value.context_window
    }
    if (skills.status === 'fulfilled') {
      this.skillList = skills.value.skills
      this.paletteItems = null
      const byCategory = new Map<string, string[]>()
      for (const skill of skills.value.skills) {
        if (!skill.enabled || !skill.available) continue
        byCategory.set(skill.category, [...(byCategory.get(skill.category) ?? []), skill.name])
      }
      this.facts.skills = [...byCategory].map(([name, names]) => ({ name, tools: names }))
    }
    if (models.status === 'fulfilled') {
      const current = models.value.current
      if (tools.status !== 'fulfilled') this.facts.model = this.route.active?.model ?? current?.model ?? null
      for (const provider of models.value.providers) {
        for (const model of provider.models) {
          if (model.id === current?.model && model.context_length !== null && tools.status !== 'fulfilled')
            this.facts.contextMax = model.context_length
        }
      }
    }
    if (config.status === 'fulfilled') {
      this.facts.showReasoning = config.value.values['display.show_reasoning'] === true
      const values = config.value.values
      this.reports.config = {
        programStatus: values['display.program_status'] !== false,
        programResume: values['display.program_resume'] !== false,
        bellOnComplete: values['display.bell_on_complete'] === true,
        bellOnPrompt: values['display.bell_on_prompt'] === true,
      }
      const theme = config.value.values['display.tui_theme']
      if (this.launch.theme === null && theme === 'light') this.theme = LIGHT
      this.confirmDestructive = values['approvals.destructive_slash_confirm'] !== false
      const skin = values['display.skin']
      if (typeof skin === 'string' && skin !== '') this.theme = skinned(this.theme, skin)
      // An unset key means the TUI's own default, `queue` (the shared config default reads `interrupt`):
      // only a value config.yaml sets itself counts.
      const mode = config.value.values['display.busy_input_mode']
      const set = config.value.explicit.includes('display.busy_input_mode')
      if (set && (mode === 'steer' || mode === 'queue' || mode === 'interrupt')) this.inputs.mode = mode
    }
  }

  private async loadCommands(): Promise<void> {
    try {
      this.commands = (await this.backend.client.call('commands.list')).commands
    } catch {
      this.commands = []
    }
    this.paletteItems = null
  }

  move(move: TurnMove): void {
    this.turn = step(this.turn, move)
  }

  private onEvent(event: Event): void {
    this.transcript.apply(event)
    this.prompts.apply(event)
    const now = Date.now()
    switch (event.kind) {
      case 'turn.started':
        this.move({ m: 'started', turn: event.turn, at: now })
        this.outcome = null
        if (this.session !== null) this.stored.add(this.session)
        this.escPrimed = false
        break
      case 'queue.changed':
        this.inputs.queue.server = event.queue
        break
      case 'turn.stopping':
        this.move({ m: 'stopping', turn: event.turn })
        break
      case 'turn.finished':
        this.move({ m: 'finished', turn: event.turn })
        this.lastTurnEnded = now
        this.facts.usage = event.usage
        this.speed.add(event.usage)
        // A cancelled turn reports idle (the program status rule for user interrupts).
        this.outcome =
          event.outcome === 'interrupted'
            ? { state: 'idle' }
            : event.outcome === 'failed'
              ? event.error === null || event.error.trim() === ''
                ? { state: 'error' }
                : { state: 'error', msg: event.error }
              : { state: 'done' }
        this.reports.turnEnded(event.outcome !== 'interrupted' && event.outcome !== 'failed')
        if (event.outcome === 'answered') {
          this.liveSessions = 0
          this.provisionalTitle = null
        }
        if (event.outcome === 'failed' && event.error !== null) this.transcript.note('failure', event.error)
        this.status = event.outcome === 'interrupted' ? 'ready' : 'ready'
        break
      case 'reset':
        this.move({ m: 'reset', turn: event.state?.turn?.id ?? null, at: now })
        this.inputs.queue.server = event.state?.queue ?? []
        break
      case 'session.updated':
        this.facts.title = event.session.title
        this.facts.systemPromptChars = event.session.system_prompt_chars ?? 0
        if (event.session.model !== null) this.facts.model = event.session.model
        this.route.observe(event.session)
        break
      case 'notice':
        this.transcript.note(
          event.level === 'error' ? 'error' : event.level === 'warning' ? 'warn' : 'system',
          event.text,
        )
        break
      case 'config.changed':
      case 'history.rewound':
      case 'message.committed':
      case 'message.started':
      case 'plugin.event':
      case 'prompt.closed':
      case 'prompt.opened':
      case 'reasoning.delta':
      case 'sessions.changed':
      case 'delegation.changed':
      case 'process.changed':
      case 'process.output':
      case 'program.changed':
      case 'text.delta':
      case 'tool.finished':
      case 'tool.progress':
      case 'tool.started':
      case 'turn.phase':
        // The transcript and the prompts above took these.
        break
      default: {
        const _exhaustive: never = event
        return _exhaustive
      }
    }
    this.syncPromptUi()
    if (event.kind === 'turn.started' || event.kind === 'message.started') this.scroll = 0
    this.render()
  }

  syncPromptUi(): void {
    const current = this.prompts.current()
    this.secret.focus(current)
    if (current === null) this.promptUi = null
    else if (this.promptUi?.id !== current.id) {
      this.promptUi = { id: current.id, selected: 0, question: 0, answers: new Map(), typing: null }
    }
  }

  currentPrompt(): Prompt | null {
    return this.prompts.current()
  }

  // ---- input -------------------------------------------------------------------------------------

  context(): Context {
    const prompt = this.prompts.current()
    if (prompt?.kind === 'approval') return 'approval'
    if (prompt?.kind === 'clarify') return 'clarify'
    if (this.confirm !== null) return 'confirm'
    if (this.picker !== null) return 'picker'
    if (this.paletteRows().length > 0) return 'palette'
    return 'composer'
  }

  private input(events: readonly InputEvent[]): void {
    // Characters typed in one read are one edit, so one undo step (main commits a key burst once).
    let typed = ''
    const flush = (): void => {
      if (typed !== '') this.keys.typeText(typed, false)
      typed = ''
    }
    for (const event of events) {
      if (event.kind === 'key' && this.keys.plainChar(event)) {
        this.escPrimed = false
        typed += event.text
        continue
      }
      flush()
      if (event.kind === 'paste') {
        this.escPrimed = false
        this.keys.typeText(event.text, true)
      } else if (event.kind === 'key') {
        this.keys.key(event)
      } else if (event.kind === 'mouse') {
        this.pointer.mouse(event)
      }
    }
    flush()
    this.render()
  }

  /** The hint row's text, when it has one. */
  hint(): string | null {
    return this.escPrimed && this.transcript.rows().some(r => r.kind === 'user')
      ? 'esc again to edit previous message'
      : this.reminder.hint
  }

  // ---- palette -----------------------------------------------------------------------------------

  /** The slash palette's rows for the draft as typed, or none when it is not a command word. */
  paletteRows(): PaletteRow[] {
    const text = this.draft.text()
    if (!/^\/[\w-]*$/.test(text)) return []
    // `Command.shared` (rw/cli 906 of contract.ts) is read when the server sends it; a server that
    // does not counts every command as shared. Either wire version compiles against this line.
    this.paletteItems ??= paletteItems(
      this.commands,
      this.skillList,
      command => !('shared' in command) || command.shared,
    )
    return offered(this.paletteItems, text)
  }

  // ---- submit ------------------------------------------------------------------------------------

  /** Ctrl+G / Alt+G: the draft in `$EDITOR`; what it saves is submitted. */
  async openEditor(): Promise<void> {
    let edited: string | null = null
    try {
      edited = await this.term.suspend(() => editInEditor(this.draft.text()))
    } catch (error) {
      this.transcript.note('system', `failed to open editor: ${errorMessage(error)}`)
    }
    if (edited !== null) {
      this.draft.set(edited)
      this.keys.dispatch(edited)
    }
    this.render()
  }

  async interrupt(): Promise<void> {
    const session = this.session
    if (session === null) return
    const turn = this.turn
    if (turn.p === 'idle') return // nothing on screen to stop: a late stop must not reach the next turn
    if (turn.p === 'running') this.move({ m: 'stopping', turn: turn.turn })
    // The turn on screen by its id (harness 24); a send not yet started has no id: whichever runs is ours.
    const id = turn.p === 'sending' ? null : turn.turn
    try {
      await this.backend.client.call('turn.interrupt', { session, turn: id })
    } catch {
      // the turn already ended
    }
    this.render()
  }

  // ---- prompts -----------------------------------------------------------------------------------

  // ---- pickers -----------------------------------------------------------------------------------

  // ---- exit --------------------------------------------------------------------------------------

  quit(): void {
    this.stop(0, true)
  }

  /** Leave with `code`; `userQuit` (quit, Ctrl+C/D, SIGINT) also removes the resume record. */
  stop(code: number, userQuit: boolean): void {
    if (this.exiting) return
    this.exiting = true
    if (this.ticker !== null) clearInterval(this.ticker)
    this.stream.clear()
    this.reports.close(userQuit)
    if (this.inline !== null) this.term.write(this.inline.finish())
    this.term.leave()
    this.backend.stop()
    this.exit(code)
  }

  /**
   * `/new` (`fresh`) and `/clear`: main asks before it ends a conversation. `/new` during a turn
   * starts the new session at once (the running one is not ended); `/clear` then refuses.
   */
  startOver(fresh: boolean): void {
    if (busy(this.turn)) {
      if (!fresh) {
        this.transcript.note('system', 'interrupt the current turn before trying to switch sessions')
        return
      }
      this.newConversation()
      this.transcript.note(
        'system',
        'new session started · the previous one keeps running in the background (Ctrl+X to switch)',
      )
      return
    }
    const run = (): void => {
      this.newConversation()
      if (fresh) this.transcript.note('system', 'new session started')
    }
    if (!this.confirmDestructive || this.launch.noConfirm) {
      run()
      return
    }
    this.confirm = {
      title: fresh ? 'Start a new session?' : 'Clear the current session?',
      detail: 'This ends the current conversation and clears the transcript.',
      cancelLabel: 'No, keep going',
      confirmLabel: fresh ? 'Yes, start a new session' : 'Yes, clear the session',
      selected: 0,
      run,
    }
  }

  newConversation(): void {
    this.inputs.reset()
    this.speed.clear()
    this.transcript.clear()
    this.prompts.clear()
    this.secret.focus(null)
    this.stream.clear()
    this.turn = { p: 'idle' }
    this.facts.title = null
    this.facts.usage = null
    this.facts.systemPromptChars = 0
    // The rule keeps the time since the last turn ended, and counts main's spare session again.
    this.liveSessions = 1
    this.useSession(newSessionId())
    void this.boot()
  }

  async switchTo(id: SessionId | Promise<SessionId>): Promise<void> {
    this.inputs.reset()
    this.speed.clear()
    this.transcript.clear()
    this.prompts.clear()
    this.secret.focus(null)
    this.stream.clear()
    this.session = null
    if (await this.openStored(id)) await this.boot()
  }
}
