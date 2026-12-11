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
  }
}

const OPTIONS = {
  width: 60,
  theme: NIGHT,
  density: 'comfortable' as const,
  toolLines: 3,
  expanded: new Set<string>(),
}
const NO_LIVE = { tool: () => undefined, calls: () => [] }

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
          const sorted = [...ids].sort()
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
