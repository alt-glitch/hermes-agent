/** The job selector is per open panel. Keep the order stable while tasks
 * finish so a stop keystroke always addresses the job under the cursor. */
import type { Activity, Child, Process, ProcId, SessionId } from '@hermes/wire'
import type { Line } from '../text/styled'
import type { Theme } from '../view/theme'
import { childRows, summary } from '../views/delegation'
import { processPanel } from '../views/process'

export class WorkPanel {
  private ids: ProcId[] = []
  private process = 0
  private agent = 0

  constructor(public tab: 'processes' | 'agents') {}

  private ordered(value: Activity): Process[] {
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
    return rows
  }

  move(value: Activity, step: number): void {
    const offset = (i: number, n: number) => (i + n + step) % Math.max(1, n)
    if (this.tab === 'processes') this.process = offset(this.process, value.processes.length)
    else
      this.agent = offset(
        this.agent,
        value.delegations.reduce((n, d) => n + d.children.length, 0),
      )
  }

  running(value: Activity): ProcId | null {
    const job = value.processes.find(p => p.id === this.ids[this.process])
    return job?.state.kind === 'running' ? job.id : null
  }

  child(value: Activity): SessionId | null {
    const child = value.delegations.flatMap(d => d.children)[this.agent]
    return child?.session ?? null
  }

  panel(value: Activity, width: number, height: number, theme: Theme): Line[] {
    const now = Date.now() / 1000
    if (this.tab === 'processes') {
      const jobs = this.ordered(value)
      this.process = Math.min(this.process, Math.max(0, jobs.length - 1))
      return processPanel(jobs, this.process, now, theme, width, height)
    }

    const children = value.delegations.flatMap(d => d.children)
    this.agent = Math.min(this.agent, Math.max(0, children.length - 1))
    const selected: Child | undefined = children[this.agent]
    const head: Line = [
      { text: ' Agents ', style: { fg: theme.label, bold: true } },
      { text: ' ↑↓ select · enter open chat · tab jobs · esc close', style: { fg: theme.muted } },
    ]
    const rows: Line[] = []
    let focus = 0
    let index = 0
    for (const tree of value.delegations) {
      if (index > this.agent + height) break
      if (index + tree.children.length < this.agent - height) {
        index += tree.children.length
        continue
      }
      rows.push([{ text: '  ' + summary(tree), style: { fg: theme.muted } }])
      for (const child of tree.children) {
        index++
        if (child === selected) focus = rows.length
        rows.push(
          ...childRows(child, '  ', child === tree.children.at(-1), {
            now,
            theme,
            width,
            ...(selected ? { selected } : {}),
          }),
        )
      }
    }
    if (!rows.length) rows.push([{ text: '  No delegated work', style: { fg: theme.muted } }])
    const start = Math.max(0, focus - Math.floor(height / 2))
    return [head, ...rows.slice(start, start + Math.max(0, height - 1))]
  }
}
