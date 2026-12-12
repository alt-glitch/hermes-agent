import { expect, test } from 'bun:test'
import type { BoardCursor, BoardDelta, BoardNotice } from '@hermes/wire'
import { createBoardReader } from '../../kanban/events'

const notice = (id: number): BoardNotice => ({ id, kind: 'completed', task: 'task', title: 'Done' })
const cursor = (event: number, instance = 'a'): BoardCursor => ({ event, instance })
const page = (event: number, ids: number[] = [], more = false): BoardDelta => ({
  cursor: cursor(event),
  notices: ids.map(notice),
  changed: !!ids.length,
  more,
})

test('reconnecting after a heartbeat resumes from the last acknowledged cursor and skips replayed events', async () => {
  const watch = createBoardReader()
  const seen: number[] = []
  const start = watch(
    'local',
    'maker',
    'ops',
    async () => page(5, [1, 2]),
    events => seen.push(...events.map(n => n.id)),
  )
  expect(await start.poll()).toBe(false)
  expect(seen).toEqual([])
  const heartbeat = watch(
    'local',
    'maker',
    'ops',
    async last => {
      expect(last).toEqual(cursor(5))
      return page(6)
    },
    () => {
      throw new Error('heartbeat should not refresh board')
    },
  )
  await heartbeat.poll()
  const disconnected = watch(
    'local',
    'maker',
    'ops',
    async () => {
      throw new Error('offline')
    },
    () => {},
  )
  await expect(disconnected.poll()).rejects.toThrow('offline')
  const resumed = watch(
    'local',
    'maker',
    'ops',
    async last => {
      expect(last).toEqual(cursor(6))
      return page(9, [5, 6, 8, 9, 10], true)
    },
    events => seen.push(...events.map(n => n.id)),
  )
  expect(await resumed.poll()).toBe(true)
  expect(seen).toEqual([8, 9])
})

test('connection, profile or board changes isolate cursors and discard a late response', async () => {
  const watch = createBoardReader()
  const seen: number[] = []
  const changed = (events: readonly BoardNotice[]) => seen.push(...events.map(n => n.id))
  const initial = watch('local', 'maker', 'ops', async () => page(4), changed)
  await initial.poll()
  const pending = Promise.withResolvers<BoardDelta>()
  const leaving = watch('local', 'maker', 'ops', async () => pending.promise, changed)
  const read = leaving.poll()
  const fresh = async (last: BoardCursor | null) => {
    expect(last).toBeNull()
    return page(321, [320])
  }
  await watch('local', 'maker', 'inbox', fresh, changed).poll()
  await watch('local', 'review', 'ops', fresh, changed).poll()
  await watch('remote', 'maker', 'ops', fresh, changed).poll()
  pending.resolve(page(8, [7]))
  await read
  expect(seen).toEqual([])
  await watch(
    'local',
    'maker',
    'ops',
    async last => {
      expect(last).toEqual(cursor(4))
      return page(8, [7])
    },
    changed,
  ).poll()
  expect(seen).toEqual([7])
  const replaced = watch(
    'local',
    'maker',
    'ops',
    async () => ({ ...page(2, [2]), cursor: cursor(2, 'other') }),
    changed,
  )
  await replaced.poll()
  expect(seen).toEqual([7])
  replaced.close()
  await replaced.poll()
  expect(seen).toEqual([7])
})
