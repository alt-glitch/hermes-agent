/**
 * Deliver a simulated session to the transcript store the way the wire allows:
 * - frames in seq order, with a reconnect replaying any suffix since the last reset again;
 * - a `reset` at any point, carrying the live state as of then (the frames it skips are lost);
 * - pages asked for at any time (the store's own next cursor, the newest page, or any cursor it
 *   holds), answered from the server's state at that time and arriving later, in any order;
 * - prompts drawn at Enter before the server admits them, refused sends, client notices.
 * Every step that brought a new fact is recorded, so the same facts can be delivered again
 * cleanly (no replays, no early pages) and the two results compared.
 */

import type { MessagePage } from '@hermes/wire'
import fc from 'fast-check'

import {
  admit,
  draw,
  emptyTranscript,
  notify,
  receive,
  receivePage,
  refuse,
} from '../../../transcript/reduce'
import type { PageRead, PageRequest, Transcript } from '../../../transcript/types'
import { paging } from '../../../transcript/view'
import { pageAt, type Simulation } from './server-model'

export type Move =
  | { readonly m: 'next'; readonly n: number }
  | { readonly m: 'replay'; readonly back: number }
  | { readonly m: 'reset'; readonly ahead: number }
  | {
      readonly m: 'page'
      readonly pick: number
      readonly advance: number
      readonly limit: number
      readonly delay: number
    }
  | { readonly m: 'notice' }

export interface Plan {
  readonly moves: readonly Move[]
  /** How many frames before its admission each of this window's prompts is drawn. */
  readonly leads: readonly number[]
  /** For each refused send: the move it is drawn at, and how many moves later it is refused. */
  readonly refusals: readonly (readonly [number, number])[]
}

export const planOf = (options: {
  readonly resets: boolean
  readonly notices: boolean
}): fc.Arbitrary<Plan> => {
  const moves: fc.Arbitrary<Move>[] = [
    fc.record({ m: fc.constant('next' as const), n: fc.integer({ min: 1, max: 6 }) }),
    fc.record({ m: fc.constant('next' as const), n: fc.integer({ min: 1, max: 6 }) }),
    fc.record({ m: fc.constant('replay' as const), back: fc.integer({ min: 1, max: 8 }) }),
    fc.record({
      m: fc.constant('page' as const),
      pick: fc.nat(),
      advance: fc.nat(10),
      limit: fc.integer({ min: 1, max: 5 }),
      delay: fc.nat(6),
    }),
  ]
  if (options.resets) moves.push(fc.record({ m: fc.constant('reset' as const), ahead: fc.nat(12) }))
  if (options.notices) moves.push(fc.constant({ m: 'notice' as const }))
  return fc.record({
    moves: fc.array(fc.oneof(...moves), { maxLength: 40 }),
    leads: fc.array(fc.nat(6), { minLength: 1, maxLength: 4 }),
    refusals: fc.array(fc.tuple(fc.nat(40), fc.nat(6)), { maxLength: 2 }),
  })
}

export type Fact =
  | { readonly f: 'frame'; readonly seq: number }
  | { readonly f: 'reset'; readonly k: number }
  | { readonly f: 'draw'; readonly send: number }
  /** The send's receipt came back (it was admitted). */
  | { readonly f: 'admit'; readonly send: number }
  | { readonly f: 'refuse'; readonly send: number }
  | { readonly f: 'notice'; readonly id: number }

/** Called after every step with the transcript and the server position the client has reached. */
export type Check = (t: Transcript, pos: number) => void

interface Flight {
  readonly due: number
  readonly request: PageRead
  readonly page: MessagePage
}

/** Read pages until the store asks for none: every gap filled, history read to the start. */
export const quiesce = (sim: Simulation, t0: Transcript): Transcript => {
  let t = t0
  for (let guard = 0; guard < 200; guard++) {
    const request = paging(t).next
    if (request === null) return t
    const page = pageAt(sim, sim.frames.length, request.before, 3)
    if (page === null) throw new Error(`the server cannot answer before=${String(request.before)}`)
    t = receivePage(t, { ...request, generation: t.generation }, page)
  }
  throw new Error('paging did not settle')
}

export class Client {
  t: Transcript
  pos = 0
  readonly facts: Fact[] = []
  private floor = 0
  private serverNow = 0
  private flights: Flight[] = []
  private readonly drawn = new Set<number>()
  private readonly admitted = new Set<number>()
  private readonly refused = new Set<number>()
  private notices = 0

  constructor(
    private readonly sim: Simulation,
    private readonly check: Check = () => undefined,
  ) {
    this.t = emptyTranscript(sim.session)
  }

  private done(): void {
    this.serverNow = Math.max(this.serverNow, this.pos)
    this.check(this.t, this.pos)
  }

  apply(fact: Fact): void {
    switch (fact.f) {
      case 'frame': {
        const frame = this.sim.frames[fact.seq - 1]
        if (frame === undefined) return
        this.t = receive(this.t, frame)
        if (fact.seq === this.pos + 1) {
          this.pos = fact.seq
          this.facts.push(fact)
        }
        break
      }
      case 'reset': {
        const state = this.sim.states[fact.k]
        if (state === undefined) return
        this.t = receive(this.t, {
          session: this.sim.session,
          epoch: this.sim.epoch,
          seq: fact.k,
          event: { kind: 'reset', state },
        })
        this.pos = fact.k
        this.floor = fact.k
        this.facts.push(fact)
        break
      }
      case 'draw': {
        const send = this.sim.sends[fact.send]
        if (send === undefined || this.drawn.has(fact.send)) return
        this.drawn.add(fact.send)
        this.t = draw(this.t, send)
        this.facts.push(fact)
        break
      }
      case 'admit': {
        const send = this.sim.sends[fact.send]
        if (send === undefined || !this.drawn.has(fact.send) || this.admitted.has(fact.send)) return
        this.admitted.add(fact.send)
        this.t = admit(this.t, send.request)
        this.facts.push(fact)
        break
      }
      case 'refuse': {
        const send = this.sim.sends[fact.send]
        if (send === undefined || this.refused.has(fact.send)) return
        this.refused.add(fact.send)
        this.t = refuse(this.t, send.request)
        this.facts.push(fact)
        break
      }
      case 'notice':
        this.t = notify(this.t, { id: String(fact.id), level: 'info', text: 'Done.' })
        this.facts.push(fact)
        break
    }
    this.done()
  }

  /** Draw this window's prompts the server admits at or before `seq`, and those due by `leads`. */
  drawDue(seq: number, leads: readonly number[]): void {
    this.sim.sends.forEach((send, i) => {
      if (!send.mine || send.admittedAt === null || this.drawn.has(i)) return
      const lead = leads[i % Math.max(leads.length, 1)] ?? 0
      if (send.admittedAt <= seq || send.admittedAt - lead <= this.pos + 1) this.apply({ f: 'draw', send: i })
    })
  }

  /** Receipts for this window's drawn prompts the server admitted at or before `seq`. */
  admitDue(seq: number): void {
    this.sim.sends.forEach((send, i) => {
      if (send.admittedAt !== null && send.admittedAt <= seq && this.drawn.has(i))
        this.apply({ f: 'admit', send: i })
    })
  }

  next(leads: readonly number[]): void {
    if (this.pos >= this.sim.frames.length) return
    this.drawDue(this.pos + 1, leads)
    this.apply({ f: 'frame', seq: this.pos + 1 })
    this.admitDue(this.pos)
  }

  replay(back: number): void {
    const from = Math.max(this.floor, this.pos - back)
    for (let seq = from + 1; seq <= this.pos; seq++) this.apply({ f: 'frame', seq })
  }

  reset(ahead: number, leads: readonly number[]): void {
    // A reconnect is answered at the server's present, which is never behind a page it answered.
    const k = Math.min(this.sim.frames.length, Math.max(this.pos, this.serverNow) + ahead)
    this.drawDue(k, leads)
    this.admitDue(k)
    this.apply({ f: 'reset', k })
  }

  ask(move: Extract<Move, { m: 'page' }>, step: number): void {
    const held = this.t.runs.flatMap(run => run.ids)
    const choice = move.pick % 4
    const next = paging(this.t).next ?? { before: null }
    const request: PageRequest =
      choice < 2
        ? next
        : choice === 2
          ? { before: null }
          : { before: held[move.pick % Math.max(held.length, 1)] ?? null }
    const at = Math.min(this.sim.frames.length, this.serverNow + move.advance)
    this.serverNow = at
    const page = pageAt(this.sim, at, request.before, move.limit)
    if (page !== null)
      this.flights.push({
        due: step + move.delay,
        request: { ...request, generation: this.t.generation },
        page,
      })
  }

  land(step: number): void {
    const due = this.flights.filter(f => f.due <= step)
    this.flights = this.flights.filter(f => f.due > step)
    for (const flight of due) {
      this.t = receivePage(this.t, flight.request, flight.page)
      this.done()
    }
  }

  notice(): void {
    this.apply({ f: 'notice', id: this.notices++ })
  }

  /** Catch up: every remaining frame, every page in flight, every refusal; then read history. */
  finish(leads: readonly number[]): Transcript {
    while (this.pos < this.sim.frames.length) this.next(leads)
    this.land(Number.MAX_SAFE_INTEGER)
    this.sim.sends.forEach((send, i) => {
      if (send.admittedAt !== null) return
      this.apply({ f: 'draw', send: i })
      this.apply({ f: 'refuse', send: i })
    })
    this.t = quiesce(this.sim, this.t)
    this.check(this.t, this.pos)
    return this.t
  }
}

/** Deliver `sim` by `plan`, calling `check` after every step. */
export const hostile = (sim: Simulation, plan: Plan, check?: Check): Client => {
  const client = new Client(sim, check)
  client.apply({ f: 'reset', k: 0 })
  plan.moves.forEach((move, step) => {
    plan.refusals.forEach(([at, after], k) => {
      const i = sim.sends.findIndex(s => s.request === `x${k}`)
      if (i < 0) return
      if (at % (plan.moves.length + 1) === step) client.apply({ f: 'draw', send: i })
      if ((at % (plan.moves.length + 1)) + after === step) client.apply({ f: 'refuse', send: i })
    })
    switch (move.m) {
      case 'next':
        for (let n = 0; n < move.n; n++) client.next(plan.leads)
        break
      case 'replay':
        client.replay(move.back)
        break
      case 'reset':
        client.reset(move.ahead, plan.leads)
        break
      case 'page':
        client.ask(move, step)
        break
      case 'notice':
        client.notice()
        break
    }
    client.land(step)
  })
  client.finish(plan.leads)
  return client
}

/** The same facts delivered cleanly: in order, once, pages only at the end. */
export const canonical = (sim: Simulation, facts: readonly Fact[]): Transcript => {
  const client = new Client(sim)
  for (const fact of facts) client.apply(fact)
  return client.finish([0])
}

/** A client that saw every frame: the initial reset, each prompt drawn just before its admission. */
export const clean = (sim: Simulation): Transcript => {
  const client = new Client(sim)
  client.apply({ f: 'reset', k: 0 })
  return client.finish([0])
}
