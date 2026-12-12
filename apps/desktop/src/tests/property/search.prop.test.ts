import { expect, test } from 'bun:test'
import { isId, type Cursor, type Session } from '@hermes/wire'
import fc from 'fast-check'

import { mergeSearch, searchPages } from '../../sessions/search'
import { holds } from './support/holds'
import { sessionAt } from './support/server-model'

const chat = (n: number): Session => {
  const id = String(n)
  if (!isId('SessionId', id)) throw new Error('bad fixture id')
  return { ...sessionAt(n, 1), id }
}

test('overlapping hits and local results keep server order and the freshest title once', () => {
  const ids = fc.array(fc.nat(15))
  holds(
    fc.property(ids, ids, (server, loaded) => {
      const current = loaded.map(n => ({ ...chat(n), title: 'Edited title' }))
      const rows = mergeSearch(current, 'EDITED', server.map(chat))
      expect(rows.map(row => String(row.id))).toEqual([...new Set([...server, ...loaded])].map(String))
      for (const row of rows) expect(row.title === 'Edited title').toBe(loaded.includes(Number(row.id)))
    }),
    100,
  )
})

test('rapid clicks, a failed second page, retry, then end of results', async () => {
  const next = 'second-page'
  if (!isId('Cursor', next)) throw new Error('bad fixture cursor')
  const calls: (Cursor | null)[] = []
  const pages = searchPages(async after => {
    calls.push(after)
    if (calls.length === 2) throw new Error('connection dropped')
    return {
      rows: [{ session: chat(after ? 2 : 1), live: false, match: null }],
      used: 'words',
      took_ms: 0,
      next: after ? null : next,
    }
  })
  await Promise.all([pages.more(), pages.more()])
  await pages.more()
  expect(pages.state.get().status).toBe('failed')
  expect(pages.state.get().rows).toEqual([chat(1)])
  await pages.more()
  await pages.more()
  expect(pages.state.get().rows).toEqual([chat(1), chat(2)])
  expect(calls).toEqual([null, next, next])
})

test('a row removed or archived from search stays gone when the outstanding query completes', async () => {
  const held = Promise.withResolvers<void>()
  let number = 0
  const pages = searchPages(async () => {
    const old = ++number === 1
    if (old) await held.promise
    return {
      rows: [{ session: chat(old ? 1 : 2), live: false, match: null }],
      used: 'words',
      took_ms: 0,
      next: null,
    }
  }, 'work')
  const original = pages.more()
  await pages.refresh()
  held.resolve()
  await original
  expect(pages.state.get().rows).toEqual([chat(2)])
})
