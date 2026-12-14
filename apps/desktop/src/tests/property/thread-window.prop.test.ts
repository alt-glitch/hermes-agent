/**
 * The windowed thread's turns (conversation/thread-window.ts), over conversations the model server
 * generates and history pages cut at any message: a turn is a prompt and what answers it, nothing is
 * lost or reordered by grouping, a whole turn keeps its identity when the page before it is read in
 * (what the list anchors the reader on), and keeping unchanged turns never changes what is drawn.
 */

import { expect, test } from 'bun:test'
import fc from 'fast-check'

import { project } from '../../conversation/project'
import { shareTurns, turnsOf } from '../../conversation/thread-window'
import type { Row, Status } from '../../transcript/types'
import { holds } from './support/holds'
import { conversation, simulate } from './support/server-model'

const settled: Status = {
  turn: null,
  request: null,
  running: false,
  phase: null,
  stopping: false,
  startedAt: null,
}
const turnsAt = (rows: readonly Row[]) => turnsOf(project(rows, settled))

const pages = fc.tuple(conversation, fc.nat()).map(([spec, at]) => {
  const rows = simulate(spec).expected
  return { rows, cut: rows.length === 0 ? 0 : at % rows.length }
})

test('grouping keeps every block in order, and each turn after the first opens with its prompt', () => {
  holds(
    fc.property(pages, ({ rows, cut }) => {
      for (const part of [rows, rows.slice(cut)]) {
        const blocks = project(part, settled)
        const turns = turnsOf(blocks)
        expect(turns.flatMap(turn => turn.blocks)).toEqual([...blocks])
        for (const turn of turns.slice(1)) expect(turn.blocks[0]?.kind).toBe('prompt')
        expect(turns.map(turn => turn.prompt)).toEqual(
          turns.map((_, i) => turns.slice(0, i + 1).filter(t => t.blocks[0]?.kind === 'prompt').length - 1),
        )
      }
    }),
    300,
  )
})

test('a whole turn keeps its key and its content when the page before it is read in', () => {
  holds(
    fc.property(pages, ({ rows, cut }) => {
      const full = new Map(turnsAt(rows).map(turn => [turn.key, turn]))
      for (const turn of turnsAt(rows.slice(cut))) {
        if (turn.blocks[0]?.kind !== 'prompt') continue
        expect(full.get(turn.key)?.blocks).toEqual(turn.blocks)
      }
    }),
    300,
  )
})

test('keeping unchanged turns draws the same thread, and keeps only turns that did not change', () => {
  holds(
    fc.property(pages, ({ rows, cut }) => {
      const before = turnsAt(rows.slice(cut))
      const after = turnsAt(rows)
      const shared = shareTurns(before, after)
      expect(shared).toEqual(after)
      const kept = new Set(before)
      for (const turn of shared) if (kept.has(turn)) expect(after.find(t => t.key === turn.key)).toEqual(turn)
      // A reply still streaming: the same turns, its last text shorter. That turn must be drawn again.
      const last = rows.findLastIndex(row => row.kind === 'assistant' && row.text.length > 0)
      const row = rows[last]
      if (row?.kind === 'assistant') {
        const streaming = rows.with(last, { ...row, text: row.text.slice(0, -1) })
        const mid = turnsAt(streaming)
        const next = shareTurns(mid, after)
        expect(next).toEqual(after)
        const changed = mid.filter((turn, i) => JSON.stringify(turn) !== JSON.stringify(after[i]))
        expect(changed.length).toBeGreaterThan(0)
        for (const turn of changed) expect(next).not.toContain(turn)
      }
      // Reading the same projection again keeps every turn.
      expect(shareTurns(after, turnsAt(rows)).every((turn, i) => turn === after[i])).toBe(true)
    }),
    300,
  )
})
