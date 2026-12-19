/**
 * Bug classes T1 (reply-once) and T2 (stream assembly), and transcript identity across replay and
 * resume (`notes/bugclasses/desktop-tui-state.md`; e.g. 53bdcacf17 a reply rendered twice after a
 * tool-call turn, b5f606f161 a provider reusing tool-call ids, e87a591d9b a late tail drawn twice).
 *
 * Property: the wire events of a scripted conversation (prompts and replies from a two-word
 * alphabet, so texts collide; tool-call ids reused across turns), delivered with duplicates,
 * replays of earlier stretches and fresh `reset`s at any point, give the same transcript as the
 * clean delivery. Loading the stored history over it changes nothing, and history alone gives the
 * same rows.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import type {
  Event,
  LiveState,
  LiveTool,
  Message,
  MessageId,
  RequestId,
  SessionId,
  ToolCallId,
  TurnId,
} from '@hermes/wire'
import { Transcript, type Row } from '@hermes/terminal-model/transcript'

interface Reply {
  readonly reasoning: string
  readonly text: string
  readonly tools: readonly { readonly name: string; readonly result: string; readonly error: boolean }[]
}

interface Turn {
  readonly prompt: string
  readonly replies: readonly Reply[]
  readonly interrupted: boolean
}

const word = fc.constantFrom('Done.', 'ok', 'Done. ok', '', '😀 é')
const reply: fc.Arbitrary<Reply> = fc.record({
  reasoning: fc.constantFrom('', 'think', 'think more'),
  text: word,
  tools: fc.array(
    fc.record({ name: fc.constantFrom('terminal', 'read_file'), result: word, error: fc.boolean() }),
    { maxLength: 2 },
  ),
})
const turnArb: fc.Arbitrary<Turn> = fc.record({
  prompt: fc.constantFrom('hi', 'hi there'),
  replies: fc.array(reply, { minLength: 1, maxLength: 3 }),
  interrupted: fc.boolean(),
})

const SESSION = 's1' as SessionId

function chunks(text: string, size: number): [number, string][] {
  const cps = [...text]
  const out: [number, string][] = []
  for (let i = 0; i < cps.length; i += size) out.push([i, cps.slice(i, i + size).join('')])
  return out
}

interface Script {
  readonly events: readonly Event[]
  /** The live state after the first k events, for a reset delivered there. */
  readonly live: readonly LiveState[]
  /** Every stored message, oldest first: what `sessions.messages` would return at the end. */
  readonly stored: readonly Message[]
}

function script(turns: readonly Turn[], chunk: number): Script {
  const events: Event[] = []
  const live: LiveState[] = []
  const stored: Message[] = []
  let current: {
    id: TurnId
    request: RequestId
    messages: Map<string, { text: string; reasoning: string }>
    tools: Map<string, LiveTool>
  } | null = null
  const snapshot = (): LiveState => ({
    session: SESSION,
    turn:
      current === null
        ? null
        : {
            id: current.id,
            request: current.request,
            started_at: 0,
            phase: 'requesting',
            messages: [...current.messages].map(([id, m]) => ({
              id: id as MessageId,
              text: m.text,
              reasoning: m.reasoning,
            })),
            tools: [...current.tools.values()],
            stopping: false,
          },
    queue: [],
    held: false,
    lost: [],
    prompts: [],
    last_message: null,
  })
  const emit = (event: Event): void => {
    live.push(snapshot())
    events.push(event)
    // Keep the reference live state in step with what the event did.
    if (current === null) return
    if (event.kind === 'message.started') current.messages.set(event.message, { text: '', reasoning: '' })
    if (event.kind === 'text.delta') {
      const m = current.messages.get(event.message)
      if (m) m.text += event.text
    }
    if (event.kind === 'reasoning.delta') {
      const m = current.messages.get(event.message)
      if (m) m.reasoning += event.text
    }
    if (event.kind === 'message.committed' && event.message.role === 'assistant')
      current.messages.delete(event.message.id)
    if (event.kind === 'tool.started')
      current.tools.set(event.call, {
        call: event.call,
        message: event.message,
        name: event.name,
        arguments: event.arguments,
        status: 'running',
        progress: '',
        end: null,
        preview: null,
        labels: [],
        started_at: event.started_at,
      })
    if (event.kind === 'tool.finished') {
      const tool = current.tools.get(event.call)
      if (tool) current.tools.set(event.call, { ...tool, status: event.is_error ? 'error' : 'done' })
    }
  }
  turns.forEach((turn, t) => {
    const id = `t${t}` as TurnId
    const request = `r${t}` as RequestId
    const user: Message = {
      id: request as unknown as MessageId,
      role: 'user',
      parts: [{ kind: 'text', text: turn.prompt }],
      created_at: 0,
      display_kind: null,
      widget: null,
    }
    stored.push(user)
    current = { id, request, messages: new Map(), tools: new Map() }
    emit({ kind: 'turn.started', turn: id, request, message: user })
    turn.replies.forEach((r, m) => {
      const message = `m${t}_${m}` as MessageId
      emit({ kind: 'message.started', turn: id, message })
      for (const [offset, text] of chunks(r.reasoning, chunk))
        emit({ kind: 'reasoning.delta', message, offset, text })
      for (const [offset, text] of chunks(r.text, chunk)) emit({ kind: 'text.delta', message, offset, text })
      // The provider reuses call ids from one reply to the next.
      const calls = r.tools.map((tool, k) => ({ ...tool, call: `call_${k}` as ToolCallId }))
      for (const c of calls)
        emit({
          kind: 'tool.started',
          turn: id,
          message,
          call: c.call,
          name: c.name,
          arguments: '{}',
          preview: null,
          labels: [],
          started_at: 0,
        })
      const assistant: Message = {
        id: message,
        role: 'assistant',
        parts: [
          ...(r.reasoning ? [{ kind: 'reasoning' as const, text: r.reasoning }] : []),
          ...(r.text ? [{ kind: 'text' as const, text: r.text }] : []),
          ...calls.map(c => ({ kind: 'tool_call' as const, call: c.call, name: c.name, arguments: '{}' })),
        ],
        created_at: 0,
        display_kind: null,
        widget: null,
      }
      stored.push(assistant)
      emit({ kind: 'message.committed', message: assistant, turn: id })
      calls.forEach((c, k) => {
        const result = `${message}_tool${k}` as MessageId
        const row: Message = {
          id: result,
          role: 'tool',
          parts: [
            {
              kind: 'tool_result',
              edits: [],
              call: c.call,
              name: c.name,
              content: c.result,
              is_error: c.error,
              end: c.error ? 'failed' : 'succeeded',
              ending: null,
            },
          ],
          created_at: 0,
          display_kind: null,
          widget: null,
        }
        stored.push(row)
        emit({
          kind: 'tool.finished',
          call: c.call,
          is_error: c.error,
          result,
          end: c.error ? 'failed' : 'succeeded',
          duration_s: null,
          refused_by: null,
        })
        emit({ kind: 'message.committed', message: row, turn: id })
      })
    })
    emit({
      kind: 'turn.finished',
      request,
      turn: id,
      outcome: turn.interrupted ? 'interrupted' : 'answered',
      error: null,
      failure: null,
      stopped_by: turn.interrupted ? 'user' : 'nobody',
      withheld: false,
      usage: {
        input_tokens: 0,
        output_tokens: 0,
        cache_read_tokens: 0,
        cache_write_tokens: 0,
        reasoning_tokens: 0,
        context_tokens: 0,
        prompt_tokens: 0,
        model_seconds: 0,
        api_calls: 1,
        cost_usd: null,
      },
    })
    current = null
  })
  live.push(snapshot())
  return { events, live, stored }
}

type Noise =
  | { readonly kind: 'dup'; readonly at: number; readonly of: number }
  | { readonly kind: 'replay'; readonly at: number; readonly from: number; readonly length: number }
  | { readonly kind: 'reset'; readonly at: number }

/** The clean events with copies of earlier ones and resets slipped in after position `at`. */
function deliver(s: Script, noise: readonly Noise[]): Event[] {
  const out: Event[] = []
  for (let i = 0; i <= s.events.length; i++) {
    for (const n of noise) {
      if (n.at % (s.events.length + 1) !== i) continue
      if (n.kind === 'dup' && i > 0) out.push(s.events[n.of % i] as Event)
      if (n.kind === 'replay' && i > 0) {
        const from = n.from % i
        out.push(...s.events.slice(from, Math.min(i, from + n.length)))
      }
      if (n.kind === 'reset') out.push({ kind: 'reset', state: s.live[i] ?? null })
    }
    if (i < s.events.length) out.push(s.events[i] as Event)
  }
  return out
}

const noiseArb: fc.Arbitrary<Noise> = fc.oneof(
  fc.record({ kind: fc.constant('dup' as const), at: fc.nat(), of: fc.nat() }),
  fc.record({
    kind: fc.constant('replay' as const),
    at: fc.nat(),
    from: fc.nat(),
    length: fc.integer({ min: 1, max: 8 }),
  }),
  fc.record({ kind: fc.constant('reset' as const), at: fc.nat() }),
)

function view(rows: readonly Row[], keepTurn = true): unknown[] {
  return rows.map(row =>
    row.kind === 'assistant'
      ? {
          id: row.id,
          text: row.text,
          reasoning: row.reasoning,
          tools: row.tools.map(t => [t.call, t.name, t.status, t.result]),
          ...(keepTurn ? { interrupted: row.interrupted } : {}),
        }
      : row,
  )
}

function run(events: readonly Event[]): Transcript {
  const store = new Transcript(() => 0)
  for (const event of events) store.apply(event)
  return store
}

function firstTool(store: Transcript) {
  const row = store.rows().find(r => r.kind === 'assistant')
  return row?.kind === 'assistant' ? row.tools[0] : undefined
}

describe('transcript identity', () => {
  test('a reconnect during a tool keeps its running state and server start time', () => {
    const answer = {
      text: '',
      reasoning: '',
      tools: [{ name: 'terminal', result: 'ok', error: false }],
    }
    const s = script([{ prompt: 'run', interrupted: false, replies: [answer] }], 1)
    const at = s.events.findIndex(event => event.kind === 'tool.finished')
    const state = s.live[at]
    if (!state?.turn) throw new Error('missing live tool')
    const replay = new Transcript(() => 12_000)
    for (const event of s.events.slice(0, at)) replay.apply(event)
    expect(firstTool(replay)).toMatchObject({ status: 'running', startedAt: 0, finishedAt: null })

    for (const historyFirst of [true, false]) {
      const resumed = new Transcript(() => 12_000)
      const history = s.stored.filter(message => message.role !== 'tool')
      if (historyFirst) resumed.history(history)
      resumed.apply({ kind: 'reset', state })
      if (!historyFirst) resumed.history(history)
      expect(firstTool(resumed)).toEqual(firstTool(replay))
      for (const event of s.events.slice(at)) resumed.apply(event)
      expect(firstTool(resumed)).toMatchObject({
        status: 'done',
        result: 'ok',
        startedAt: 0,
        finishedAt: 12_000,
      })
    }
  })

  test('duplicates, replays and resets give the clean transcript; history merges by id', () => {
    fc.assert(
      fc.property(
        fc.array(turnArb, { minLength: 1, maxLength: 4 }),
        fc.integer({ min: 1, max: 4 }),
        fc.array(noiseArb, { maxLength: 10 }),
        (turns, chunk, noise) => {
          const s = script(turns, chunk)
          const clean = run(s.events)
          const final = new Map(clean.rows().map(r => [r.id, r]))
          const noisy = new Transcript(() => 0)
          for (const event of deliver(s, noise)) {
            noisy.apply(event)
            // While it streams, a reply on screen is a prefix of its final text: nothing drawn twice.
            for (const row of noisy.rows()) {
              const end = final.get(row.id)
              if (row.kind === 'assistant' && end?.kind === 'assistant') {
                expect(end.text.startsWith(row.text)).toBe(true)
                expect(end.reasoning.startsWith(row.reasoning)).toBe(true)
              }
            }
          }
          expect(view(noisy.rows())).toEqual(view(clean.rows()))
          noisy.history(s.stored)
          expect(view(noisy.rows())).toEqual(view(clean.rows()))
          const resumed = new Transcript(() => 0)
          resumed.history(s.stored)
          expect(view(resumed.rows(), false)).toEqual(view(clean.rows(), false))
        },
      ),
      { numRuns: 1500 },
    )
  })

  test('each prompt shows once and each reply once, whatever the texts', () => {
    fc.assert(
      fc.property(
        fc.array(turnArb, { minLength: 1, maxLength: 4 }),
        fc.array(noiseArb, { maxLength: 10 }),
        (turns, noise) => {
          const s = script(turns, 2)
          const rows = run(deliver(s, noise)).rows()
          expect(rows.filter(r => r.kind === 'user').length).toBe(turns.length)
          expect(rows.filter(r => r.kind === 'assistant').length).toBe(
            turns.reduce((n, t) => n + t.replies.length, 0),
          )
        },
      ),
      { numRuns: 500 },
    )
  })

  test('the optimistic row drawn at Enter becomes the stored row', () => {
    const store = new Transcript(() => 0)
    store.submit('r0', 'hi')
    const s = script(
      [{ prompt: 'hi', replies: [{ reasoning: '', text: 'Done.', tools: [] }], interrupted: false }],
      3,
    )
    for (const event of s.events) store.apply(event)
    expect(store.rows().map(r => [r.kind, r.id])).toEqual([
      ['user', 'r0'],
      ['assistant', 'm0_0'],
    ])
  })

  test('counterexample from main: a stored reply equal to an earlier reply is kept (c1.ts)', () => {
    const turns: Turn[] = [
      { prompt: 'hi', replies: [{ reasoning: '', text: 'Done.', tools: [] }], interrupted: false },
      { prompt: 'hi', replies: [{ reasoning: '', text: 'Done.', tools: [] }], interrupted: false },
    ]
    const s = script(turns, 2)
    const store = run(s.events)
    store.history(s.stored.slice(0, 3)) // a stale page: turn 2's prompt but not its reply
    expect(store.rows().map(r => (r.kind === 'note' ? '' : r.text))).toEqual(['hi', 'Done.', 'hi', 'Done.'])
  })
})
