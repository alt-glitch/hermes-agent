/**
 * The work panel's state (Ctrl+B, `/ps`, `/agents`): which tab, which row is selected, a steering
 * draft, what was asked to stop. Keys come in and actions go out; `view` hands the Solid panel
 * (`ui/work-panel.tsx`) what to draw. The order of rows already shown never changes while the panel
 * is open, so a stop keystroke always addresses the row under the cursor.
 */
import type {
  Activity,
  Child,
  ChildAction,
  ChildTokens,
  SessionActivity,
  WireClient,
  Process,
  ProcId,
  SessionId,
} from '@hermes/wire'
import { Draft } from '../model/composer'
import type { Key } from './key'
import { Forest, type Walked } from '../views/delegation'

const ended = (p: Process): number => (p.state.kind === 'running' ? Infinity : p.state.at)

const live = (c: Child): boolean => c.state.kind === 'running' || c.state.kind === 'queued'

export interface Worker {
  readonly delegation: string
  readonly child: Child
}

type Action =
  | { kind: 'close' }
  | { kind: 'open'; session: SessionId }
  | { kind: 'stop'; process: ProcId }
  | { kind: 'control'; target: Worker; action: ChildAction }
  /** `X`: the selected child and every live child below it, deepest first. */
  | { kind: 'subtree'; targets: readonly Worker[] }

export type Tab = 'processes' | 'agents'

/** What the panel draws: a function of the activity value and the panel's own state. */
export interface WorkView {
  readonly tab: Tab
  readonly processes: readonly Process[]
  /** Index into `processes` of the selected row (0 when there are none). */
  readonly process: number
  /** Depth first: each tree's head, then its children, each followed by the trees that child made. */
  readonly walked: readonly Walked[]
  readonly selected: Worker | undefined
  /** How many live children sit below the selected one (main's overlay detail: its subtree). */
  readonly below: number
  /** The selected child's own tokens with those of every agent below it (`Child.tokens`, core R4); null when it
   * has none below. */
  readonly subtree: { readonly agents: number; readonly tokens: ChildTokens } | null
  /** Processes and agents a stop was asked for and that still run (`■ stopping…`). */
  readonly stopping: ReadonlySet<string>
  /** The steering draft while one is open. */
  readonly steering: Draft | null
  /** The answer to the last request (`Stop requested`), until the next key. */
  readonly notice: string
  /** The output pane takes the whole panel (Enter on a process). */
  readonly fullOutput: boolean
  /** Lines scrolled back from the newest output line (PgUp/PgDn). */
  readonly outputBack: number
}

export class WorkPanel {
  private ids: ProcId[] = []
  private processes: Activity['processes'] | undefined
  private jobs: Process[] = []
  private delegations: Activity['delegations'] | undefined
  private walked: Walked[] = []
  private workers: Worker[] = []
  private process = 0
  private agent = 0
  private selected: Worker | undefined
  private steering: { target: Worker; draft: Draft } | null = null
  private notice = ''
  private readonly stopping = new Set<string>()
  private fullOutput = false
  private outputBack = 0

  get editor(): Draft | undefined {
    return this.steering?.draft
  }

  constructor(public tab: Tab) {}

  private ordered(value: Activity): Process[] {
    if (this.processes === value.processes) return this.jobs
    const jobs = new Map(value.processes.map(p => [p.id, p]))
    const prior: Process[] = []
    for (const id of this.ids) {
      const p = jobs.get(id)
      if (p !== undefined) prior.push(p)
      jobs.delete(id)
    }
    // Running first, newest first; then settled, the latest to end first.
    const added = [...jobs.values()].toSorted(
      (a, b) =>
        Number(b.state.kind === 'running') - Number(a.state.kind === 'running') ||
        ended(b) - ended(a) ||
        b.started_at - a.started_at,
    )
    const rows = [...prior, ...added]
    this.ids = rows.map(p => p.id)
    this.jobs = rows
    this.processes = value.processes
    for (const p of rows) if (p.state.kind !== 'running') this.stopping.delete(p.id)
    return rows
  }

  move(value: Activity, step: number): void {
    const offset = (i: number, n: number) => (i + n + step) % Math.max(1, n)
    if (this.tab === 'processes') {
      this.process = offset(this.process, this.ordered(value).length)
      this.outputBack = 0
    } else this.agent = offset(this.agent, this.tree(value).length)
  }

  running(value: Activity): ProcId | null {
    const job = this.ordered(value)[this.process]
    return job?.state.kind === 'running' ? job.id : null
  }

  key(value: Activity, k: Key): Action | undefined {
    const escape = k.name === 'escape' || (k.ctrl && k.name === 'c')
    const enter = k.name === 'enter' || k.name === 'return'
    if (k.ctrl && k.name === 'b') return { kind: 'close' }
    this.notice = ''
    if (this.steering) {
      const { target, draft } = this.steering
      if (escape) this.steering = null
      else if (enter && draft.text().trim()) {
        this.steering = null
        return { kind: 'control', target, action: { kind: 'steer', message: draft.text().trim() } }
      } else if (k.name === 'backspace') draft.backspace()
      else if (k.name === 'delete') draft.deleteForward()
      else if (k.name === 'left') draft.left()
      else if (k.name === 'right') draft.right()
      else if (k.name === 'home') draft.home()
      else if (k.name === 'end') draft.end()
      else if (!enter && k.text && !k.ctrl && !k.alt) draft.insert(k.text)
      return
    }
    if (escape) {
      if (!this.fullOutput) return { kind: 'close' }
      this.fullOutput = false
      return
    }
    // main's agents overlay: j/k move and x/X stop (agentsOverlay.tsx); `k` never stops anything.
    const up = k.name === 'up' || k.text === 'k' || (k.ctrl && k.name === 'p')
    const down = k.name === 'down' || k.text === 'j' || (k.ctrl && k.name === 'n')
    if (k.name === 'tab') {
      this.tab = this.tab === 'agents' ? 'processes' : 'agents'
      this.fullOutput = false
    } else if (up || down) {
      this.move(value, up ? -1 : 1)
      this.selected = undefined
    } else if (this.tab === 'processes') return this.processKey(value, k, enter)
    else if (this.selected) {
      this.tree(value)
      const target = this.selected
      const { state, session } = target.child
      if (enter && session) return { kind: 'open', session }
      if (k.text === 's' && state.kind === 'running') this.steering = { target, draft: new Draft() }
      if (k.text === 'x' && live(target.child)) {
        this.stopping.add(target.child.subagent)
        return { kind: 'control', target, action: { kind: 'stop' } }
      }
      if (k.text === 'X') {
        const targets = this.below(value, target).filter(w => live(w.child))
        for (const t of targets) this.stopping.add(t.child.subagent)
        if (targets.length > 0) return { kind: 'subtree', targets }
      }
    }
    return undefined
  }

  private processKey(value: Activity, k: Key, enter: boolean): Action | undefined {
    if (k.text === 'x') {
      const process = this.running(value)
      if (process === null) return undefined
      this.stopping.add(process)
      return { kind: 'stop', process }
    }
    if (enter && this.ordered(value).length > 0) this.fullOutput = !this.fullOutput
    else if (k.name === 'pageup') this.outputBack += 10
    else if (k.name === 'pagedown') this.outputBack = Math.max(0, this.outputBack - 10)
    return undefined
  }

  /** The workers in the order the panel draws them: depth first, a child's own delegations under it. */
  private tree(value: Activity): Worker[] {
    if (this.delegations === value.delegations) return this.workers
    this.delegations = value.delegations
    this.walked = new Forest(value.delegations).walk()
    this.workers = this.walked.flatMap(row =>
      row.kind === 'child' ? [{ delegation: row.tree.id, child: row.child }] : [],
    )
    for (const w of this.workers) if (!live(w.child)) this.stopping.delete(w.child.subagent)
    // Replayed history and a child's new delegation insert workers ahead of the cursor: keep the one selected.
    const prior = this.selected
    const at = prior
      ? this.workers.findIndex(
          w => w.delegation === prior.delegation && w.child.subagent === prior.child.subagent,
        )
      : -1
    this.agent = at >= 0 ? at : Math.min(this.agent, Math.max(0, this.workers.length - 1))
    return this.workers
  }

  /** `w` and every worker under it, deepest first (a parent stopped last cannot respawn what was stopped). */
  private below(value: Activity, w: Worker): Worker[] {
    const forest = new Forest(value.delegations)
    const visit = (worker: Worker, seen: ReadonlySet<string>): Worker[] => {
      const under = forest
        .sub(worker.child.session)
        .filter(d => !seen.has(d.id))
        .flatMap(d =>
          d.children.flatMap(child => visit({ delegation: d.id, child }, new Set([...seen, d.id]))),
        )
      return [...under, worker]
    }
    return visit(w, new Set([w.delegation]))
  }

  async stopAll(work: SessionActivity, client: WireClient, targets: readonly Worker[]): Promise<void> {
    const answers = await Promise.all(
      targets.map(t => work.control(client, t.delegation, t.child.subagent, { kind: 'stop' })),
    )
    const declined = answers.filter(a => !a).length
    if (declined > 0) for (const t of targets) this.stopping.delete(t.child.subagent)
    this.notice =
      declined === 0
        ? `Stop requested for ${targets.length} agent${targets.length === 1 ? '' : 's'}`
        : `${declined} of ${targets.length} declined the stop`
  }

  async send(
    work: SessionActivity,
    client: WireClient,
    { target, action }: Extract<Action, { kind: 'control' }>,
  ): Promise<void> {
    const accepted = await work.control(client, target.delegation, target.child.subagent, action)
    if (!accepted) this.stopping.delete(target.child.subagent)
    this.notice = !accepted
      ? 'The agent declined the request'
      : action.kind === 'stop'
        ? 'Stop requested'
        : 'Steer queued'
  }

  view(value: Activity): WorkView {
    const processes = this.ordered(value)
    this.process = Math.min(this.process, Math.max(0, processes.length - 1))
    this.tree(value)
    this.selected = this.workers[this.agent]
    const selected = this.selected
    const under = selected ? this.below(value, selected) : []
    return {
      tab: this.tab,
      processes,
      process: this.process,
      walked: this.walked,
      selected,
      below: under.filter(w => w !== selected && live(w.child)).length,
      subtree:
        under.length > 1
          ? { agents: under.length - 1, tokens: summed(under.map(w => w.child.tokens)) }
          : null,
      stopping: this.stopping,
      steering: this.steering?.draft ?? null,
      notice: this.notice,
      fullOutput: this.fullOutput,
      outputBack: this.outputBack,
    }
  }
}

/** Tokens over a subtree: each child's own calls added (core R4: a child's value counts only its own). */
function summed(all: readonly ChildTokens[]): ChildTokens {
  return all.reduce(
    (a, b) => ({
      input: a.input + b.input,
      output: a.output + b.output,
      cache_read: a.cache_read + b.cache_read,
      reasoning: a.reasoning + b.reasoning,
      calls: a.calls + b.calls,
    }),
    { input: 0, output: 0, cache_read: 0, reasoning: 0, calls: 0 },
  )
}
