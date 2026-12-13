/** The job selector is per open panel. Keep the order stable while tasks
 * finish so a stop keystroke always addresses the job under the cursor. */
import type {
  Activity,
  Child,
  ChildAction,
  SessionActivity,
  WireClient,
  Process,
  ProcId,
  SessionId,
} from '@hermes/wire'
import { Draft } from '../model/composer'
import type { Key } from './key'
import type { Line } from '../text/styled'
import type { Theme } from '../view/theme'
import { childRows, Forest, summary, type Walked } from '../views/delegation'
import { processPanel } from '../views/process'

interface Worker {
  readonly delegation: string
  readonly child: Child
}

type Action =
  | { kind: 'close' }
  | { kind: 'open'; session: SessionId }
  | { kind: 'stop'; process: ProcId }
  | { kind: 'control'; target: Worker; action: ChildAction }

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

  get editor(): Draft | undefined {
    return this.steering?.draft
  }

  constructor(public tab: 'processes' | 'agents') {}

  private ordered(value: Activity): Process[] {
    if (this.processes === value.processes) return this.jobs
    const jobs = new Map(value.processes.map(p => [p.id, p]))
    const prior: Process[] = []
    for (const id of this.ids) {
      const p = jobs.get(id)
      if (p !== undefined) prior.push(p)
      jobs.delete(id)
    }
    const added = [...jobs.values()].toSorted(
      (a, b) =>
        Number(b.state.kind === 'running') - Number(a.state.kind === 'running') ||
        b.started_at - a.started_at,
    )
    const rows = [...prior, ...added]
    this.ids = rows.map(p => p.id)
    this.jobs = rows
    this.processes = value.processes
    return rows
  }

  move(value: Activity, step: number): void {
    const offset = (i: number, n: number) => (i + n + step) % Math.max(1, n)
    if (this.tab === 'processes') this.process = offset(this.process, value.processes.length)
    else this.agent = offset(this.agent, this.tree(value).length)
  }

  running(value: Activity): ProcId | null {
    const job = value.processes.find(p => p.id === this.ids[this.process])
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
    if (escape) return { kind: 'close' }
    if (k.name === 'tab') this.tab = this.tab === 'agents' ? 'processes' : 'agents'
    else if (k.name === 'up' || k.name === 'down') {
      this.move(value, k.name === 'up' ? -1 : 1)
      this.selected = undefined
    } else if (this.tab === 'processes' && k.text === 'k') {
      const process = this.running(value)
      if (process) return { kind: 'stop', process }
    } else if (this.tab === 'agents' && this.selected) {
      const target = this.selected
      const { state, session } = target.child
      if (enter && session) return { kind: 'open', session }
      if (k.text === 's' && state.kind === 'running') this.steering = { target, draft: new Draft() }
      if (k.text === 'k' && (state.kind === 'running' || state.kind === 'queued'))
        return { kind: 'control', target, action: { kind: 'stop' } }
    }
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

  async send(
    work: SessionActivity,
    client: WireClient,
    { target, action }: Extract<Action, { kind: 'control' }>,
  ): Promise<void> {
    const accepted = await work.control(client, target.delegation, target.child.subagent, action)
    this.notice = !accepted
      ? 'Worker declined the request'
      : action.kind === 'stop'
        ? 'Stop requested'
        : 'Steer queued'
  }

  panel(value: Activity, width: number, height: number, theme: Theme): Line[] {
    const now = Date.now() / 1000
    if (this.tab === 'processes') {
      const jobs = this.ordered(value)
      this.process = Math.min(this.process, Math.max(0, jobs.length - 1))
      return processPanel(jobs, this.process, now, theme, width, height)
    }

    this.tree(value)
    this.selected = this.workers[this.agent]
    const selected = this.selected?.child
    const actions =
      selected?.state.kind === 'running'
        ? 's steer · k stop · '
        : selected?.state.kind === 'queued'
          ? 'k stop · '
          : ''
    const hint = this.steering
      ? 'Steer worker · enter send · esc cancel'
      : this.notice || actions + '↑↓ select · enter open chat · tab jobs · esc close'
    const head: Line = [
      { text: ' Agents ', style: { fg: theme.label, bold: true } },
      { text: hint, style: { fg: theme.muted } },
    ]
    const rows: Line[] = []
    let focus = 0
    for (const row of this.walked) {
      const indent = '  ' + '   '.repeat(row.depth)
      if (row.kind === 'tree') {
        // A child's single delegation needs no heading: its one child sits under the child that made it.
        if (row.depth === 0 || row.tree.children.length > 1)
          rows.push([{ text: indent + summary(row.tree), style: { fg: theme.muted } }])
        continue
      }
      if (row.child === selected) focus = rows.length
      rows.push(
        ...childRows(row.child, indent, row.last, {
          now,
          theme,
          width,
          ...(selected ? { selected } : {}),
        }),
      )
    }
    if (!rows.length) rows.push([{ text: '  No delegated work', style: { fg: theme.muted } }])
    const start = Math.max(0, focus - Math.floor(height / 2))
    return [head, ...rows.slice(start, start + Math.max(0, height - 1))]
  }
}
