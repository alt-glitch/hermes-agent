/**
 * What the UI tells the terminal besides the screen (INVENTORY.md §12), each derived from the
 * app's state after a paint, as main's Ink TUI does (ui-tui useMainApp.ts, useProgramStatus.ts,
 * useProgramResume.ts):
 * - the title: OSC 1 (tab) `<marker> <title>` and OSC 2 (window) `<marker> <title> · <model> ·
 *   <cwd>`, marker `⚠` a question waits, `⏳` busy, `✓` idle; `Hermes` until the model is known;
 * - OSC 7501 program status (`display.program_status`): idle, working, blocked (with why), done,
 *   error; reported 150 ms after it settles, cleared at exit. The sequence is OpenTUI's
 *   (`setProgramStatus`); this module decides what it says;
 * - OSC 7577 program resume (`display.program_resume`): the command that brings this session back,
 *   once the session is stored, signed with the pane's token; reported afresh after a stop and
 *   `fg`; cleared only when the user quits;
 * - the bell when a turn completes or a question opens, when configured.
 */

import { createHash } from 'node:crypto'
import type { ProgramStatus } from '@opentui/core'
import type { Prompt } from '@hermes/wire'
import type { Launch } from '../launch'
import type { SessionState } from '../state/session'

export type { ProgramStatus }

/** How the last turn ended, until the next one starts. */
export type Outcome = { readonly state: 'done' | 'error' | 'idle'; readonly msg?: string } | null

export interface ReportState {
  readonly model: string | null
  readonly title: string | null
  readonly cwd: string
  readonly prompt: Prompt | null
  /** For an open clarify: the question shown, the first one not yet answered (main names it). */
  readonly question: number
  readonly busy: boolean
  readonly outcome: Outcome
  /** The shown session, once the backend has stored it (`--resume` finds only those). */
  readonly stored: string | null
}

export interface ReportConfig {
  readonly programStatus: boolean
  readonly programResume: boolean
  readonly bellOnComplete: boolean
  readonly bellOnPrompt: boolean
}

/** Where reports go: raw bytes in the screen's output order, and a program status record. */
export interface ReportSink {
  readonly write: (bytes: string) => void
  readonly status: (record: ProgramStatus) => void
}

const STATUS_SETTLE_MS = 150
const RESUME_SETTLE_MS = 50
const LIMIT_BYTES = 2048
// The specs discard a report whose decoded text carries C0, DEL or C1 controls.
// oxlint-disable-next-line no-control-regex
const CONTROLS = /[\u0000-\u001f\u007f-\u009f]+/g

function shortCwd(cwd: string, home: string, max: number): string {
  const shown = home !== '' && cwd.startsWith(home) ? `~${cwd.slice(home.length)}` : cwd
  return shown.length <= max ? shown : `…${shown.slice(-(max - 1))}`
}

/** `<marker> <name> · <model> · <cwd>`, empty parts left out, a long name cut at 28. */
function composeTitle(marker: string, name: string, model: string, cwd: string): string {
  const trimmed = name.trim()
  const short = trimmed.length > 28 ? `${trimmed.slice(0, 27)}…` : trimmed
  const parts = [short, model, cwd].filter(Boolean)
  return parts.length > 0 ? `${marker} ${parts.join(' · ')}` : marker
}

export function titleSequence(state: ReportState, launch: Launch): string {
  const end = launch.kitty ? '\x1b\\' : '\x07'
  const osc = (code: number, text: string): string => `\x1b]${code};${text.replace(CONTROLS, '')}${end}`
  const model = state.model?.replace(/^.*\//, '') ?? ''
  if (model === '') return osc(0, 'Hermes')
  const marker = state.prompt !== null ? '⚠' : state.busy ? '⏳' : '✓'
  const name = state.title ?? ''
  const tab = composeTitle(marker, name, '', '')
  const window = composeTitle(marker, name, model, shortCwd(state.cwd, launch.userHome, 24))
  return osc(1, tab) + osc(2, window)
}

function blocked(state: ReportState): { kind: 'permission' | 'question' | 'auth'; msg: string } | null {
  const prompt = state.prompt
  if (prompt === null) return null
  if (prompt.kind === 'approval') return { kind: 'permission', msg: prompt.detail }
  if (prompt.kind === 'clarify')
    return { kind: 'question', msg: prompt.questions[state.question]?.question ?? '' }
  return { kind: 'auth', msg: '' }
}

/** One line, controls and runs of space as one space, cut at the byte limit (a code point the cut split dropped). */
function oneLine(text: string): string {
  const line = text.replace(CONTROLS, ' ').split(/\s+/).filter(Boolean).join(' ')
  const bytes = Buffer.from(line, 'utf8').subarray(0, LIMIT_BYTES)
  return new TextDecoder('utf-8', { fatal: false }).decode(bytes).replace(/�$/, '')
}

/** A record's `message` field: left out when there is nothing to say. */
function message(msg: string | undefined): { readonly message?: string } {
  const line = oneLine(msg ?? '')
  return line === '' ? {} : { message: line }
}

/** The program status record for `state` (main's deriveProgramStatus). */
export function programStatus(state: ReportState): ProgramStatus {
  const why = blocked(state)
  if (why !== null) return { state: 'blocked', app: 'hermes', kind: why.kind, ...message(why.msg) }
  if (state.busy) return { state: 'working', app: 'hermes' }
  if (state.outcome === null) return { state: 'idle', app: 'hermes' }
  return { state: state.outcome.state, app: 'hermes', ...message(state.outcome.msg) }
}

/** What the terminal UI reports for the conversation on screen: `asked` says which clarify question is shown, `stored`
 * whether the backend has stored it, `model` the one a send would use when the session names none yet. */
export function sessionReport(
  session: SessionState,
  at: {
    readonly cwd: string
    readonly model: string | null
    readonly stored: boolean
    readonly asked: (prompt: Prompt) => { readonly question: number }
  },
): ReportState {
  const prompt = session.prompts[0] ?? null
  const turn = session.turn
  const ended = turn.kind === 'idle' ? turn.finished : null
  return {
    model: session.info?.model || at.model,
    title: session.info?.title ?? null,
    cwd: at.cwd,
    prompt,
    question: prompt?.kind === 'clarify' ? at.asked(prompt).question : 0,
    busy: turn.kind === 'running',
    // A turn the person stopped reports idle (the protocol's rule for user interrupts); one that failed or went
    // with the backend reports error, with its words.
    outcome:
      ended === null
        ? null
        : ended.outcome === 'interrupted'
          ? { state: 'idle' }
          : ended.outcome === 'failed' || ended.outcome === 'lost'
            ? ended.error === null || ended.error.trim() === ''
              ? { state: 'error' }
              : { state: 'error', msg: ended.error }
            : { state: 'done' },
    stored: at.stored ? session.id : null,
  }
}

function signed(body: string, token: string): string | null {
  const mac = createHash('sha256').update(`${body}:${token}`, 'ascii').digest('hex')
  const sequence = `\x1b]7577;${body}:mac=${mac}\x1b\\`
  return Buffer.byteLength(sequence, 'utf8') <= LIMIT_BYTES ? sequence : null
}

/** The resume record for `session` (or the bare launch), or null when there is nothing to report. */
export function resumeSequence(launch: Launch, session: string | null, now: number): string | null {
  const report = launch.resumeReport
  if (report === null || (session === null && report.sessionOnly)) return null
  const argv = session === null ? [...report.prefix] : [...report.prefix, '--resume', session]
  if (argv.length > 64 || argv.some(arg => arg.replace(CONTROLS, '') !== arg)) return null
  const encoded = argv.map(arg => Buffer.from(arg, 'utf8').toString('base64')).join(',')
  return signed(`pid=${report.ownerPid}:time=${Math.floor(now / 1000)}:argv=${encoded}`, report.token)
}

function resumeClear(launch: Launch, now: number): string | null {
  const report = launch.resumeReport
  if (report === null) return null
  return signed(`pid=${report.ownerPid}:time=${Math.floor(now / 1000)}:clear=1`, report.token)
}

export class Reports {
  /** Null until the first config read: an opted-out user never sees a report at start. */
  config: ReportConfig | null = null
  private title = ''
  private status = ''
  private pendingStatus = ''
  private statusReported = false
  private resumeKey = ''
  private resumeReported = false
  private statusTimer: ReturnType<typeof setTimeout> | null = null
  private resumeTimer: ReturnType<typeof setTimeout> | null = null
  private promptShown: string | null = null

  constructor(
    private readonly launch: Launch,
    private readonly sink: ReportSink,
  ) {}

  update(state: ReportState): void {
    const title = titleSequence(state, this.launch)
    if (title !== this.title) {
      this.title = title
      this.sink.write(title)
    }
    const promptId = state.prompt?.id ?? null
    if (promptId !== null && promptId !== this.promptShown && this.config?.bellOnPrompt === true)
      this.sink.write('\x07')
    this.promptShown = promptId
    if (this.config === null) return
    this.scheduleStatus(state)
    this.scheduleResume(state)
  }

  /** A turn ended; the bell rings for one that completed, when configured. */
  turnEnded(completed: boolean): void {
    if (completed && this.config?.bellOnComplete === true) this.sink.write('\x07')
  }

  /** Back in the foreground after a stop: another program may have replaced the records meanwhile, so the next
   * update reports them afresh (main's SIGCONT rule). */
  again(): void {
    this.title = ''
    this.status = ''
    this.pendingStatus = ''
    this.resumeKey = ''
    this.resumeReported = false
  }

  /** At exit: the status record always goes; the resume record only when the user quit. */
  close(userQuit: boolean): void {
    if (this.statusTimer !== null) clearTimeout(this.statusTimer)
    if (this.resumeTimer !== null) clearTimeout(this.resumeTimer)
    if (this.statusReported) this.sink.status({ state: 'clear' })
    if (userQuit && this.resumeReported) {
      const clear = resumeClear(this.launch, Date.now())
      if (clear !== null) this.sink.write(clear)
    }
    this.statusReported = false
    this.resumeReported = false
  }

  private scheduleStatus(state: ReportState): void {
    if (this.config?.programStatus !== true) return
    const record = programStatus(state)
    const key = JSON.stringify(record)
    // Paints come often: only a change of state restarts the wait.
    if (key === this.pendingStatus) return
    this.pendingStatus = key
    if (this.statusTimer !== null) clearTimeout(this.statusTimer)
    // A turn drops `busy` for a moment between send and start: a report must outlive that.
    this.statusTimer = setTimeout(() => {
      this.statusTimer = null
      if (key === this.status) return
      this.status = key
      this.sink.status(record)
      this.statusReported = true
    }, STATUS_SETTLE_MS)
  }

  private scheduleResume(state: ReportState): void {
    if (this.launch.dashboard) return
    if (this.config?.programResume !== true) {
      if (this.resumeReported) {
        const clear = resumeClear(this.launch, Date.now())
        if (clear !== null) this.sink.write(clear)
        this.resumeReported = false
      }
      this.resumeKey = ''
      return
    }
    const key = state.stored ?? ''
    if (key === this.resumeKey && (this.resumeReported || this.resumeTimer !== null)) return
    if (this.resumeTimer !== null) clearTimeout(this.resumeTimer)
    this.resumeTimer = setTimeout(() => {
      this.resumeTimer = null
      const sequence = resumeSequence(this.launch, state.stored, Date.now())
      this.resumeKey = key
      if (sequence === null) return
      this.sink.write(sequence)
      this.resumeReported = true
    }, RESUME_SETTLE_MS)
  }
}
