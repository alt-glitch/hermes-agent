/**
 * Live output of a running background process (`process.output`, core R2) reaches the value every view draws
 * from: placed by offset (a repeat adds nothing, a chunk past what is held restarts the tail), the newest 2,000
 * characters kept, counted in code points as the server counts, and never undone by an older value.
 */
import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { parseId, SessionActivity, type Activity, type OutputChunk, type Process } from '@hermes/wire'

const SESSION = parseId('SessionId', 'chat')
const PROC = parseId('ProcId', 'proc_000000000001')
if (SESSION === null || PROC === null) throw new Error('bad id')

function value(seen: number, tail: string): Process {
  return {
    id: PROC as NonNullable<typeof PROC>,
    command: 'python -m http.server',
    cwd: '/w',
    backend: 'local',
    pty: false,
    started_by: { session: 'chat', turn: 1, call: null, via: 'terminal' },
    started_at: 1,
    notify: false,
    heartbeat_s: 0,
    persist: false,
    state: { kind: 'running', since: 1 },
    output: { seen, kept: seen, tail, tail_cut: 0, truncated: false, receipt: null, read: false },
    watch: { patterns: [], hits: 0, off: null },
    reattached_at: null,
  }
}

function track(): { activity: SessionActivity; last: () => Process | undefined } {
  let now: Activity = { processes: [], delegations: [] }
  const activity = new SessionActivity(SESSION as NonNullable<typeof SESSION>, v => {
    now = v
  })
  return { activity, last: () => now.processes[0] }
}

const chunk = (offset: number, text: string, done = false): OutputChunk => ({
  process: PROC as NonNullable<typeof PROC>,
  offset,
  next: offset + [...text].length,
  text,
  gap: false,
  done,
})

test("a running process's output grows as it prints, with no state change in between", () => {
  const { activity, last } = track()
  activity.receive({ kind: 'process.changed', process: value(0, '') })
  activity.receive({ kind: 'process.output', chunk: chunk(0, 'serving on 127.0.0.1:8765\n') })
  expect(last()?.output.tail).toBe('serving on 127.0.0.1:8765\n')
  expect(last()?.output.seen).toBe(26)
  // A repeat adds nothing; an overlap adds only what is new.
  activity.receive({ kind: 'process.output', chunk: chunk(0, 'serving on 127.0.0.1:8765\n') })
  activity.receive({ kind: 'process.output', chunk: chunk(11, '127.0.0.1:8765\nGET / 200\n') })
  expect(last()?.output.tail).toBe('serving on 127.0.0.1:8765\nGET / 200\n')
  // An older value (its state was last sent before the output) does not take the output back.
  activity.receive({ kind: 'process.changed', process: value(0, '') })
  expect(last()?.output.tail).toBe('serving on 127.0.0.1:8765\nGET / 200\n')
  // A newer value wins.
  activity.receive({ kind: 'process.changed', process: value(100, 'the server says this') })
  expect(last()?.output.tail).toBe('the server says this')
})

test('chunks in any order and repeats give the tail of what was printed, by code point', () => {
  fc.assert(
    fc.property(
      fc.array(fc.string({ unit: 'grapheme', maxLength: 300 }), { minLength: 1, maxLength: 20 }),
      fc.array(fc.nat(), { maxLength: 10 }),
      (pieces, repeats) => {
        const { activity, last } = track()
        activity.receive({ kind: 'process.changed', process: value(0, '') })
        let at = 0
        const chunks = pieces.map(p => {
          const c = chunk(at, p)
          at = c.next
          return c
        })
        chunks.forEach((c, i) => {
          activity.receive({ kind: 'process.output', chunk: c })
          // A repeat of a chunk already sent (a re-follow replays): it adds nothing.
          const again = chunks[(repeats[i % Math.max(1, repeats.length)] ?? 0) % (i + 1)]
          if (again !== undefined && repeats.length > 0)
            activity.receive({ kind: 'process.output', chunk: again })
        })
        const printed = [...pieces.join('')]
        if (printed.length === 0) return
        expect(last()?.output.seen).toBe(printed.length)
        expect(last()?.output.tail).toBe(printed.slice(-2000).join(''))
      },
    ),
    { numRuns: 200 },
  )
})

test('a chunk past what is held (some was missed) starts the tail again from it', () => {
  const { activity, last } = track()
  activity.receive({ kind: 'process.changed', process: value(5, 'first') })
  activity.receive({ kind: 'process.output', chunk: chunk(40, 'later line\n') })
  expect(last()?.output.tail).toBe('later line\n')
  expect(last()?.output.seen).toBe(51)
})
