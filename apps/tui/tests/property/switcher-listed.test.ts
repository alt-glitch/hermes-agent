/**
 * The switcher opens on the rows it last listed (`Listed`), so its first frame is the list, not "loading"; the
 * listing asked for at the opening replaces them only when it differs, and the row the cursor was on stays picked.
 * Driven over a real `WireClient` whose server holds each `sessions.query` until the test answers it.
 */
import { expect, test } from 'bun:test'
import { field, lineTransport, parseId, parseJson, WireClient, type Json, type SessionId } from '@hermes/wire'
import type { Key } from '../../src/run/key'
import { Listed, Switcher } from '../../src/run/switcher'

const tick = () => new Promise(resolve => setTimeout(resolve, 0))

/** A conversation as `sessions.query` lists it. */
function listed(n: number, title: string): Json {
  return {
    session: {
      id: `20261213_000000_${String(n).padStart(6, '0')}`,
      title,
      source: 'cli',
      model: 'fake',
      provider: 'custom',
      started_at: 1_765_000_000 + n,
      last_active_at: 1_765_000_000 + n,
      message_count: 2,
      preview: `the first words of ${title}`,
      pinned: false,
      archived: false,
      unread: false,
      project: null,
      parent: null,
      title_source: null,
      first_branch_message: null,
      cwd: '/work',
      usage: {
        input_tokens: 0,
        output_tokens: 0,
        cache_read_tokens: 0,
        cache_write_tokens: 0,
        reasoning_tokens: 0,
        api_calls: 0,
        cost_usd: null,
        context_tokens: 0,
        prompt_tokens: 0,
        model_seconds: 0,
      },
      ended: false,
      system_prompt_chars: 0,
      reasoning: null,
    },
    match: null,
    live: false,
  }
}

const page = (...rows: Json[]): Json => ({ rows, next: null, used: 'none', took_ms: 1 })

async function server() {
  const client = new WireClient({ client: 'test' })
  const held: Array<(result: Json) => void> = []
  const io = lineTransport(raw => {
    const request = parseJson(raw)
    const method = field(request, 'method')
    const reply = (result: Json) =>
      io.push(JSON.stringify({ jsonrpc: '2.0', id: field(request, 'id'), result }) + '\n')
    if (method === 'hello')
      return reply({
        protocol: 1,
        home: '/h',
        profile: 'default',
        epoch: 'e',
        pid: 1,
        server_version: 'test',
      })
    if (method === 'sessions.query') return void held.push(reply)
    throw new Error(`unexpected ${String(method)}`)
  })
  await client.attach(io.transport)
  /** Answer the pinned page, then the rest. */
  const answer = async (...rest: Json[]) => {
    for (const result of [page(), page(...rest)]) {
      const reply = held.shift()
      if (reply === undefined) throw new Error('no sessions.query is waiting')
      reply(result)
      await tick()
    }
  }
  return { client, held, answer }
}

const titles = (s: Switcher) => s.view().rows.map(r => r.session.title)
const key = (name: string): Key => ({ name, text: '', ctrl: false, alt: false, shift: false })

test('the switcher opens on the rows it last listed; a list that differs replaces them, the pick kept', async () => {
  const { client, held, answer } = await server()
  const listing = new Listed()
  const here = parseId('SessionId', '20261213_000000_000009')
  if (here === null) throw new Error('a session id')
  let renders = 0
  const opened: SessionId[] = []
  const open = () =>
    Switcher.open(
      {
        client,
        current: () => ({ id: here, running: false }),
        cols: () => 100,
        note: () => {},
        render: () => void renders++,
        open: async id => void opened.push(id),
      },
      listing,
    )

  const first = open()
  await tick()
  expect(first.view().state).toBe('loading')
  await answer(listed(1, 'Walrus notes'))
  expect(titles(first)).toEqual(['Walrus notes'])
  first.key(key('escape'))

  // Opened again: the rows are in the first frame, before the server answers the listing asked for now; the
  // same listing draws nothing again.
  const second = open()
  await tick()
  expect(held).toHaveLength(2)
  expect(second.view().state).toBe('ready')
  expect(titles(second)).toEqual(['Walrus notes'])
  const before = renders
  await answer(listed(1, 'Walrus notes'))
  expect(renders).toBe(before)
  second.key(key('escape'))

  // A conversation that became newer meanwhile arrives above it; the row the cursor was on stays picked.
  const third = open()
  await tick()
  await answer(listed(2, 'Puffin plans'), listed(1, 'Walrus notes'))
  expect(titles(third)).toEqual(['Puffin plans', 'Walrus notes'])
  expect(third.view().selected).toBe(1)
  third.key(key('return'))
  expect(opened.map(String)).toEqual(['20261213_000000_000001'])
})
