/** Background work belongs to a conversation and can outlive any one turn.
 * Follow its stream before listing. Each reset starts a new snapshot. Events
 * received during a read win over the same id in a late list response. */
import type { WireClient } from './client'
import type { ChildAction, Delegation, Event, Process, ProcId, SessionId } from './contract'
import { newRequestId } from './ids'

export interface Activity {
  readonly processes: readonly Process[]
  readonly delegations: readonly Delegation[]
}

const oldest = (a: Process | Delegation, b: Process | Delegation): number => a.started_at - b.started_at

export class SessionActivity {
  private jobs = new Map<ProcId, Process>()
  private trees = new Map<string, Delegation>()

  constructor(
    private readonly session: SessionId,
    private readonly changed: (value: Activity) => void,
  ) {}

  private publish(): void {
    this.changed({
      processes: [...this.jobs.values()].toSorted(oldest),
      delegations: [...this.trees.values()].toSorted(oldest),
    })
  }

  receive(event: Event): void {
    if (event.kind === 'process.changed') this.jobs.set(event.process.id, event.process)
    else if (event.kind === 'delegation.changed') this.trees.set(event.delegation.id, event.delegation)
    else return
    this.publish()
  }

  async reset(client: WireClient): Promise<void> {
    const session = this.session
    const jobs = new Map<ProcId, Process>()
    const trees = new Map<string, Delegation>()
    this.jobs = jobs
    this.trees = trees
    this.publish()
    const [processes, delegations] = await Promise.allSettled([
      client.call('processes.list', { session }),
      client.call('delegations.list', { session }),
    ])
    if (jobs !== this.jobs) return
    if (processes.status === 'fulfilled') {
      for (const p of processes.value.processes) if (!jobs.has(p.id)) jobs.set(p.id, p)
    }
    if (delegations.status === 'fulfilled') {
      for (const d of delegations.value.delegations) if (!trees.has(d.id)) trees.set(d.id, d)
    }
    this.publish()
    if (processes.status === 'rejected') throw processes.reason
    if (delegations.status === 'rejected') throw delegations.reason
  }

  async control(
    client: WireClient,
    delegation: string,
    subagent: string,
    action: ChildAction,
    request = newRequestId(),
  ): Promise<boolean> {
    // The receipt acknowledges the command. Only a stream event can end a child.
    const result = await client.call('delegations.control', {
      session: this.session,
      delegation,
      subagent,
      action,
      request,
    })
    return result.accepted
  }

  async stop(client: WireClient, process: ProcId): Promise<void> {
    const jobs = this.jobs
    const result = await client.call('processes.stop', { session: this.session, process })
    if (jobs === this.jobs && jobs.get(process)?.state.kind === 'running') {
      jobs.set(process, result)
      this.publish()
    }
  }
}
