/**
 * What the UI tells the terminal besides the screen (INVENTORY.md §12), each derived from the
 * app's state after a paint:
 * - the title: OSC 1 (tab) `<marker> <title>` and OSC 2 (window) `<marker> <title> · <model> ·
 *   <cwd>`, marker `⚠` a question waits, `⏳` busy, `✓` idle; `Hermes` until the model is known;
 * - OSC 7501 program status (`display.program_status`): idle, working, blocked (with why), done,
 *   error; written 150 ms after it settles, cleared at exit;
 * - OSC 7577 program resume (`display.program_resume`): the command that brings this session back,
 *   once the session is stored, signed with the pane's token; cleared only when the user quits;
 * - the bell when a turn completes or a question opens, when configured.
 */

import { createHash } from 'node:crypto'
import type { Prompt } from '@hermes/wire'
import type { Launch } from '../launch'

export type ProgramState = 'idle' | 'working' | 'blocked' | 'done' | 'error'

/** How the last turn ended, until the next one starts. */
export type Outcome = { readonly state: 'done' | 'error' | 'idle'; readonly msg?: string } | null

export interface ReportState {
  readonly model: string | null
  readonly title: string | null
  readonly cwd: string
  readonly prompt: Prompt | null
  /** The open clarify's questions answered so far (main names the first unanswered one). */
  readonly answered: ReadonlySet<string>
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

const STATUS_SETTLE_MS = 150
const RESUME_SETTLE_MS = 50
const LIMIT_BYTES = 2048
// The specs discard a report whose decoded text carries C0, DEL or C1 controls.
// oxlint-disable-next-line no-control-regex
const CONTROLS = /[\u0000-\u001f\u007f-\u009f]+/g
const STATUS_CLEAR = '\x1b]7501;state=clear\x1b\\'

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

function blocked(state: ReportState): { kind: string; msg: string } | null {
  const prompt = state.prompt
  if (prompt === null) return null
  if (prompt.kind === 'approval') return { kind: 'permission', msg: prompt.detail }
  if (prompt.kind === 'clarify')
    return { kind: 'question', msg: prompt.questions.find(q => !state.answered.has(q.id))?.question ?? '' }
  return { kind: 'auth', msg: '' }
}

export function statusSequence(state: ReportState): string {
  const why = blocked(state)
  const derived: { state: ProgramState; kind?: string; msg?: string } =
    why !== null
      ? { state: 'blocked', kind: why.kind, msg: why.msg }
      : state.busy
        ? { state: 'working' }
        : state.outcome === null
          ? { state: 'idle' }
          : {
              state: state.outcome.state,
              ...(state.outcome.msg === undefined ? {} : { msg: state.outcome.msg }),
            }
  const pairs = [`state=${derived.state}`, 'app=hermes']
  if (derived.state === 'blocked' && derived.kind !== undefined) pairs.push(`kind=${derived.kind}`)
  const line = (derived.msg ?? '').replace(CONTROLS, ' ').split(/\s+/).filter(Boolean).join(' ')
  if (line !== '') {
    // Cut at the byte limit, dropping a code point the cut split.
    const bytes = Buffer.from(line, 'utf8').subarray(0, LIMIT_BYTES)
    const whole = new TextDecoder('utf-8', { fatal: false }).decode(bytes).replace(/�$/, '')
    pairs.push(`msg=${Buffer.from(whole, 'utf8').toString('base64')}`)
  }
  return `\x1b]7501;${pairs.join(':')}\x1b\\`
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
    private readonly write: (bytes: string) => void,
  ) {}

  update(state: ReportState): void {
    const title = titleSequence(state, this.launch)
    if (title !== this.title) {
      this.title = title
      this.write(title)
    }
    const promptId = state.prompt?.id ?? null
    if (promptId !== null && promptId !== this.promptShown && this.config?.bellOnPrompt === true)
      this.write('\x07')
    this.promptShown = promptId
    if (this.config === null) return
    this.scheduleStatus(state)
    this.scheduleResume(state)
  }

  /** A turn ended; the bell rings for one that completed, when configured. */
  turnEnded(completed: boolean): void {
    if (completed && this.config?.bellOnComplete === true) this.write('\x07')
  }

  /** At exit: the status record always goes; the resume record only when the user quit. */
  close(userQuit: boolean): void {
    if (this.statusTimer !== null) clearTimeout(this.statusTimer)
    if (this.resumeTimer !== null) clearTimeout(this.resumeTimer)
    if (this.statusReported) this.write(STATUS_CLEAR)
    if (userQuit && this.resumeReported) {
      const clear = resumeClear(this.launch, Date.now())
      if (clear !== null) this.write(clear)
    }
    this.statusReported = false
    this.resumeReported = false
  }

  private scheduleStatus(state: ReportState): void {
    if (this.config?.programStatus !== true) return
    const sequence = statusSequence(state)
    // Paints come every 100 ms: only a change of state restarts the wait.
    if (sequence === this.pendingStatus) return
    this.pendingStatus = sequence
    if (this.statusTimer !== null) clearTimeout(this.statusTimer)
    // A turn drops `busy` for a moment between send and start: a report must outlive that.
    this.statusTimer = setTimeout(() => {
      this.statusTimer = null
      if (sequence === this.status) return
      this.status = sequence
      this.write(sequence)
      this.statusReported = true
    }, STATUS_SETTLE_MS)
  }

  private scheduleResume(state: ReportState): void {
    if (this.launch.dashboard) return
    if (this.config?.programResume !== true) {
      if (this.resumeReported) {
        const clear = resumeClear(this.launch, Date.now())
        if (clear !== null) this.write(clear)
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
      this.write(sequence)
      this.resumeReported = true
    }, RESUME_SETTLE_MS)
  }
}
