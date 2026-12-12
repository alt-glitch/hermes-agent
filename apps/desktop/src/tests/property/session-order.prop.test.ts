import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { isId } from '@hermes/wire'
import { rowKey } from '../../sessions/every-profile'
import { arrangeRows, orderFor, projectOrder } from '../../sessions/order'
import { sessionAt } from './support/server-model'
import { holds } from './support/holds'

const chat = (n: number, profile = 'default', last = 20) => {
  const id = 's' + n
  if (!isId('SessionId', id)) throw new Error('bad fixture id')
  return {
    kind: 'row' as const,
    item: { profile, session: { ...sessionAt(n, 1), id, last_active_at: last } },
  }
}

test('existing local, Portal and remote arrangements are limited to their own machine and profile', () => {
  const prefs = {
    'hermes.desktop.sessionOrder.manual': 'true',
    'hermes.desktop.sessionOrder': '["s1","s2"]',
    'hermes.desktop.portalSidebar.agentChatOrder.v1': JSON.stringify({
      '[null,"work"]': { at: 20000, ids: ['s2', 's1'] },
      '["remote","work"]': { at: 25000, ids: ['s1', 's2'] },
    }),
  }
  expect(orderFor(prefs, 'local', null).ids).toEqual(['local/default/s1', 'local/default/s2'])
  expect(orderFor(prefs, 'local', 'work').ids).toEqual(['local/work/s2', 'local/work/s1'])
  expect(orderFor(prefs, 'remote', 'work').ids).toEqual(['remote/work/s1', 'remote/work/s2'])
  expect(orderFor(prefs, 'remote', null).ids).toEqual([])
  expect(orderFor(prefs, 'remote', 'default').ids).toEqual([])
  const rows = [chat(3, 'work', 22), chat(1, 'work'), chat(2, 'work'), chat(4, 'work', 19)]
  const ordered = arrangeRows(rows, 'local', orderFor(prefs, 'local', 'work'))
  expect(ordered.entries.map(entry => String(entry.item.session.id))).toEqual(['s3', 's2', 's1', 's4'])
})

test('dragging ranks siblings without moving a divider, fresh arrival, or another agent’s namesake', () => {
  holds(
    fc.property(fc.integer({ min: 3, max: 36 }), fc.nat(80), (n, offset) => {
      const middle = offset % n
      const first = Array.from({ length: n }, (_, i) => chat(i))
      const second = first.map((_, i) => chat(i, 'work'))
      const divider = { kind: 'divider' as const }
      const rows = [...first.slice(0, middle), divider, ...first.slice(middle), divider, ...second]
      const ids = first.map(row => rowKey('local', row.item)).toReversed()
      const { entries } = arrangeRows(rows, 'local', { ids, at: 0 })
      expect(entries).toEqual([
        ...first.slice(0, middle).toReversed(),
        divider,
        ...first.slice(middle).toReversed(),
        divider,
        ...second,
      ])
    }),
    100,
  )
})

test('project order preserves hidden slots, isolates owners and ignores malformed or stale moves', () => {
  const raw = JSON.stringify({
    '[null,"default"]': ['a', null, 'hidden', 'a', 'b'],
    '["remote","default"]': ['b', 'a'],
    '[null,"work"]': ['new', 'a'],
  })
  const ids = ['b', 'a', 'new']
  const { visible, change } = projectOrder(raw, 'local', 'default', ids)
  expect(visible).toEqual(['a', 'b', 'new'])
  expect(change('unknown', 'a')).toBeUndefined()
  expect(change('a', 'hidden')).toBeUndefined()
  expect(change('a', 'a')).toBeUndefined()
  expect(change('new', undefined)).toBeUndefined()
  const saved = change('a', 'b')
  expect(projectOrder(saved, 'local', 'default', ['hidden', ...ids]).visible).toEqual([
    'b',
    'hidden',
    'a',
    'new',
  ])
  expect(projectOrder(saved, 'remote', 'default', ids).visible).toEqual(ids)
  expect(projectOrder(saved, 'local', 'work', ids).visible).toEqual(['new', 'a', 'b'])
  expect(projectOrder('incomplete', 'local', 'default', ids).visible).toEqual(ids)
})

test('a dragged project takes the target position and leaves every other pair in order', () => {
  holds(
    fc.property(
      fc.uniqueArray(fc.nat(), { minLength: 2, maxLength: 25 }),
      fc.nat(),
      fc.nat(),
      (list, a, b) => {
        const ids = list.map(String)
        const source = a % ids.length
        const target = (source + 1 + (b % (ids.length - 1))) % ids.length
        const id = String(list[source])
        const changed = projectOrder(undefined, 'local', 'default', ids).change(id, ids[target])
        const { visible } = projectOrder(changed, 'local', 'default', ids.toReversed())
        expect(visible[target]).toBe(id)
        expect(visible.filter(v => v !== id)).toEqual(ids.filter(v => v !== id))
      },
    ),
    100,
  )
})
