/** Background work belongs to a conversation and can outlive any one turn.
 * Follow its stream before listing. Each reset starts a new snapshot. Events
 * received during a read win over the same id in a late list response. */
import type { WireClient } from './client'
import type { ChildAction, Delegation, Event, OutputChunk, Process, ProcId, SessionId } from './contract'
import { newRequestId } from './ids'

export interface Activity {
  readonly processes: readonly Process[]
  readonly delegations: readonly Delegation[]
}

const oldest = (a: Process | Delegation, b: Process | Delegation): number => a.started_at - b.started_at

/** As much of a process's newest output as its value's `tail` holds (the server's `TAIL_CHARS`). */
const TAIL_CHARS = 2000

/** What arrived live for one process: its newest characters (code points, as the server counts) and where they end. */
interface Live {
  readonly next: number
  readonly text: string
}

/**
 * *held* with *chunk* placed by its offset: a repeat adds nothing, a chunk past what is held (some was missed)
 * starts the tail again from it, the newest `TAIL_CHARS` are kept.
 */
function placed(held: Live, chunk: OutputChunk): Live {
  if (chunk.next <= held.next) return held
  const fresh = [...chunk.text]
  const text = chunk.offset > held.next ? fresh : [...held.text, ...fresh.slice(held.next - chunk.offset)]
  return { next: chunk.next, text: text.slice(-TAIL_CHARS).join('') }
}

export class SessionActivity {
  private jobs = new Map<ProcId, Process>()
  private trees = new Map<string, Delegation>()
  /** Live output (`process.output`) newer than the last value of its process. */
  private live = new Map<ProcId, Live>()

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
    if (event.kind === 'process.changed') this.jobs.set(event.process.id, this.withLive(event.process))
    else if (event.kind === 'process.output') {
      const chunk = event.chunk
      const value = this.jobs.get(chunk.process)
      const held = this.live.get(chunk.process) ?? {
        next: value?.output.seen ?? chunk.offset,
        text: value?.output.tail ?? '',
      }
      this.live.set(chunk.process, placed(held, chunk))
      if (value === undefined) return
      this.jobs.set(chunk.process, this.withLive(value))
    } else if (event.kind === 'delegation.changed') this.trees.set(event.delegation.id, event.delegation)
    else return
    this.publish()
  }

  /**
   * *process* with the output that arrived live since its value was made: a running process's value changes only
   * with its state, so its `tail` and `seen` would otherwise stand still while it prints (`process.output`).
   */
  private withLive(process: Process): Process {
    const held = this.live.get(process.id)
    if (held === undefined) return process
    if (held.next <= process.output.seen) {
      this.live.delete(process.id)
      return process
    }
    const tail = held.text
    // The server holds what it printed since too; `tail_cut` is what is held before the tail.
    const kept = process.output.kept + (held.next - process.output.seen)
    const cut = Math.max(0, kept - [...tail].length)
    return { ...process, output: { ...process.output, seen: held.next, kept, tail, tail_cut: cut } }
  }

  async reset(client: WireClient): Promise<void> {
    const session = this.session
    const jobs = new Map<ProcId, Process>()
    const trees = new Map<string, Delegation>()
    this.jobs = jobs
    this.trees = trees
    this.live = new Map()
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
