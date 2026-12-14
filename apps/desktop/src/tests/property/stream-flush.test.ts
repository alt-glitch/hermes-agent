/**
 * The thread's view of a streaming transcript (conversation/stream-flush.ts) keeps main's pace
 * (use-message-stream/utils.ts): while a turn runs, at most one redraw per 40 ms, stretched to three
 * times the last redraw's cost and capped at 250 ms; a settled transcript draws at once.
 */

import { afterEach, beforeEach, expect, jest, test } from 'bun:test'

import { MAX_STREAM_FLUSH_GAP_MS, STREAM_FLUSH_MS, streamFlushed } from '../../conversation/stream-flush'
import { createStore } from '../../core/store'
import type { Transcript } from '../../transcript/types'

beforeEach(() => jest.useFakeTimers())
afterEach(() => jest.useRealTimers())

/** A transcript stand-in: only `turn` matters to the pace. */
const state = (running: boolean, text: string) =>
  ({ turn: running ? { id: 't' } : null, text }) as unknown as Transcript

const text = (value: Transcript) => (value as unknown as { text: string }).text

const rig = () => {
  let clock = 1_000
  const source = createStore(state(false, ''))
  const view = streamFlushed(source, () => clock)
  const seen: string[] = []
  view.subscribe(() => seen.push(text(view.get())))
  const advance = (ms: number) => {
    clock += ms
    jest.advanceTimersByTime(ms)
  }
  return { source, view, seen, advance, tick: (ms: number) => (clock += ms) }
}

test('the first delta after quiet draws on the next tick; the ones after it coalesce to one per 40 ms', () => {
  const { source, seen, advance } = rig()
  source.set(state(true, 'a'))
  expect(seen).toEqual([])
  advance(0)
  expect(seen).toEqual(['a'])
  advance(10)
  source.set(state(true, 'ab'))
  source.set(state(true, 'abc'))
  advance(STREAM_FLUSH_MS - 10 - 1)
  expect(seen).toEqual(['a'])
  advance(1)
  expect(seen).toEqual(['a', 'abc'])
})

test('a costly redraw stretches the gap to three times its cost, capped at 250 ms', () => {
  const { source, view, seen, advance, tick } = rig()
  source.set(state(true, 'a'))
  advance(STREAM_FLUSH_MS)
  tick(30)
  view.drawn()
  source.set(state(true, 'ab'))
  advance(60 - 1)
  expect(seen).toEqual(['a'])
  advance(1)
  expect(seen).toEqual(['a', 'ab'])
  // 100 ms to draw: three times that is 300, capped at 250 from the last flush.
  tick(100)
  view.drawn()
  source.set(state(true, 'abc'))
  advance(MAX_STREAM_FLUSH_GAP_MS - 100 - 1)
  expect(seen).toEqual(['a', 'ab'])
  advance(1)
  expect(seen).toEqual(['a', 'ab', 'abc'])
})

test('the turn settling draws at once, with whatever was waiting', () => {
  const { source, seen, advance } = rig()
  source.set(state(true, 'a'))
  source.set(state(false, 'all'))
  expect(seen).toEqual(['all'])
  advance(STREAM_FLUSH_MS)
  expect(seen).toEqual(['all'])
})
