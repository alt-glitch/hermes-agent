import { expect, test } from 'bun:test'
import { isId, parseId, type Cursor, type Message, type Session } from '@hermes/wire'
import fc from 'fast-check'
import { renderToStaticMarkup } from 'react-dom/server'

import { readToMessage } from '../../conversation/search-target'
import { createStore } from '../../core/store'
import { highlighted } from '../../sessions/card'
import { mergeSearch, searchPages } from '../../sessions/search'
import { emptyTranscript, receivePage } from '../../transcript/reduce'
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

const stored = (i: number): Message => {
  const id = parseId('MessageId', 'message-' + i)
  if (!id) throw new Error('invalid fixture')
  return { id, role: 'user', created_at: i, parts: [], display_kind: null, widget: null }
}

test('the newest message match survives a local title edit without replacing the local preview', async () => {
  const match = {
    kind: 'message' as const,
    message: stored(7).id,
    role: 'user' as const,
    snippet: '🎨 alpha <img>',
    ranges: [
      { start: 2, end: 4 },
      { start: 2, end: 7 },
    ],
    hits: 1,
    at: 10,
  }
  const pages = searchPages(async () => ({
    rows: [{ live: false, session: chat(2), match }],
    used: 'words',
    next: null,
    took_ms: 0,
  }))
  await pages.refresh()
  const { rows } = pages.state.get()
  expect(rows[0]?.title).toBe('turn 2')
  expect(rows[0]?.preview).toBe(match.snippet)
  const local = { ...chat(2), title: 'Alpha plan', preview: 'First prompt' }
  expect(mergeSearch([local], 'alpha', rows)).toEqual([{ ...local, match }])
  expect(renderToStaticMarkup(highlighted(local.title, match))).toBe(local.title)
  const preview = renderToStaticMarkup(highlighted(match.snippet, match))
  expect(preview.replaceAll(/<\/?mark[^>]*>/gu, '')).toBe('🎨 alpha &lt;img&gt;')
  expect(preview.startsWith('🎨 <mark')).toBe(true)
})

test('paging to a search hit stops on the exact page, a cancellation or a cursor that stopped advancing', async () => {
  const transcript = createStore(emptyTranscript(chat(4).id))
  let remaining = 12
  const older = async () => {
    const { generation, runs } = transcript.get()
    const before = runs[0]?.ids[0] ?? null
    remaining -= 2
    transcript.update(t =>
      receivePage(
        t,
        { generation, before },
        {
          messages: [stored(remaining), stored(remaining + 1)],
          more: remaining > 0,
        },
      ),
    )
  }
  const live = { ready: older(), transcript, older }
  expect(await readToMessage(live, stored(7).id, () => true)).toBe(true)
  expect(remaining).toBe(6)
  expect(await readToMessage(live, stored(0).id, () => remaining !== 4)).toBe(false)
  expect(remaining).toBe(4)
  const stalled = { ...live, older: async () => undefined }
  expect(await readToMessage(stalled, stored(1).id, () => true)).toBe(false)
  expect(await readToMessage(live, stored(90).id, () => true)).toBe(false)
  expect(remaining).toBe(0)
})

const tail = (i: number, more = true) =>
  receivePage(emptyTranscript(chat(4).id), { before: null, generation: 0 }, { messages: [stored(i)], more })

test('search only reveals a cached message once an ordered stretch reaches it', async () => {
  const hit = stored(7)
  const cached = (more: boolean) =>
    receivePage(tail(10, more), { before: null, generation: 0 }, { messages: [hit], more: false })
  const transcript = createStore(cached(true))
  expect(transcript.get().stored.has(hit.id)).toBe(true)
  expect(transcript.get().runs[0]?.ids).toEqual([stored(10).id])
  let calls = 0
  const live = {
    ready: Promise.resolve(),
    transcript,
    older: async () => {
      calls++
      transcript.update(t =>
        receivePage(
          t,
          { before: stored(10).id, generation: t.generation },
          { messages: [hit, stored(8), stored(9)], more: true },
        ),
      )
    },
  }
  expect(await readToMessage(live, hit.id, () => true)).toBe(true)
  expect(calls).toBe(1)
  expect(transcript.get().runs[0]?.ids[0]).toBe(hit.id)
  transcript.set(cached(false))
  expect(await readToMessage(live, hit.id, () => true)).toBe(false)
  expect(calls).toBe(1)
})

test('search refuses a cycle of two older cursors and stops when history has been replaced', async () => {
  const transcript = createStore(tail(10))
  let calls = 0
  const live = {
    ready: Promise.resolve(),
    transcript,
    older: async () => {
      calls++
      transcript.set(tail(calls % 2 ? 9 : 10))
    },
  }
  await expect(readToMessage(live, stored(7).id, () => calls < 4)).rejects.toThrow('Repeated history cursor')
  expect(calls).toBe(2)
  const replaced = { ...live, older: async () => transcript.set({ ...tail(7), generation: 1 }) }
  expect(await readToMessage(replaced, stored(7).id, () => true)).toBe(false)
})
