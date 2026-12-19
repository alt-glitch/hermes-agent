/**
 * Bot Mode's relay between machines (main's plugins/hermes-bots/relay.ts): the desktop holds a socket to
 * every saved connection, so it carries a message from an agent on one to an agent on another. Two loops:
 *  - roster (every 60 s): each profile's gateway is told the agents on the OTHER connections
 *    (`bot_relay.roster.sync`), so `message_agent` resolves them and treats one missing from a fresh roster
 *    as offline;
 *  - drain (on `bot_relay.outbox.pending`, 30 s backstop): claim the envelopes a gateway queued
 *    (`bot_relay.outbox.drain`), deliver each on the target profile's own socket (`bot_relay.deliver`) and
 *    post the answer back to the sender (`bot_relay.reply`), where its wait wakes the agent that asked.
 * One relay runs per app, in the main window. The decisions are in `relay-rules.ts`.
 */

import type { RelayAgent, RelayEnvelope, WireClient } from '@hermes/wire'

import {
  agentRows,
  othersOf,
  peerCount,
  routeKey,
  settleFailure,
  settleReceipt,
  targetGone,
  DELIVER_TIMEOUT_MS,
  type RelayConnection,
  type RelayRoute,
  type Settlement,
} from './relay-rules'

/** A socket to one profile's gateway. */
export type RelayClient = Pick<WireClient, 'call'>

/** The sockets the relay uses. A profile of null is the connection's own home profile. */
export interface RelayHost {
  /** The connections that relay now (`relayConnections`). */
  connections(): Promise<readonly RelayConnection[]>
  client(connection: string, profile: string | null): Promise<RelayClient>
  /** Calls `signal` when a route's gateway queues an envelope, and once whenever a route's socket opens. */
  watch(signal: (route: RelayRoute) => void): () => void
}

export interface RelayTimers {
  every(ms: number, run: () => void): () => void
  after(ms: number, run: () => void): () => void
}

const ROSTER_MS = 60_000
/** Backstop only: the push path carries the latency (main #93594, #118856). */
const DRAIN_MS = 30_000
/** A burst of pending signals collapses to one drain (main #93091). */
const PUSH_DEBOUNCE_MS = 250
/** How soon a delivery whose turn is running on the target is asked about again. */
const RECHECK_MS = 2_000

export const realTimers: RelayTimers = {
  every: (ms, run) => {
    const timer = setInterval(run, ms)
    return () => clearInterval(timer)
  },
  after: (ms, run) => {
    const timer = setTimeout(run, ms)
    return () => clearTimeout(timer)
  },
}

const DONE = 'done' as const
const RUNNING = 'running' as const
type Outcome = typeof DONE | typeof RUNNING
const noop = () => {}

interface RosterPass {
  done: Promise<void>
}

interface Claimed {
  readonly sender: RelayRoute
  readonly envelope: RelayEnvelope
}

export class BotRelay {
  readonly #host: RelayHost
  readonly #timers: RelayTimers
  #running = false
  #stops: (() => void)[] = []
  /** The profiles of every relaying connection, from the last roster pass. */
  #routes: readonly RelayRoute[] = []
  /** Last good agent rows per connection: a failed read is never "everyone there went away" (#93091 item 2). */
  readonly #agents = new Map<string, RelayAgent[]>()
  /** The roster pass running now; a stopped one cannot clear a restarted one's (8dc8292883). */
  #rosterPass: RosterPass | null = null
  /** The sole connection whose roster clear went out; null while two or more relay (2cf241210a). */
  #clearedFor: string | null = null
  /** Routes that signaled outbox work since the last drain: only they are drained (#118856). */
  readonly #work = new Set<string>()
  /** The drain running now. */
  #draining: Promise<void> | null = null
  /** A push during a drain would be lost (the gateway signals each envelope once): drain again after. */
  #drainRerun = false
  #pushTimer: (() => void) | null = null
  /** Claimed envelopes per sender route, kept until their answer is posted (e1734e7de6). */
  readonly #claimed = new Map<string, Map<string, Claimed>>()
  /** Envelope ids waiting in or running on a lane. */
  readonly #queued = new Set<string>()
  /** One delivery at a time per target profile; other targets are not held up (1eb771e2ff). */
  readonly #lanes = new Map<string, Promise<void>>()
  /** Pending re-asks of deliveries whose turn runs on the target. */
  readonly #rechecks = new Set<() => void>()

  constructor(host: RelayHost, timers: RelayTimers = realTimers) {
    this.#host = host
    this.#timers = timers
  }

  start(): void {
    if (this.#running) return
    this.#running = true
    this.#clearedFor = null
    this.#stops = [
      this.#timers.every(ROSTER_MS, () => void this.syncRosters()),
      this.#timers.every(DRAIN_MS, () => void this.drain()),
      this.#host.watch(route => {
        this.#work.add(routeKey(route))
        this.#schedule()
      }),
    ]
    void this.syncRosters()
  }

  /** Resolves when no drain and no delivery is running (a debounced drain not yet due is not waited for). */
  async idle(): Promise<void> {
    if (this.#draining === null && this.#lanes.size === 0) return
    await Promise.all([this.#draining, ...this.#lanes.values()])
    return this.idle()
  }

  stop(): void {
    this.#running = false
    this.#rosterPass = null
    this.#drainRerun = false
    this.#work.clear()
    this.#lanes.clear()
    this.#queued.clear()
    for (const cancel of this.#rechecks) cancel()
    this.#rechecks.clear()
    this.#pushTimer?.()
    this.#pushTimer = null
    for (const stop of this.#stops.splice(0)) stop()
  }

  /** Tell every gateway the agents on the other connections (main `syncRelayRosters`); joins a running pass. */
  syncRosters(): Promise<void> {
    if (!this.#running) return Promise.resolve()
    if (this.#rosterPass !== null) return this.#rosterPass.done
    const pass = { done: Promise.resolve() }
    this.#rosterPass = pass
    pass.done = this.#roster(pass)
    return pass.done
  }

  async #roster(pass: RosterPass): Promise<void> {
    const current = () => this.#rosterPass === pass
    try {
      const connections = await this.#host.connections().catch(() => [])
      if (!current()) return
      // One machine and nothing told before: there is no one to relay to and nothing to take back, so the relay asks
      // no gateway anything (a roster pushed by an earlier run goes stale by itself within 10 minutes).
      if (connections.length < 2 && this.#agents.size === 0) {
        this.#routes = []
        return
      }
      const read = await Promise.all(
        connections.map(async connection => {
          try {
            const listed = await (await this.#host.client(connection.id, null)).call('profiles.list')
            return [connection.id, agentRows(connection, listed.profiles)] as const
          } catch {
            return [connection.id, null] as const
          }
        }),
      )
      if (!current()) return
      const byConnection = new Map<string, RelayAgent[]>()
      for (const [id, rows] of read) {
        if (rows !== null) this.#agents.set(id, rows)
        byConnection.set(id, rows ?? this.#agents.get(id) ?? [])
      }
      for (const id of this.#agents.keys()) if (!byConnection.has(id)) this.#agents.delete(id)
      const routes = [...byConnection].flatMap(([connection, rows]) =>
        rows.map(row => ({ connection, profile: row.profile ?? '' })),
      )
      this.#routes = routes
      const machines = new Set(routes.map(route => route.connection))
      if (machines.size < 2) {
        // The one machine left must stop offering the other's agents; an empty list spends nothing (c02a269351).
        const [only] = machines
        if (only !== undefined && only !== this.#clearedFor) {
          const cleared = await Promise.all(
            routes.map(route =>
              this.#client(route)
                .then(client => client.call('bot_relay.roster.sync', { agents: [] }))
                .then(
                  () => true,
                  () => false,
                ),
            ),
          )
          if (current() && cleared.every(Boolean)) {
            this.#clearedFor = only
            this.#agents.clear()
          }
        }
        return
      }
      this.#clearedFor = null
      await Promise.all(
        routes.map(route =>
          this.#client(route)
            .then(client =>
              client.call('bot_relay.roster.sync', { agents: othersOf(byConnection, route.connection) }),
            )
            .catch(() => undefined),
        ),
      )
      if (current() && this.#work.size > 0) this.#schedule()
    } finally {
      if (current()) this.#rosterPass = null
    }
  }

  /** Claim every signaled outbox first, then deliver per target (main `drainRelayOutboxes`). */
  drain(): Promise<void> {
    if (!this.#running) return Promise.resolve()
    if (this.#draining !== null) {
      this.#drainRerun = true
      return this.#draining
    }
    // `finally` runs after this assignment even when the pass ends without waiting.
    const pass = this.#drain().finally(() => {
      this.#draining = null
      if (this.#drainRerun && this.#running) {
        this.#drainRerun = false
        this.#schedule()
      }
    })
    this.#draining = pass
    return pass
  }

  async #drain(): Promise<void> {
    const routes = this.#routes
    if (peerCount(routes) < 2) return
    const machines = new Set(routes.map(route => route.connection))
    const work = new Set(this.#work)
    this.#work.clear()
    const drained = await Promise.all(
      routes
        .filter(sender => work.has(routeKey(sender)))
        .map(sender =>
          this.#client(sender)
            .then(client => client.call('bot_relay.outbox.drain'))
            .then(
              ({ envelopes }) => ({ sender, envelopes }),
              // An older or stopped gateway: the others still relay.
              () => ({ sender, envelopes: [] }),
            ),
        ),
    )
    if (!this.#running) return
    for (const { sender, envelopes } of drained) {
      const claimed = this.#claimedBy(sender)
      for (const envelope of envelopes)
        if (!claimed.has(envelope.id)) claimed.set(envelope.id, { sender, envelope })
      for (const item of claimed.values()) this.#enqueue(item, machines)
    }
  }

  #schedule(): void {
    if (!this.#running || this.#pushTimer !== null) return
    this.#pushTimer = this.#timers.after(PUSH_DEBOUNCE_MS, () => {
      this.#pushTimer = null
      void this.drain()
    })
  }

  #client(route: RelayRoute): Promise<RelayClient> {
    return this.#host.client(route.connection, route.profile)
  }

  #claimedBy(sender: RelayRoute): Map<string, Claimed> {
    const key = routeKey(sender)
    const found = this.#claimed.get(key) ?? new Map<string, Claimed>()
    this.#claimed.set(key, found)
    return found
  }

  /** Queue one envelope behind the deliveries running for the same target profile (b469be8cc3). */
  #enqueue(item: Claimed, machines: ReadonlySet<string>): void {
    const { id } = item.envelope
    if (this.#queued.has(id)) return
    this.#queued.add(id)
    const target = { connection: item.envelope.target_connection, profile: item.envelope.target_profile }
    const key = routeKey(target)
    const tail: Promise<void> = (this.#lanes.get(key) ?? Promise.resolve())
      .then(() => (this.#running ? this.#deliver(item, target, machines) : DONE))
      .catch(() => DONE)
      .then(outcome => this.#delivered(item, machines, key, tail, outcome))
    this.#lanes.set(key, tail)
  }

  #delivered(
    item: Claimed,
    machines: ReadonlySet<string>,
    key: string,
    tail: Promise<void>,
    outcome: Outcome,
  ) {
    if (this.#lanes.get(key) === tail) this.#lanes.delete(key)
    const { id } = item.envelope
    if (outcome === DONE) {
      this.#queued.delete(id)
      return
    }
    // Its turn runs on the target: ask again soon, as main's deliver call returned when the turn ended.
    const cancel = this.#timers.after(RECHECK_MS, () => {
      this.#rechecks.delete(cancel)
      this.#queued.delete(id)
      if (this.#running && this.#claimedBy(item.sender).has(id)) this.#enqueue(item, machines)
    })
    this.#rechecks.add(cancel)
  }

  /** One delivery attempt; `running` when the target took it and its turn has not ended. */
  async #deliver(
    { sender, envelope }: Claimed,
    target: RelayRoute,
    machines: ReadonlySet<string>,
  ): Promise<Outcome> {
    const { id } = envelope
    if (!this.#claimedBy(sender).has(id)) return DONE
    let settlement: Settlement
    if (!machines.has(target.connection)) settlement = targetGone(id, target.connection)
    else {
      try {
        const client = await this.#client(target)
        const receipt = await this.#bounded(
          client.call('bot_relay.deliver', {
            id,
            profile: target.profile,
            message: envelope.message,
            from_profile: envelope.from_profile,
            from_handle: envelope.from_handle,
            from_connection: sender.connection,
          }),
        )
        settlement = settleReceipt(id, receipt)
      } catch (error) {
        settlement = settleFailure(id, error)
      }
    }
    if (!this.#running) return DONE
    if ('retain' in settlement) {
      if (settlement.retain === null) return RUNNING
      // Carried again at the next backstop drain of its sender.
      this.#work.add(routeKey(sender))
      return DONE
    }
    try {
      await (await this.#client(sender)).call('bot_relay.reply', settlement.post)
      this.#claimedBy(sender).delete(id)
    } catch {
      this.#work.add(routeKey(sender)) // the answer is posted at the next drain
    }
    return DONE
  }

  /** A delivery that never answers (a stalled socket) gives up after main's budget and is carried again. */
  #bounded<T>(call: Promise<T>): Promise<T> {
    let cancel = noop
    const late = new Promise<never>((_, reject) => {
      cancel = this.#timers.after(DELIVER_TIMEOUT_MS, () => reject(new Error('The delivery did not answer.')))
    })
    return Promise.race([call, late]).finally(cancel)
  }
}
