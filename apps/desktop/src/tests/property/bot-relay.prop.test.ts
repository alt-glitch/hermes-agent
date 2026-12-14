/** Bot Mode's relay loops against scripted gateways, from main's plugins/hermes-bots/relay.test.ts and the fixes in
 * relay.ts's history: which connections are peers, what each gateway's roster holds, when outboxes are drained, and
 * what a delivery's answer posts back. The gateways are fakes of the wire (the outside); the relay is the real one. */
import { expect, test } from 'bun:test'
import {
  RpcError,
  type Profile,
  type RelayAgent,
  type RelayDeliver,
  type RelayEnvelope,
  type RelayReceipt,
  type RelayReply,
} from '@hermes/wire'
import fc from 'fast-check'

import { BotRelay, type RelayClient, type RelayHost, type RelayTimers } from '../../bots/relay'
import { relayConnections, type RelayRoute } from '../../bots/relay-rules'
import { holds } from './support/holds'

const profile = (name: string, title: string | null = null): Profile => ({
  name,
  path: `/h/${name}`,
  active: false,
  model: null,
  display_name: title,
  description: null,
  section: null,
  color: null,
  shape: null,
  avatar_revision: null,
  pinned: false,
  screen_auto_open: false,
  groups: [],
  revision: 0,
})

/** One machine's gateway, as the wire shows it: its profiles, each profile's outbox, and what it was told. */
class Gateway {
  readonly outbox = new Map<string, RelayEnvelope[]>()
  readonly claimed = new Map<string, Map<string, RelayEnvelope>>()
  readonly rosters = new Map<string, RelayAgent[][]>()
  readonly replies = new Map<string, RelayReply[]>()
  readonly delivered: RelayDeliver[] = []
  listFails = false
  rosterFails = false
  drains = 0
  /** Runs once a drain has claimed what was queued, before its answer reaches the relay. */
  afterDrain: (() => void) | null = null
  answer: (params: RelayDeliver) => Promise<RelayReceipt> = async params => ({
    status: 'settled',
    delivery_id: params.id,
    admission_id: `relay:${params.id}`,
    refused: false,
    reply: `done: ${params.message}`,
    error: '',
    reason: '',
  })
  constructor(readonly profiles: Profile[]) {}

  queue(from: string, envelope: RelayEnvelope): void {
    this.outbox.set(from, [...(this.outbox.get(from) ?? []), envelope])
  }

  client(profileName: string): RelayClient {
    const call = async (method: string, params: unknown): Promise<unknown> => {
      switch (method) {
        case 'profiles.list':
          if (this.listFails) throw new RpcError('internal', 'blip')
          return { profiles: this.profiles, serving: profileName }
        case 'bot_relay.roster.sync': {
          if (this.rosterFails) throw new RpcError('internal', 'down')
          const agents = (params as { agents: RelayAgent[] }).agents
          this.rosters.set(profileName, [...(this.rosters.get(profileName) ?? []), agents])
          return { count: agents.length }
        }
        case 'bot_relay.outbox.drain': {
          this.drains += 1
          const claimed = this.claimed.get(profileName) ?? new Map<string, RelayEnvelope>()
          for (const envelope of this.outbox.get(profileName) ?? []) claimed.set(envelope.id, envelope)
          this.outbox.delete(profileName)
          this.claimed.set(profileName, claimed)
          const envelopes = [...claimed.values()]
          this.afterDrain?.()
          return { envelopes }
        }
        case 'bot_relay.deliver':
          this.delivered.push(params as RelayDeliver)
          return this.answer(params as RelayDeliver)
        case 'bot_relay.reply': {
          const reply = params as RelayReply
          this.replies.set(profileName, [...(this.replies.get(profileName) ?? []), reply])
          this.claimed.get(profileName)?.delete(reply.id)
          return {}
        }
        default:
          throw new RpcError('not_found', method)
      }
    }
    return { call } as unknown as RelayClient
  }
}

const base = (d: RelayDeliver) => ({ delivery_id: d.id, refused: false, reply: '', error: '', reason: '' })

/** Timers the test fires by hand. */
const SOON = 5_000

class Clock implements RelayTimers {
  readonly intervals = new Map<number, () => void>()
  pending: { readonly ms: number; readonly run: () => void }[] = []
  every(ms: number, run: () => void) {
    this.intervals.set(ms, run)
    return () => this.intervals.delete(ms)
  }
  after(ms: number, run: () => void) {
    const timer = { ms, run }
    this.pending.push(timer)
    return () => {
      this.pending = this.pending.filter(other => other !== timer)
    }
  }
  /** The timers due within a few seconds (the push debounce, a re-ask) run once; a delivery's budget does not. */
  due(): boolean {
    return this.pending.some(timer => timer.ms <= SOON)
  }
  elapse(): void {
    const due = this.pending.filter(timer => timer.ms <= SOON)
    this.pending = this.pending.filter(timer => timer.ms > SOON)
    for (const { run } of due) run()
  }
}

const world = (machines: Record<string, Gateway>) => {
  const live = new Map(Object.entries(machines))
  let signal: ((route: RelayRoute) => void) | null = null
  const host: RelayHost = {
    connections: async () => [...live.keys()].map(id => ({ id, label: `${id} machine` })),
    client: async (connection, name) => {
      const gateway = live.get(connection)
      if (!gateway) throw new RpcError('disconnected', 'gone')
      return gateway.client(name ?? 'default')
    },
    watch: next => {
      signal = next
      return () => {
        signal = null
      }
    },
  }
  const clock = new Clock()
  const relay = new BotRelay(host, clock)
  return {
    relay,
    clock,
    live,
    push: (connection: string, name: string) => signal?.({ connection, profile: name }),
    /** Every push window that is due, and every drain and delivery they start. */
    async flush() {
      await relay.idle()
      while (clock.due()) {
        clock.elapse()
        await relay.idle()
      }
    },
  }
}

let next = 0
const envelope = (to: string, toProfile: string, message: string, from = 'default'): RelayEnvelope => ({
  id: (++next).toString(16).padStart(32, '0'),
  created_at: next,
  from_profile: from,
  from_handle: from === 'default' ? 'hermes' : from,
  target_connection: to,
  target_profile: toProfile,
  target_handle: toProfile,
  message,
  canonical_delivery_v1: true,
})

test('only saved machines relay besides the active connection; this computer only while it is the active one', () => {
  const saved = [
    { id: 'local', kind: 'local' as const, label: 'This Mac' },
    { id: 'box', kind: 'remote' as const, label: ' Box ' },
    { id: 'cloud1', kind: 'cloud' as const, label: '' },
  ]
  expect(relayConnections(saved, 'local')).toEqual([
    { id: 'local', label: 'This Mac' },
    { id: 'box', label: 'Box' },
    { id: 'cloud1', label: 'cloud1' },
  ])
  // A remote-primary desktop never relays through (and so never starts) this computer's gateway (#93594).
  expect(relayConnections(saved, 'box').map(row => row.id)).toEqual(['box', 'cloud1'])
})

test('each gateway is told the agents on the other machines, never its own, under the machine label', async () => {
  const a = new Gateway([profile('default'), profile('scribe', 'Scribe')])
  const b = new Gateway([profile('default'), profile('hermes')])
  const { relay } = world({ a, b })
  relay.start()
  await relay.syncRosters()
  const told = (gateway: Gateway, name: string) => gateway.rosters.get(name)?.at(-1)
  expect(told(a, 'scribe')).toEqual(told(a, 'default'))
  expect(told(a, 'default')?.map(row => [row.connection_id, row.profile, row.handle])).toEqual([
    ['b', 'default', 'default'], // b has a real hermes profile, so its default keeps its own name
    ['b', 'hermes', 'hermes'],
  ])
  expect(told(b, 'default')?.map(row => [row.connection_label, row.handle, row.title])).toEqual([
    ['a machine', 'hermes', ''],
    ['a machine', 'scribe', 'Scribe'],
  ])
  relay.stop()
})

test('a failed read of one machine keeps its last agents instead of reporting them gone (#93091)', async () => {
  const a = new Gateway([profile('default')])
  const b = new Gateway([profile('default'), profile('scribe')])
  const { relay } = world({ a, b })
  relay.start()
  await relay.syncRosters()
  b.listFails = true
  await relay.syncRosters()
  expect(a.rosters.get('default')?.map(rows => rows.length)).toEqual([2, 2])
  relay.stop()
})

test('two profiles of one machine are not peers: nothing is told and nothing drained', async () => {
  const a = new Gateway([profile('default'), profile('scribe')])
  const { relay, push, flush } = world({ a })
  a.queue('default', envelope('a', 'scribe', 'hi'))
  relay.start()
  await relay.syncRosters()
  push('a', 'default')
  await flush()
  expect(a.drains).toBe(0)
  // A machine that never had a peer is asked nothing at all, not even its profiles (the window's own socket stays
  // free for the person's work).
  expect(a.rosters.get('default')).toBeUndefined()
  await relay.syncRosters()
  expect(a.rosters.get('default')).toBeUndefined()
  relay.stop()
})

test('a sole machine whose clear failed is cleared again at the next pass (2cf241210a)', async () => {
  const a = new Gateway([profile('default')])
  const b = new Gateway([profile('default')])
  const { relay, live } = world({ a, b })
  relay.start()
  await relay.syncRosters()
  live.delete('b')
  a.rosterFails = true
  await relay.syncRosters()
  a.rosterFails = false
  await relay.syncRosters()
  expect(a.rosters.get('default')?.map(rows => rows.length)).toEqual([1, 0])
  await relay.syncRosters()
  expect(a.rosters.get('default')?.map(rows => rows.length)).toEqual([1, 0])
  relay.stop()
})

test('a drain visits only routes that signaled; a burst of signals is one drain (#118856, #93091)', async () => {
  const a = new Gateway([profile('default')])
  const b = new Gateway([profile('default')])
  const { relay, clock, push, flush } = world({ a, b })
  relay.start()
  await relay.syncRosters()
  await relay.drain() // the 30 s backstop with nothing signaled
  expect([a.drains, b.drains]).toEqual([0, 0])
  push('a', 'default')
  push('a', 'default')
  push('a', 'default')
  expect(clock.pending.filter(timer => timer.ms <= SOON).length).toBe(1)
  await flush()
  expect([a.drains, b.drains]).toEqual([1, 0])
  relay.stop()
})

test('a signal that lands while a drain runs is drained after it, not lost', async () => {
  const a = new Gateway([profile('default')])
  const b = new Gateway([profile('default')])
  const { relay, clock, push, flush } = world({ a, b })
  relay.start()
  await relay.syncRosters()
  // The gateway queues another envelope just after the drain claimed, and its signal's window comes due
  // while that drain still runs: the gateway signals each envelope once.
  a.afterDrain = () => {
    a.afterDrain = null
    a.queue('default', envelope('b', 'default', 'late'))
    push('a', 'default')
    clock.elapse()
  }
  push('a', 'default')
  // Only the push windows that come due follow: no backstop tick, no other signal.
  await flush()
  expect(b.delivered.map(d => d.message)).toEqual(['late'])
  relay.stop()
})

test('an answer goes back to the sender only when the target settles or refuses this very envelope', async () => {
  const a = new Gateway([profile('default')])
  const b = new Gateway([profile('default'), profile('scribe')])
  const { relay, push, flush } = world({ a, b })
  relay.start()
  await relay.syncRosters()
  const cases: [RelayEnvelope, (d: RelayDeliver) => Promise<RelayReceipt>, RelayReply | null][] = []
  const settled = envelope('b', 'scribe', 'one')
  cases.push([
    settled,
    async d => ({ ...base(d), status: 'settled', admission_id: 'x', reply: 'r' }),
    { id: settled.id, reply: 'r' },
  ])
  const refused = envelope('b', 'scribe', 'two')
  cases.push([
    refused,
    async d => ({
      ...base(d),
      status: 'failed',
      admission_id: '',
      refused: true,
      error: 'no',
      reason: 'unknown_profile',
    }),
    { id: refused.id, error: 'no', reason: 'unknown_profile' },
  ])
  const anonymous = envelope('b', 'scribe', 'three') // settled, but names no admission (e1734e7de6)
  cases.push([anonymous, async d => ({ ...base(d), status: 'settled', admission_id: '' }), null])
  // Its turn is still running on the target: asked again shortly, answered once the turn ends.
  const running = envelope('b', 'scribe', 'four')
  let asked = 0
  cases.push([
    running,
    async d =>
      (asked += 1) === 1
        ? { ...base(d), status: 'claimed', admission_id: 'x' }
        : { ...base(d), status: 'settled', admission_id: 'x', reply: 'late' },
    { id: running.id, reply: 'late' },
  ])
  const busy = envelope('b', 'scribe', 'five')
  cases.push([
    busy,
    async () => {
      throw new RpcError('busy', 'later', 0, { kind: 'busy', reason: 'runtime_unavailable' })
    },
    null,
  ])
  const offline = envelope('b', 'scribe', 'six')
  cases.push([
    offline,
    async () => {
      throw new RpcError('not_found', 'who', 0, { kind: 'not_found', reason: 'unknown_profile' })
    },
    { id: offline.id, error: 'who', reason: 'unknown_profile' },
  ])
  const gone = envelope('elsewhere', 'scribe', 'seven')
  cases.push([
    gone,
    b.answer,
    { id: gone.id, error: "connection 'elsewhere' is not connected to this Desktop right now" },
  ])
  const answers = new Map(cases.map(([e, answer]) => [e.id, answer]))
  const fallback = b.answer
  b.answer = d => (answers.get(d.id) ?? fallback)(d)
  for (const [e] of cases) a.queue('default', e)
  push('a', 'default')
  await flush()
  const posted = new Map((a.replies.get('default') ?? []).map(reply => [reply.id, reply]))
  for (const [e, , expected] of cases)
    expect([e.message, posted.get(e.id) ?? null]).toEqual([e.message, expected])
  expect(asked).toBe(2)
  // The ones not answered stay claimed and are carried again at the sender's next backstop drain.
  expect([...(a.claimed.get('default')?.keys() ?? [])].toSorted()).toEqual([anonymous.id, busy.id].toSorted())
  const before = b.delivered.length
  await relay.drain()
  await relay.idle()
  expect(
    b.delivered
      .slice(before)
      .map(d => d.message)
      .toSorted(),
  ).toEqual(['five', 'three'])
  relay.stop()
})

test('a delivery lands on the target profile and names the machine its sender is on', async () => {
  const a = new Gateway([profile('default'), profile('scout')])
  const b = new Gateway([profile('default'), profile('scribe')])
  const { relay, push, flush } = world({ a, b })
  relay.start()
  await relay.syncRosters()
  a.queue('scout', envelope('b', 'scribe', 'hello', 'scout'))
  push('a', 'scout')
  await flush()
  expect(b.delivered.map(d => [d.profile, d.from_profile, d.from_handle, d.from_connection])).toEqual([
    ['scribe', 'scout', 'scout', 'a'],
  ])
  expect(a.replies.get('scout')?.map(r => r.reply)).toEqual(['done: hello'])
  relay.stop()
})

test('one long turn holds only its own target: another target is delivered meanwhile (1eb771e2ff, b469be8cc3)', async () => {
  const a = new Gateway([profile('default')])
  const b = new Gateway([profile('default'), profile('slow'), profile('fast')])
  const { relay, clock, push } = world({ a, b })
  relay.start()
  await relay.syncRosters()
  const { promise: held, resolve: release } = Promise.withResolvers<void>()
  const { promise: fast, resolve: fastDone } = Promise.withResolvers<void>()
  const order: string[] = []
  const answer = b.answer
  b.answer = async d => {
    order.push(`start ${d.message}`)
    if (d.message === 'slow 1') await held
    order.push(`end ${d.message}`)
    if (d.message === 'fast 1') fastDone()
    return answer(d)
  }
  a.queue('default', envelope('b', 'slow', 'slow 1'))
  push('a', 'default')
  clock.elapse()
  await relay.drain() // returns while the slow turn runs: lanes outlive the drain
  a.queue('default', envelope('b', 'slow', 'slow 2'))
  a.queue('default', envelope('b', 'fast', 'fast 1'))
  push('a', 'default')
  clock.elapse()
  await relay.drain()
  await fast
  expect(order).toEqual(['start slow 1', 'start fast 1', 'end fast 1'])
  release()
  await relay.idle()
  expect(order.slice(3)).toEqual(['end slow 1', 'start slow 2', 'end slow 2'])
  expect(a.replies.get('default')?.length).toBe(3)
  relay.stop()
})

test('nothing reaches a gateway after the relay stops', async () => {
  const a = new Gateway([profile('default')])
  const b = new Gateway([profile('default')])
  const { relay, clock, push } = world({ a, b })
  relay.start()
  await relay.syncRosters()
  relay.stop()
  a.queue('default', envelope('b', 'default', 'after'))
  push('a', 'default')
  clock.elapse()
  await relay.drain()
  await relay.syncRosters()
  expect([a.drains, b.delivered.length, a.rosters.get('default')?.length]).toEqual([0, 0, 1])
  expect(clock.intervals.size).toBe(0)
})

test('every envelope is answered once, and one target gets its messages in the order they were sent', async () => {
  await holds(
    fc.asyncProperty(
      fc.array(fc.record({ to: fc.constantFrom('x', 'y', 'z'), pushAfter: fc.boolean() }), {
        minLength: 1,
        maxLength: 12,
      }),
      async plan => {
        const a = new Gateway([profile('default')])
        const b = new Gateway([profile('default'), profile('x'), profile('y'), profile('z')])
        const { relay, push, flush } = world({ a, b })
        relay.start()
        await relay.syncRosters()
        const sent = plan.map(({ to }, i) => envelope('b', to, `${to}${i}`))
        for (const [i, e] of sent.entries()) {
          a.queue('default', e)
          if (plan[i]?.pushAfter === true) {
            push('a', 'default')
            await flush()
          }
        }
        push('a', 'default')
        await flush()
        const replies = a.replies.get('default') ?? []
        expect(replies.map(r => r.id).toSorted()).toEqual(sent.map(e => e.id).toSorted())
        for (const to of ['x', 'y', 'z'])
          expect(b.delivered.filter(d => d.profile === to).map(d => d.message)).toEqual(
            sent.filter(e => e.target_profile === to).map(e => e.message),
          )
        relay.stop()
      },
    ),
    100,
  )
})
