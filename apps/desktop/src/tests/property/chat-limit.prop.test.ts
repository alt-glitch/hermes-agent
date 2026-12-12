import { expect, test } from 'bun:test'
import { parseId } from '@hermes/wire'
import fc from 'fast-check'
import { chatLimits, moreChats, chatSelection, visibleChats, visits } from '../../sessions/chat-limit'
import { moveShown } from '../../sessions/order'
import { holds } from './support/holds'
import { sessionAt } from './support/server-model'

const id = (index: number) => {
  const value = parseId('SessionId', String(index))
  if (!value) throw new Error('invalid synthetic chat')
  return value
}

test('taller layouts never reduce the chat window or leave a lone hidden chat', () => {
  holds(
    fc.property(fc.array(fc.nat(140), { maxLength: 12 }), fc.nat(400), (counts, rows) => {
      const agents = counts.map((count, index) => ({ name: String(index), count, more: false }))
      const limits = chatLimits(rows, agents, '1')
      const more = chatLimits(rows + 1, agents, '1')
      for (const { name, count } of agents) {
        const visible = limits.get(name) ?? -1
        expect(visible).toBeGreaterThanOrEqual(3)
        expect(visible).toBeLessThanOrEqual(Math.max(3, count))
        expect(count - visible).not.toBe(1)
        expect(more.get(name) ?? -1).toBeGreaterThanOrEqual(visible)
      }
    }),
    120,
  )
})

test('the active agent takes the first spare row while short lists release unused slots', () => {
  const agents = [40, 1, 40].map((count, n) => ({ name: String(n), count, more: false }))
  expect([...chatLimits(10, agents, '2').values()]).toEqual([3, 3, 4])
  expect([...chatLimits(120, agents, '2').values()]).toEqual([40, 3, 40])
  expect([10, 11, 12, 13, 50].map(moreChats)).toEqual([10, 11, 12, 10, 10])
})

test('a selected branch or working child keeps its cluster, while only two recent unread chats can rise', () => {
  const now = 1_800_000_000_000
  const item = (index: number) => ({
    profile: 'work',
    session: {
      ...sessionAt(index, 1),
      id: id(index),
      unread: index >= 3 && index <= 6,
      last_active_at: now / 1000 - (index === 3 ? 86_401 : 1),
    },
  })
  const rows = Array.from({ length: 10 }, (_, index) => ({ item: item(index), branches: [item(index + 10)] }))
  const opened = rows.find(row => chatSelection(row, id(18)))?.item.session.id ?? null
  expect([...visibleChats(rows, 3, opened, [], new Map([[id(19), 'working']]), now)]).toEqual(
    [0, 1, 2, 4, 5, 8, 9].map(id),
  )
})

test('remember only two choices beyond the fold, and forget the selection held by Show less after leaving', () => {
  const past = new Set([4, 5, 6].map(id))
  const first = visits({ held: null, recent: [id(5), id(4)] }, id(6), past)
  expect(first.recent).toEqual([id(6), id(5)])
  expect(visits(first, id(5), past).recent).toEqual([id(5), id(6)])
  const collapsed = visits({ held: id(6), recent: [] }, id(6), past)
  expect(collapsed).toEqual({ held: id(6), recent: [] })
  expect(visits(collapsed, id(1), past)).toEqual({ held: null, recent: [] })
})

test('a drag onto a lifted row leaves hidden slots untouched', () => {
  expect(moveShown(['1', '2', '3', '4', '5', '6'], '1', '6', new Set(['1', '2', '3', '6']))).toEqual([
    '2',
    '3',
    '6',
    '4',
    '5',
    '1',
  ])
})
