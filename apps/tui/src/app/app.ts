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
  type ApprovalDecision,
  type Command,
  type Event,
  type NewSession,
  type Prompt,
  type RequestId,
  type SessionId,
  type Usage,
} from '@hermes/wire'
import type { Launch } from '../launch'
import { Draft } from '../model/composer'
import { History } from '../model/history'
import { Prompts } from '../model/prompts'
import { Speed } from '../model/speed'
import { Transcript } from '../model/transcript'
import { busy, step, type Turn, type TurnMove } from '../model/turn'
import type { InputEvent, Key } from '../term/input'
import { Frame, paint } from '../term/screen'
import type { Terminal } from '../term/terminal'
import type { Backend, Connection } from '../wire/backend'
import type { Toolset } from '../view/intro'
import { approvalChoices, type PaletteRow } from '../view/overlays'
import { DARK, LIGHT, type Theme } from '../view/theme'
import { lookup, type Action, type Context } from './bindings'
import { runSlash } from './commands'
import { editInEditor } from './editor'
import { draw } from './layout'
import { Inputs } from './queue'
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
  promptUi: PromptUi | null = null
  picker: Picker | null = null
  paletteSelected = 0
  scroll = 0
  lastTurnEnded: number | null = null
  /** Main shows `1 session` until this process's first answered turn (its gateway's spare session). */
  liveSessions = 1
  /** What the status rule shows until the backend names the session: the prompt being answered. */
  provisionalTitle: string | null = null
  readonly placeholder = PLACEHOLDERS[Math.floor(Math.random() * PLACEHOLDERS.length)] ?? ''
  busyTick = Math.floor(Math.random() * 15)
  /** An Esc on an idle, empty composer primes the next one (main's backtrack prime). */
  escPrimed = false
  private escAt = 0
  private emptyEnterAt = 0
  private previous: Frame | null = null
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
      const frame = new Frame(this.term.cols, this.term.rows)
      draw(this, frame)
      this.term.write(paint(this.previous, frame))
      this.previous = frame
    })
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

  private async openStored(target: string): Promise<void> {
    const client = this.backend.client
    let id = target
    try {
      if (target === 'latest') {
        const page = await client.call('sessions.list', { limit: 1 })
        const newest = page.sessions[0]
        if (newest === undefined) {
          this.transcript.note('error', 'error: No previous session found to resume.')
          this.useSession(newSessionId())
          return
        }
        id = newest.id
      }
      const [info, page] = await Promise.all([
        client.call('sessions.get', { session: id as SessionId }),
        client.call('sessions.messages', { session: id as SessionId }),
      ])
      this.useSession(info.id)
      this.facts.title = info.title
      this.facts.usage = info.usage
      this.facts.systemPromptChars = info.system_prompt_chars ?? 0
      this.transcript.history(page.messages)
    } catch (error) {
      this.transcript.note('error', `error: ${(error as Error).message}`)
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
        keys: ['display.show_reasoning', 'display.tui_theme', 'display.busy_input_mode'],
      }),
    ])
    if (tools.status === 'fulfilled') {
      this.facts.toolsets = tools.value.tools
        .map(group => ({ name: group.toolset, tools: group.tools.toSorted() }))
        .toSorted((a, b) => a.name.localeCompare(b.name))
      this.facts.contextMax = tools.value.context_window
    }
    if (skills.status === 'fulfilled') {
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
      const theme = config.value.values['display.tui_theme']
      if (this.launch.theme === null && theme === 'light') this.theme = LIGHT
      // `interrupt` is also what an unset key reads as (the config default every surface shares),
      // and an unset key means the TUI's own default, `queue`; config.get cannot tell them apart.
      const mode = config.value.values['display.busy_input_mode']
      if (mode === 'steer' || mode === 'queue') this.inputs.mode = mode
    }
  }

  private async loadCommands(): Promise<void> {
    try {
      this.commands = (await this.backend.client.call('commands.list')).commands
    } catch {
      this.commands = []
    }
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
      default:
        break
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
        if (event.action === 'wheel-up') this.scrollBy(3)
        if (event.action === 'wheel-down') this.scrollBy(-3)
      }
    }
    flush()
    this.render()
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
    if (context === 'picker') return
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

  private act(action: Action, context: Context, key: Key): void {
    void key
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
        if (this.inputs.queue.editing !== null) {
          this.inputs.remove(this.inputs.queue.editing)
          this.draft.clear()
        }
        return
      case 'editor':
        void this.openEditor()
        return
      case 'backspace':
        if (context === 'clarify' && this.promptUi !== null && this.promptUi.typing !== null)
          this.promptUi.typing = this.promptUi.typing.slice(0, -1)
        else if (context === 'composer' || context === 'palette') this.draft.backspace()
        return
      default:
        this.edit(action, context)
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
    if (context === 'approval') {
      this.answerApproval('deny')
      return
    }
    if (context === 'clarify') {
      void this.answerClarify(true)
      return
    }
    if (context === 'picker') {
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
    if (context === 'composer' || context === 'palette') this.composerEscape()
    else if (context === 'picker') this.picker = null
    else if (context === 'approval') this.answerApproval('deny')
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
    const word = text.slice(1).toLowerCase()
    const rows: { row: PaletteRow; rank: number }[] = []
    for (const command of this.commands) {
      const usage = command.args === '' ? '' : ` (usage: /${command.name} ${command.args})`
      const names = [command.name, ...command.aliases]
      names.forEach((name, i) => {
        const rank = name.startsWith(word) ? 0 : name.includes(word) ? 1 : -1
        if (rank < 0) return
        rows.push({
          row: {
            name: `/${name}`,
            description:
              i === 0
                ? `${command.description}${usage}`
                : `${command.description} (alias for /${command.name})`,
          },
          rank,
        })
      })
    }
    return rows.toSorted((a, b) => a.rank - b.rank).map(r => r.row)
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
    if (context === 'palette') {
      const rows = this.paletteRows()
      const typed = this.draft.text()
      const exact = rows.some(r => r.name === typed)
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
      this.transcript.note('system', `failed to open editor: ${(error as Error).message}`)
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
    const decision: ApprovalDecision =
      force ?? (choice === 'tell' || choice === undefined ? 'deny' : (choice as ApprovalDecision))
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
    const value = picker.values[picker.selected]
    this.picker = null
    if (value === undefined) return
    await runSlash(this, value, { echo: false })
  }

  // ---- exit --------------------------------------------------------------------------------------

  quit(): void {
    if (this.exiting) return
    this.exiting = true
    if (this.ticker !== null) clearInterval(this.ticker)
    this.unfollow?.()
    this.term.leave()
    this.backend.stop()
    this.exit(0)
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
    this.lastTurnEnded = null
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
