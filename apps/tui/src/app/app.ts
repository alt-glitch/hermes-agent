/**
 * The running UI: owns the state of each feature, turns input and wire events into state changes,
 * and asks for a frame when something visible changed. Drawing is `layout.ts`; keys are
 * `bindings.ts`; slash commands are `commands.ts`.
 */

import { createHash } from 'node:crypto'
import { writeFileSync } from 'node:fs'
import { join } from 'node:path'
import {
  newSessionId,
  parseId,
  type ApprovalDecision,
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
import { Draft } from '../model/composer'
import { History } from '../model/history'
import { Prompts } from '../model/prompts'
import { lineAt, selectedText, wordAt, type Point, type Selection } from '../model/selection'
import { Speed } from '../model/speed'
import { Transcript } from '../model/transcript'
import { busy, step, type Turn, type TurnMove } from '../model/turn'
import type { InputEvent, Key, Mouse } from '../term/input'
import { InlineWriter } from '../term/inline'
import { Frame, paint } from '../term/screen'
import type { Terminal } from '../term/terminal'
import { errorMessage } from '../errors'
import type { Backend, Connection } from '../wire/backend'
import type { Line } from '../text/styled'
import type { Toolset } from '../view/intro'
import { approvalChoices, type ConfirmState, type PaletteRow, type SwitcherRow } from '../view/overlays'
import { skinned } from '../view/skin'
import { DARK, LIGHT, type Theme } from '../view/theme'
import { lookup, spec, type Action, type Context } from './bindings'
import { deleteStored, isLocalCommand, runSlash } from './commands'
import { editInEditor } from './editor'
import { draw, drawInline } from './layout'
import { offered, paletteItems, type Item } from './palette'
import { Inputs } from './queue'
import { Reports, type Outcome, type ReportState } from './reports'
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
/** Main's double-Esc and double-Enter windows (`src/config/timing.ts`, `useSubmission.ts`). */
const DOUBLE_ESC_MS = 500
const DOUBLE_ENTER_MS = 450

export class App {
  readonly transcript = new Transcript()
  readonly prompts = new Prompts()
  readonly draft = new Draft()
  /** The model's recent latency and tokens per second (main's agent keeps it per session). */
  readonly speed = new Speed()
  readonly history: History
  /** What was sent and waits: the journal, the queued strip, busy modes, `!cmd`. */
  readonly inputs: Inputs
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
  /** An Esc on an idle, empty composer primes the next one (main's backtrack prime). */
  escPrimed = false
  private escAt = 0
  private emptyEnterAt = 0
  private previous: Frame | null = null
  /** The transcript as last drawn: which content line is at the top and how many show. */
  view: { start: number; rows: number; content: readonly Line[]; cols: number } | null = null
  /** The transcript text the mouse selected, if any. */
  selection: Selection | null = null
  private pressed: Point | null = null
  private clicks = { at: 0, line: -1, col: -1, count: 0 }
  /** Inline mode's writer (the normal screen and its scrollback), or null for the full screen. */
  private readonly inline: InlineWriter | null
  private scheduled = false
  private ticker: ReturnType<typeof setInterval> | null = null
  private unfollow: (() => void) | null = null
  private exiting = false

  constructor(
    readonly launch: Launch,
    private readonly term: Terminal,
    readonly backend: Backend,
    private readonly exit: (code: number) => void,
  ) {
    this.history = new History(join(launch.home, '.hermes_history'))
    this.reports = new Reports(launch, bytes => this.term.write(bytes))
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
      answered: new Set(prompt?.kind === 'clarify' ? (this.promptUi?.answers.keys() ?? []) : []),
      busy: busy(this.turn),
      outcome: this.outcome,
      stored: this.session !== null && this.stored.has(this.session) ? this.session : null,
    }
  }

  // ---- backend -----------------------------------------------------------------------------------

  connectionChanged(connection: Connection): void {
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
      if (resume !== null) await this.openStored(resume)
      else this.useSession(newSessionId())
    }
    const session = this.session
    if (session !== null && this.unfollow === null) {
      this.unfollow = await client.follow(session, event => this.onEvent(event)).catch(() => null)
    }
    await Promise.all([this.loadFacts(), this.loadCommands()])
    this.inputs.reload(request => this.delivered(request))
    this.status = 'ready'
    this.render()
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
    this.session = id
    this.sessionLabel = createHash('sha256').update(id).digest('hex').slice(0, 8)
    if (this.launch.activeSessionFile !== null) {
      try {
        writeFileSync(this.launch.activeSessionFile, JSON.stringify({ session_id: id }), { mode: 0o600 })
      } catch {
        // the launcher's epilogue is best effort
      }
    }
  }

  /** `target`: `latest`, or an id as typed (`--resume <id>`, `/resume <id>`). */
  private async openStored(target: string): Promise<void> {
    const client = this.backend.client
    try {
      let id: SessionId
      if (target === 'latest') {
        const page = await client.call('sessions.list', { limit: 1 })
        const newest = page.sessions[0]
        if (newest === undefined) {
          this.transcript.note('error', 'error: No previous session found to resume.')
          this.useSession(newSessionId())
          return
        }
        id = newest.id
      } else {
        const typed = parseId('SessionId', target)
        // What the server answers for an id it does not have.
        if (typed === null) throw new Error(`no session ${target}`)
        id = typed
      }
      const [info, page] = await Promise.all([
        client.call('sessions.get', { session: id }),
        client.call('sessions.messages', { session: id }),
      ])
      this.useSession(info.id)
      this.stored.add(info.id)
      this.facts.title = info.title
      this.facts.usage = info.usage
      this.facts.systemPromptChars = info.system_prompt_chars ?? 0
      this.transcript.history(page.messages)
    } catch (error) {
      this.transcript.note('error', `error: ${errorMessage(error)}`)
      this.useSession(newSessionId())
    }
  }

  /** How a send creates this session when it is not stored yet (`session.info` takes the same). */
  create(): NewSession {
    return { source: 'tui', cwd: this.launch.cwd }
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
    if (tools.status === 'fulfilled') {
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
      this.facts.model = current?.model ?? null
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

  private syncPromptUi(): void {
    const current = this.prompts.current()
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
      if (typed !== '') this.typeText(typed, false)
      typed = ''
    }
    for (const event of events) {
      if (event.kind === 'key' && this.plainChar(event)) {
        this.escPrimed = false
        typed += event.text
        continue
      }
      flush()
      if (event.kind === 'paste') {
        this.escPrimed = false
        this.typeText(event.text, true)
      } else if (event.kind === 'key') {
        this.key(event)
      } else if (event.kind === 'mouse') {
        this.mouse(event)
      }
    }
    flush()
    this.render()
  }

  /** Where a mouse event lands in the transcript's content, or null outside the transcript. */
  private pointAt(x: number, y: number, clamp: boolean): Point | null {
    const view = this.view
    if (view === null || view.rows === 0) return null
    const maxCol = view.cols - 4
    if (!clamp && (y < 0 || y >= view.rows || x < 1 || x > maxCol)) return null
    const row = Math.max(0, Math.min(view.rows - 1, y))
    return { line: view.start + row, col: Math.max(1, Math.min(maxCol, x)) }
  }

  /** A transcript line's cells as drawn (selection reads text from the cells, like a terminal). */
  private cellsOf(line: number): string[] {
    const view = this.view
    if (view === null) return []
    const frame = new Frame(view.cols, 1)
    frame.put(0, 1, view.content[line] ?? [], view.cols - 3)
    const cells = frame.rowCells(0)
    cells[0] = '' // the transcript's left padding column holds no text
    return cells
  }

  private mouse(event: Mouse): void {
    if (event.action === 'wheel-up') this.scrollBy(3)
    else if (event.action === 'wheel-down') this.scrollBy(-3)
    else if (event.action === 'press' && event.button === 2) {
      if (this.selection !== null) this.copySelection()
    } else if (event.action === 'press' && event.button === 0) {
      const point = this.pointAt(event.x, event.y, false)
      this.selection = null
      this.pressed = point
      if (point === null) return
      // Clicks on one cell within 500 ms count up: a word, then the line (main's multi-click).
      const now = Date.now()
      const again =
        now - this.clicks.at <= 500 && this.clicks.line === point.line && this.clicks.col === point.col
      this.clicks = { at: now, line: point.line, col: point.col, count: again ? this.clicks.count + 1 : 1 }
      if (this.clicks.count === 2) this.selection = wordAt(this.cellsOf(point.line), point.line, point.col)
      if (this.clicks.count >= 3) this.selection = lineAt(this.cellsOf(point.line), point.line)
    } else if (event.action === 'drag' && event.button === 0 && this.pressed !== null) {
      const focus = this.pointAt(event.x, event.y, true)
      if (focus !== null) this.selection = { anchor: this.pressed, focus }
    } else if (event.action === 'release') {
      this.pressed = null
    }
  }

  /** Put the selection on the clipboard (OSC 52; tmux needs it passed through) and drop it. */
  private copySelection(): void {
    const selection = this.selection
    if (selection === null) return
    const text = selectedText(selection, line => this.cellsOf(line))
    const osc = `\x1b]52;c;${Buffer.from(text, 'utf8').toString('base64')}\x07`
    this.term.write(this.launch.tmux ? `\x1bPtmux;${osc.replaceAll('\x1b', '\x1b\x1b')}\x1b\\` : osc)
    this.selection = null
  }

  /** A printable key with no binding, typed into the composer. */
  private plainChar(key: Key): boolean {
    const context = this.context()
    return (
      (context === 'composer' || context === 'palette') &&
      key.name === 'char' &&
      !key.ctrl &&
      !key.alt &&
      !key.meta &&
      lookup(context, key) === null
    )
  }

  private key(key: Key): void {
    const context = this.context()
    const armed = context === 'picker' ? (this.picker?.switcher?.armed ?? null) : null
    if (armed !== null && this.picker?.switcher !== undefined) {
      // Once armed, only a second `d` deletes; any other key takes the question back (main).
      this.picker.switcher.armed = null
      if (spec(key) === 'd') void deleteStored(this, armed).then(() => this.render())
      return
    }
    const action = lookup(context, key)
    if (action !== 'escape') this.escPrimed = false
    if (action !== null) {
      this.act(action, context, key)
      return
    }
    if (key.name === 'char' && !key.ctrl && !key.alt && !key.meta) this.typeChar(context, key.text)
  }

  private typeChar(context: Context, text: string): void {
    if (context === 'approval') {
      const n = Number.parseInt(text, 10)
      const prompt = this.prompts.current()
      if (
        prompt?.kind === 'approval' &&
        n >= 1 &&
        n <= approvalChoices(prompt).length &&
        this.promptUi !== null
      ) {
        this.promptUi.selected = n - 1
        this.answerApproval()
      }
      return
    }
    if (context === 'clarify') {
      const ui = this.promptUi
      const prompt = this.prompts.current()
      if (ui === null || prompt?.kind !== 'clarify') return
      const question = prompt.questions[ui.question]
      if (ui.typing === null && question !== undefined && question.choices.length > 0) {
        const n = Number.parseInt(text, 10)
        if (n >= 1 && n <= question.choices.length + 1) {
          ui.selected = n - 1
          this.clarifyEnter()
        }
        return
      }
      ui.typing = (ui.typing ?? '') + text
      return
    }
    if (context === 'confirm') {
      const answer = text.toLowerCase()
      if (answer === 'y' || answer === 'n') this.answerConfirm(answer === 'y')
      return
    }
    if (context === 'picker') {
      this.armDelete(text)
      return
    }
    this.typeText(text, false)
  }

  private typeText(text: string, pasted: boolean): void {
    const ui = this.promptUi
    if (this.context() === 'clarify' && ui !== null) {
      ui.typing = (ui.typing ?? '') + text
      return
    }
    if (pasted) this.draft.paste(text)
    else this.draft.insert(text)
    this.paletteSelected = 0
    this.history.reset()
  }

  private scrollBy(rows: number): void {
    this.scroll = Math.max(0, this.scroll + rows)
  }

  private act(action: Action, context: Context, _key: Key): void {
    switch (action) {
      case 'cancel':
        this.cancel(context)
        return
      case 'redraw':
        this.previous = null
        return
      case 'page-up':
        this.scrollBy(Math.max(4, Math.floor(this.term.rows / 2)))
        return
      case 'page-down':
        this.scrollBy(-Math.max(4, Math.floor(this.term.rows / 2)))
        return
      case 'scroll-up':
        this.scrollBy(1)
        return
      case 'scroll-down':
        this.scrollBy(-1)
        return
      case 'submit':
        this.enter(context)
        return
      case 'newline':
        this.draft.insert('\n')
        return
      case 'eof':
        if (this.draft.empty) this.quit()
        return
      case 'escape':
        this.escape(context)
        return
      case 'up':
      case 'down':
        this.vertical(context, action === 'up' ? -1 : 1)
        return
      case 'complete':
        this.completePalette()
        return
      case 'toggle-paste':
        this.draft.toggleChip()
        return
      case 'next-question':
      case 'prev-question':
        this.switchQuestion(action === 'next-question' ? 1 : -1)
        return
      case 'close':
        this.picker = null
        return
      case 'scope':
        if (this.picker?.scope !== undefined)
          this.picker.scope = this.picker.scope === 'session' ? 'global' : 'session'
        return
      case 'model-picker':
        void runSlash(this, '/model')
        return
      case 'undo':
        this.draft.undo()
        return
      case 'redo':
        this.draft.redo()
        return
      case 'kill-end':
        this.draft.killToLineEnd()
        this.inputs.retry()
        return
      case 'retry':
        this.inputs.retry()
        return
      case 'queue-delete':
        // Ctrl+X deletes the queued row being edited, else opens the session switcher (main).
        if (this.inputs.queue.editing !== null) {
          this.inputs.remove(this.inputs.queue.editing)
          this.draft.clear()
        } else void runSlash(this, '/resume', { echo: false })
        return
      case 'editor':
        void this.openEditor()
        return
      case 'backspace':
        if (context === 'clarify' && this.promptUi !== null && this.promptUi.typing !== null)
          this.promptUi.typing = this.promptUi.typing.slice(0, -1)
        else if (context === 'composer' || context === 'palette') this.draft.backspace()
        return
      case 'left':
      case 'right':
      case 'home':
      case 'end':
      case 'word-left':
      case 'word-right':
      case 'delete':
      case 'delete-word':
      case 'kill-start':
      case 'pick':
        this.edit(action, context)
        return
      default: {
        const _exhaustive: never = action
        return _exhaustive
      }
    }
  }

  private edit(action: Action, context: Context): void {
    if (context !== 'composer' && context !== 'palette') return
    const d = this.draft
    const table: Partial<Record<Action, () => void>> = {
      left: () => d.left(),
      right: () => d.right(),
      home: () => d.home(),
      end: () => d.end(),
      'word-left': () => d.wordLeft(),
      'word-right': () => d.wordRight(),
      delete: () => d.deleteForward(),
      'delete-word': () => d.deleteWordBack(),
      'kill-start': () => d.killToLineStart(),
      'kill-end': () => d.killToLineEnd(),
    }
    table[action]?.()
  }

  private cancel(context: Context): void {
    if (this.selection !== null) {
      this.copySelection()
      return
    }
    if (context === 'approval') {
      this.answerApproval('deny')
      return
    }
    if (context === 'clarify') {
      void this.answerClarify(true)
      return
    }
    if (context === 'confirm' || context === 'picker') {
      this.confirm = null
      this.picker = null
      return
    }
    if (!this.draft.empty) {
      this.draft.clear()
      this.inputs.queue.editing = null
      return
    }
    if (busy(this.turn)) {
      void this.interrupt()
      return
    }
    this.quit()
  }

  private escape(context: Context): void {
    if (this.selection !== null) this.selection = null
    else if (context === 'composer' || context === 'palette') this.composerEscape()
    else if (context === 'confirm') this.confirm = null
    else if (context === 'picker') {
      const back = this.picker?.back
      if (back === undefined) this.picker = null
      else void Promise.resolve(back()).then(() => this.render())
    } else if (context === 'approval') this.answerApproval('deny')
    else if (context === 'clarify') {
      if (this.promptUi !== null && this.promptUi.typing !== null) this.promptUi.typing = null
      else void this.answerClarify(true)
    }
  }

  /**
   * Esc in the composer (`INVENTORY.md` §5.1): cancels a queue edit; twice within 500 ms discards
   * the draft into history, or interrupts a running turn when there is no draft; on an idle, empty
   * composer one Esc primes `esc again to edit previous message`.
   */
  private composerEscape(): void {
    if (this.inputs.queue.editing !== null) {
      this.inputs.queue.editing = null
      this.draft.clear()
      return
    }
    const now = Date.now()
    const double = now - this.escAt <= DOUBLE_ESC_MS
    this.escAt = now
    if (double && !this.draft.empty) {
      const text = this.draft.text()
      if (text.trim() !== '') this.history.add(text)
      this.draft.clear()
      this.escAt = 0
      this.escPrimed = false
      return
    }
    if (double && busy(this.turn)) {
      void this.interrupt()
      this.escAt = 0
      this.escPrimed = false
      return
    }
    // The second Esc of a prime opens main's rewind browser, which needs a rewind verb on the
    // wire (none yet): it only takes the hint down.
    const eligible = !busy(this.turn) && this.draft.empty && this.session !== null
    this.escPrimed = eligible && !this.escPrimed
  }

  /** The hint row's text, when it has one. */
  hint(): string | null {
    return this.escPrimed && this.transcript.rows().some(r => r.kind === 'user')
      ? 'esc again to edit previous message'
      : null
  }

  private vertical(context: Context, direction: -1 | 1): void {
    if (context === 'confirm' && this.confirm !== null) {
      this.confirm.selected = direction < 0 ? 0 : 1
      return
    }
    if (context === 'picker' && this.picker !== null) {
      const n = this.picker.rows.length
      this.picker.selected = (this.picker.selected + direction + n) % Math.max(1, n)
      return
    }
    if ((context === 'approval' || context === 'clarify') && this.promptUi !== null) {
      const count = this.promptChoiceCount()
      this.promptUi.selected = (this.promptUi.selected + direction + count) % Math.max(1, count)
      return
    }
    if (context === 'palette') {
      const n = this.paletteRows().length
      this.paletteSelected = (this.paletteSelected + direction + n) % Math.max(1, n)
      return
    }
    if (this.draft.vertical(direction)) return
    // The queue comes before history: Up selects its first row, Down its last (main's order).
    const row = this.inputs.queue.cycle(direction < 0 ? 1 : -1)
    if (row !== null) {
      this.draft.set(row.text)
      return
    }
    const entry = this.history.step(direction, this.draft.text())
    if (entry !== null) this.draft.set(entry)
  }

  private promptChoiceCount(): number {
    const prompt = this.prompts.current()
    if (prompt?.kind === 'approval') return approvalChoices(prompt).length
    if (prompt?.kind === 'clarify')
      return (prompt.questions[this.promptUi?.question ?? 0]?.choices.length ?? 0) + 1
    return 1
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

  private completePalette(): void {
    const row = this.paletteRows()[this.paletteSelected]
    if (row !== undefined) this.draft.set(row.name)
  }

  // ---- submit ------------------------------------------------------------------------------------

  private enter(context: Context): void {
    if (context === 'approval') {
      this.answerApproval()
      return
    }
    if (context === 'clarify') {
      this.clarifyEnter()
      return
    }
    if (context === 'picker') {
      void this.pick()
      return
    }
    if (context === 'confirm') {
      this.answerConfirm(this.confirm?.selected === 1)
      return
    }
    if (context === 'palette') {
      const rows = this.paletteRows()
      const typed = this.draft.text()
      // A fully typed command name runs as typed; only a partial word takes the selected row.
      const word = typed.slice(1).toLowerCase()
      const exact =
        rows.some(r => r.name === typed) ||
        isLocalCommand(word) ||
        this.commands.some(c => c.name === word || c.aliases.includes(word))
      const row = rows[this.paletteSelected]
      if (!exact && row !== undefined) this.draft.set(row.name)
    }
    const text = this.draft.text()
    if (text.trim() === '') {
      this.emptyEnter()
      return
    }
    this.emptyEnterAt = 0
    if (this.inputs.queue.editing !== null) {
      void this.inputs.commitEdit(text)
      return
    }
    this.dispatch(text)
  }

  /** A submitted line: a slash command runs at once (never queued), `!cmd` runs here, the rest is sent. */
  private dispatch(text: string): void {
    const shown = [...this.draft.view()]
    const display = shown.map(u => (typeof u === 'string' ? u : u.label)).join('')
    const pastes = shown.flatMap(u => (typeof u === 'string' ? [] : [u.text]))
    this.history.add(text)
    this.scroll = 0
    if (text.startsWith('/')) {
      this.draft.clear()
      if (!this.inputs.command(text)) void runSlash(this, text)
      return
    }
    if (text.startsWith('!')) {
      this.draft.clear()
      void this.inputs.shell(text.slice(1).trim())
      return
    }
    // The journal clears the composer once the input is on disk.
    void this.inputs.submit(text, shown.some(u => typeof u !== 'string') ? display : null, pastes)
  }

  /** Enter twice on an empty composer: interrupts a running turn, else resends an unconfirmed input. */
  private emptyEnter(): void {
    const now = Date.now()
    const double = now - this.emptyEnterAt < DOUBLE_ENTER_MS
    this.emptyEnterAt = now
    if (!double) return
    if (busy(this.turn)) void this.interrupt()
    else this.inputs.retry()
  }

  /** Ctrl+G / Alt+G: the draft in `$EDITOR`; what it saves is submitted. */
  private async openEditor(): Promise<void> {
    let edited: string | null = null
    try {
      edited = await this.term.suspend(() => editInEditor(this.draft.text()))
    } catch (error) {
      this.transcript.note('system', `failed to open editor: ${errorMessage(error)}`)
    }
    if (edited !== null) {
      this.draft.set(edited)
      this.dispatch(edited)
    }
    this.render()
  }

  async interrupt(): Promise<void> {
    const session = this.session
    if (session === null) return
    const turn = this.turn
    if (turn.p === 'running') this.move({ m: 'stopping', turn: turn.turn })
    try {
      await this.backend.client.call('turn.interrupt', { session })
    } catch {
      // the turn already ended
    }
    this.render()
  }

  // ---- prompts -----------------------------------------------------------------------------------

  private answerApproval(force?: ApprovalDecision): void {
    const prompt = this.prompts.current()
    const ui = this.promptUi
    if (prompt?.kind !== 'approval' || ui === null || this.session === null) return
    const choice = approvalChoices(prompt)[ui.selected]
    const decision: ApprovalDecision = force ?? (choice === 'tell' || choice === undefined ? 'deny' : choice)
    this.prompts.answered(prompt.id)
    this.syncPromptUi()
    void this.backend.client
      .call('turn.respond', {
        session: this.session,
        prompt: prompt.id,
        answer: { kind: 'approval', decision },
      })
      .catch(() => undefined)
  }

  private clarifyEnter(): void {
    const prompt = this.prompts.current()
    const ui = this.promptUi
    if (prompt?.kind !== 'clarify' || ui === null) return
    const question = prompt.questions[ui.question]
    if (question === undefined) return
    let answer: string | null = null
    if (ui.typing !== null) answer = ui.typing
    else if (question.choices.length === 0) {
      ui.typing = ''
      return
    } else if (ui.selected >= question.choices.length) {
      ui.typing = ''
      return
    } else answer = question.choices[ui.selected] ?? null
    if (answer === null) return
    ui.answers.set(question.id, answer)
    ui.typing = null
    ui.selected = 0
    const next = prompt.questions.findIndex(q => !ui.answers.has(q.id))
    if (next >= 0) {
      ui.question = next
      return
    }
    void this.answerClarify(false)
  }

  private switchQuestion(direction: 1 | -1): void {
    const prompt = this.prompts.current()
    const ui = this.promptUi
    if (prompt?.kind !== 'clarify' || ui === null) return
    const n = prompt.questions.length
    ui.question = (ui.question + direction + n) % n
    ui.selected = 0
    ui.typing = null
  }

  private async answerClarify(cancelled: boolean): Promise<void> {
    const prompt = this.prompts.current()
    const ui = this.promptUi
    if (prompt?.kind !== 'clarify' || ui === null || this.session === null) return
    const answers: Record<string, string | null> = {}
    for (const question of prompt.questions)
      answers[question.id] = cancelled ? null : (ui.answers.get(question.id) ?? null)
    this.prompts.answered(prompt.id)
    if (!cancelled) {
      const lines = prompt.questions.map(q => `${q.question} → ${ui.answers.get(q.id) ?? '(skipped)'}`)
      const owner = prompt.call === null ? null : this.transcript.rowOfCall(prompt.call)
      this.transcript.note('clarify', lines.join('\n'), undefined, owner ?? undefined)
    }
    this.syncPromptUi()
    await this.backend.client
      .call('turn.respond', {
        session: this.session,
        prompt: prompt.id,
        answer: { kind: 'clarify', answers },
      })
      .catch(() => undefined)
    this.render()
  }

  // ---- pickers -----------------------------------------------------------------------------------

  private async pick(): Promise<void> {
    const picker = this.picker
    if (picker === null) return
    // A view with nothing to choose (the skill inspect view): Enter goes back, as Esc does.
    if (picker.rows.length === 0 && picker.back !== undefined) {
      await picker.back()
      this.render()
      return
    }
    const action = picker.actions?.[picker.selected]
    if (action !== undefined) {
      await action()
      this.render()
      return
    }
    const value = picker.values[picker.selected]
    this.picker = null
    // The switcher's current row is this session: Enter just closes it.
    if (value === undefined || value === '') return
    await runSlash(this, value, { echo: false })
  }

  // ---- exit --------------------------------------------------------------------------------------

  quit(): void {
    this.stop(0, true)
  }

  /** Leave with `code`; `userQuit` (quit, Ctrl+C/D, SIGINT) also removes the resume record. */
  stop(code: number, userQuit: boolean): void {
    if (this.exiting) return
    this.exiting = true
    if (this.ticker !== null) clearInterval(this.ticker)
    this.unfollow?.()
    this.reports.close(userQuit)
    if (this.inline !== null) this.term.write(this.inline.finish())
    this.term.leave()
    this.backend.stop()
    this.exit(code)
  }

  /** A `d` on a stored row of the session switcher arms its delete. */
  private armDelete(text: string): void {
    const open = this.picker?.switcher
    const row = open?.rows[this.picker?.selected ?? -1]
    if (open !== undefined && text.toLowerCase() === 'd' && row?.kind === 'stored') open.armed = row.id
  }

  private answerConfirm(yes: boolean): void {
    const open = this.confirm
    this.confirm = null
    if (yes) open?.run()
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
    this.unfollow?.()
    this.unfollow = null
    this.turn = { p: 'idle' }
    this.facts.title = null
    this.facts.usage = null
    this.facts.systemPromptChars = 0
    // The rule keeps the time since the last turn ended, and counts main's spare session again.
    this.liveSessions = 1
    this.useSession(newSessionId())
    void this.boot()
  }

  async switchTo(id: string): Promise<void> {
    this.inputs.reset()
    this.speed.clear()
    this.transcript.clear()
    this.prompts.clear()
    this.unfollow?.()
    this.unfollow = null
    this.session = null
    await this.openStored(id)
    await this.boot()
  }
}
