/**
 * The new UI's transcript (`src/transcript`), driven directly.
 * - T2 (desktop-tui-state.md): text deltas written at offsets give the same text whatever duplicates
 *   and replays the stream carries.
 * - T1: pages that overlap or arrive twice give each message once, in store order.
 * - The anchor law (plans/terminal.md section 5): when older pages arrive above, the rows on screen
 *   do not move.
 */
import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import { parseId, type Message, type MessageId } from '@hermes/wire'
import { epilogue, nthReply } from '../../src/run/answers'
import { SessionState } from '../../src/state/session'
import { TranscriptStore } from '../../src/transcript/store'
import { Viewport } from '../../src/transcript/viewport'
import { NIGHT } from '../../src/views/palette'

function id(n: number): MessageId {
  const m = parseId('MessageId', `m${String(n).padStart(5, '0')}`)
  if (m === null) throw new Error('bad id')
  return m
}

function message(n: number, words: number): Message {
  return {
    id: id(n),
    role: n % 2 === 0 ? 'user' : 'assistant',
    parts: [{ kind: 'text', text: Array.from({ length: words }, (_, i) => `w${n}-${i}`).join(' ') }],
    created_at: n,
    display_kind: null,
    widget: null,
  }
}

const OPTIONS = {
  width: 60,
  theme: NIGHT,
  density: 'comfortable' as const,
  toolLines: 3,
  expanded: new Set<string>(),
}
const NO_LIVE = { tool: () => undefined, calls: () => [], delegated: () => undefined }

test('quitting before commit leaves the visible reply, never reasoning or a duplicate', () => {
  const store = new TranscriptStore()
  store.commit(message(0, 1))
  store.write(id(1), 'reasoning', 0, 'private reasoning')
  expect(epilogue(store)).toBe('❯ w0-0\n')
  store.write(id(1), 'text', 0, 'visible now')
  expect(epilogue(store)).toBe('❯ w0-0\n\nvisible now\n')
  expect(nthReply(store, 1)).toBeNull()
  store.commit(message(1, 1))
  expect(epilogue(store)).toBe('❯ w0-0\n\nw1-0\n')
  expect(nthReply(store, 1)).toBe('w1-0')
})

describe('the new transcript', () => {
  test('T2: deltas at offsets, with duplicates and replays, give the sent text', () => {
    fc.assert(
      fc.property(
        fc.array(fc.string({ minLength: 1, maxLength: 6 }), { minLength: 1, maxLength: 30 }),
        fc.array(fc.nat(), { maxLength: 40 }),
        (chunks, replays) => {
          const store = new TranscriptStore()
          const deltas: [number, string][] = []
          let offset = 0
          for (const c of chunks) {
            deltas.push([offset, c])
            offset += c.length
          }
          const stream: [number, string][] = []
          deltas.forEach((d, i) => {
            stream.push(d)
            for (const r of replays)
              if (r % deltas.length <= i && r % 3 === 0) stream.push(deltas[r % deltas.length] ?? d)
          })
          for (const [at, text] of stream) store.write(id(1), 'text', at, text)
          expect(store.liveOf(id(1))?.text).toBe(chunks.join(''))
        },
      ),
      // found by the broken variant that concatenates deltas (_refs/tmp/terminal/broken/t2-concatenate.log)
      { examples: [[[' '], [0]]] },
    )
  })

  test('T1: pages fetched before the oldest, some delivered twice, give each message once, in order', () => {
    fc.assert(
      fc.property(
        fc.integer({ min: 1, max: 60 }),
        fc.array(fc.tuple(fc.integer({ min: 1, max: 20 }), fc.boolean()), { maxLength: 8 }),
        (total, pages) => {
          const all = Array.from({ length: total }, (_, i) => message(i, 3))
          const store = new TranscriptStore()
          store.addPage(all.slice(Math.max(0, total - 10)), total > 10, false)
          let lastPage = all.slice(Math.max(0, total - 10))
          for (const [size, again] of pages) {
            if (again) store.addPage(lastPage, true, true) // a replayed answer to the same request
            const oldest = store.count === 0 ? total : Number((store.idAt(0) ?? 'm0').slice(1))
            lastPage = all.slice(Math.max(0, oldest - size), oldest)
            store.addPage(lastPage, oldest - size > 0, true)
          }
          const ids = Array.from({ length: store.count }, (_, i) => store.idAt(i))
          expect(new Set(ids).size).toBe(ids.length)
          const sorted = ids.toSorted()
          expect(ids).toEqual(sorted)
        },
      ),
    )
  })

  test('anchor law: older pages arriving above do not move the rows on screen', () => {
    fc.assert(
      fc.property(
        fc.integer({ min: 40, max: 120 }),
        fc.integer({ min: 1, max: 30 }),
        fc.integer({ min: 1, max: 60 }),
        (total, page, scroll) => {
          const all = Array.from({ length: total }, (_, i) => message(i, 5 + (i % 17) * 7))
          const store = new TranscriptStore()
          const first = Math.max(0, total - page)
          store.addPage(all.slice(first), first > 0, false)
          const vp = new Viewport(store, NO_LIVE)
          vp.window(20, OPTIONS, 'k')
          vp.scroll(scroll, 20, OPTIONS, 'k')
          const before = vp.window(20, OPTIONS, 'k').rows.map(r => r.map(s => s.text).join(''))
          store.addPage(all.slice(0, first), false, true)
          const after = vp.window(20, OPTIONS, 'k').rows.map(r => r.map(s => s.text).join(''))
          // every row that was on screen is still there, at the same place
          before.forEach((row, i) => {
            if (row !== '') expect(after[i]).toBe(row)
          })
        },
      ),
      // found by the broken variant that keeps a row index (_refs/tmp/terminal/broken/anchor-as-index.log)
      { examples: [[40, 5, 1]] },
    )
  })
})

test('a reused tool id shows the outcome of its own message, across pages and rewind', () => {
  const call = parseId('ToolCallId', 'call-1')
  if (call === null) throw new Error('bad call id')
  const pair = (n: number, refused: boolean): [Message, Message] => [
    {
      ...message(n, 0),
      role: 'assistant',
      parts: [{ kind: 'tool_call', name: 'terminal', call, arguments: '{}' }],
    },
    {
      ...message(n + 1, 0),
      role: 'tool',
      parts: [
        {
          kind: 'tool_result',
          edits: [],
          name: 'terminal',
          call,
          content: refused ? 'first denied' : 'second allowed',
          is_error: refused,
          end: refused ? 'refused' : 'succeeded',
          ending: null,
        },
      ],
    },
  ]
  const store = new TranscriptStore()
  const vp = new Viewport(store, NO_LIVE)
  const rendered = (index: number) =>
    vp
      .rowsOf(index, OPTIONS, 'k')
      .map(row => row.map(span => span.text).join(''))
      .join('\n')
  const first = pair(1, true)
  const second = pair(3, false)
  store.addPage(second, true, false)
  store.addPage(first, false, true)
  expect(rendered(0)).toContain('refused')
  expect(rendered(0)).toContain('first denied')
  expect(rendered(2)).toContain('second allowed')
  expect(rendered(2)).not.toContain('refused')
  store.remove(second.map(m => m.id))
  expect(rendered(0)).toContain('first denied')
  store.commit({ ...second[0], id: id(5) })
  expect(rendered(2)).not.toContain('first denied')
})

test('a live tool reusing an id cannot change a previous reply', () => {
  const call = parseId('ToolCallId', 'reused')
  const turn = parseId('TurnId', 'a')
  const session = parseId('SessionId', 'chat')
  if (!session || !turn || !call) throw new Error('bad id')
  const state = new SessionState(session)
  const vp = new Viewport(state.store, {
    tool: key => state.tool(key, 2),
    calls: key => state.callsOf(key),
    delegated: key => state.delegated(key, 2),
  })
  for (const n of [1, 3]) {
    state.store.commit({
      ...message(n, 0),
      parts: [{ kind: 'tool_call', call, name: 'terminal', arguments: '{}' }],
    })
    state.apply(
      {
        kind: 'tool.started',
        message: id(n),
        turn,
        call,
        name: 'terminal',
        arguments: '{}',
        labels: [],
        preview: null,
        started_at: 1,
      },
      1,
    )
    if (n === 1) {
      state.store.commit({
        ...message(2, 0),
        role: 'tool',
        parts: [
          {
            kind: 'tool_result',
            edits: [],
            name: 'terminal',
            call,
            content: 'blocked',
            end: 'refused',
            ending: null,
            is_error: true,
          },
        ],
      })
      state.apply(
        {
          kind: 'tool.finished',
          call,
          end: 'refused',
          is_error: true,
          result: id(2),
          duration_s: 0.1,
          refused_by: 'person',
        },
        1.1,
      )
    }
  }
  expect(state.callsOf(id(3))).toHaveLength(1)
  const line = (n: number) =>
    vp
      .rowsOf(n, OPTIONS, 'k')
      .flatMap(row => row.map(span => span.text))
      .join('')
  // The one mark vocabulary (designer SPEC §0.2): refused is ⊘, a running call spins.
  expect(line(0)).toContain('⊘')
  expect(line(0)).toContain('refused')
  expect(line(2)).toMatch(/[◐◓◑◒]/)
  expect(line(2)).not.toContain('blocked')
})

test('a call waiting behind an earlier one of its step is queued, and an interrupted turn says it never ran', () => {
  const [first, second] = [parseId('ToolCallId', 'slow'), parseId('ToolCallId', 'next')]
  const turn = parseId('TurnId', 't1')
  const request = parseId('RequestId', 'r1')
  const session = parseId('SessionId', 'chat')
  if (!session || !turn || !first || !second || !request) throw new Error('bad id')
  const state = new SessionState(session)
  const vp = new Viewport(state.store, {
    tool: key => state.tool(key, 5),
    calls: key => state.callsOf(key),
    delegated: key => state.delegated(key, 5),
    ended: key => state.endOf(key),
  })
  state.apply({ kind: 'turn.started', turn, request, message: message(0, 3) }, 1)
  const step: Message = {
    ...message(1, 0),
    parts: [
      { kind: 'tool_call', call: first, name: 'terminal', arguments: '{"command": "sleep 25"}' },
      { kind: 'tool_call', call: second, name: 'read_file', arguments: '{"path": "/etc/hostname"}' },
    ],
  }
  state.apply({ kind: 'message.committed', message: step, turn }, 2)
  state.apply(
    {
      kind: 'tool.started',
      message: id(1),
      turn,
      call: first,
      name: 'terminal',
      arguments: '{"command": "sleep 25"}',
      labels: [],
      preview: null,
      started_at: 2,
    },
    2,
  )
  const rows = () => vp.rowsOf(1, OPTIONS, String(state.store.revision)).map(r => r.map(s => s.text).join(''))
  const waiting = rows()
  expect(waiting.find(l => l.includes('read_file'))).toMatch(/◌ read_file \/etc\/hostname\s+queued/)
  expect(waiting.join('\n')).not.toContain('no result')
  expect(state.running().map(r => r.name)).toEqual(['terminal'])
  const usage = {
    input_tokens: 0,
    output_tokens: 0,
    cache_read_tokens: 0,
    cache_write_tokens: 0,
    reasoning_tokens: 0,
    api_calls: 1,
    cost_usd: null,
    context_tokens: 0,
    prompt_tokens: 0,
    model_seconds: 0,
  }
  state.apply(
    {
      kind: 'turn.finished',
      turn,
      request,
      outcome: 'interrupted',
      error: null,
      failure: null,
      stopped_by: 'user',
      withheld: false,
      usage,
    },
    4,
  )
  const after = rows()
  expect(after.find(l => l.includes('terminal'))).toMatch(/■ terminal \$ sleep 25\s+interrupted/)
  expect(after.find(l => l.includes('read_file'))).toMatch(
    /■ read_file \/etc\/hostname\s+not run \(turn stopped\)/,
  )
  // The turn's last row says how it ended (SPEC §7.2), once, under its last message; the count is of the call
  // that ran, not the one that never started.
  expect(after.at(-1)).toBe('  ■ stopped by you · 3.0s')
  expect(after.filter(l => l.includes('stopped by you'))).toHaveLength(1)
  expect(rows().at(-1)).toBe('  ■ stopped by you · 3.0s')
})

test('a background process is drawn under the call that started it, never another run of its command', () => {
  const session = parseId('SessionId', 'chat')
  const calls = ['call_a', 'call_b', 'call_c'].map(c => parseId('ToolCallId', c))
  const ids = ['proc_00000000000a', 'proc_00000000000b'].map(p => parseId('ProcId', p))
  const [a, b, c] = calls
  const [pa, pb] = ids
  if (!session || !a || !b || !c || !pa || !pb) throw new Error('bad id')
  const state = new SessionState(session)
  const run = (proc: typeof pa, call: typeof a | null, at: number) => ({
    id: proc,
    command: 'npm run dev',
    cwd: '/w',
    backend: 'local' as const,
    pty: false,
    started_by: { session: 'chat', turn: 1, call, via: 'terminal' as const },
    started_at: at,
    notify: false,
    heartbeat_s: 0,
    persist: false,
    state: { kind: 'running' as const, since: at },
    output: { seen: 0, kept: 0, tail: '', tail_cut: 0, truncated: false, receipt: null, read: false },
    watch: { patterns: [], hits: 0, off: null },
    reattached_at: null,
  })
  // Two runs of one command; the later one started first (start times say nothing about which call it was).
  state.work.receive({ kind: 'process.changed', process: run(pa, b, 100) })
  state.work.receive({ kind: 'process.changed', process: run(pb, a, 50) })
  expect(state.processOf(a)?.id).toBe(pb)
  expect(state.processOf(b)?.id).toBe(pa)
  // A call that started no process (a foreground run of the same command) draws none.
  expect(state.processOf(c)).toBeUndefined()
})
