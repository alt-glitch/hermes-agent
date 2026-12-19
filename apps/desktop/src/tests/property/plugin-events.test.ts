/** `ctx.onEvent` for a desktop plugin: an open conversation's ended tool calls reach the frame of the plugin that
 * owns the tool (main's `tool.complete`: `tool_id`, `name`, `args`, `duration_s`), and an event a plugin sent
 * reaches that plugin only; another plugin, a plugin not running, and a page of history read back hear nothing. */
import { expect, test } from 'bun:test'
import { field, lineTransport, newSessionId, parseJson, WireClient } from '@hermes/wire'

import { owner } from '../../core/ids'
import { memoryKeyValue } from '../../core/kv'
import { createStore } from '../../core/store'
import { connectedPlugins, merged, reviewKey, type Candidate } from '../../plugins/discovery'
import type { Instruction } from '../../plugins/messages'
import { createRuntime, eventFor } from '../../plugins/runtime'
import { openSession, type Observed } from '../../session/live'

const ROWS = [
  { id: 'sounds', enabled: true, desktop_page: 'Sounds', tools: ['make_sound'] },
  { id: 'music', enabled: true, desktop_page: '', tools: ['make_music'] },
  { id: 'off', enabled: false, desktop_page: 'Off', tools: ['quiet_tool'] },
]

/** A Hermes that lists `ROWS`, serves their pages, and lets the test push events into a followed conversation. */
const serve = async () => {
  const client = new WireClient({ client: 'desktop' })
  let seq = 0
  const io = lineTransport(raw => {
    const frame = parseJson(raw)
    const id = field(frame, 'id')
    const method = field(frame, 'method')
    const reply = (result: unknown) => io.push(JSON.stringify({ id, result, jsonrpc: '2.0' }) + '\n')
    switch (method) {
      case 'hello':
        return reply({
          protocol: 1,
          server_version: 'test',
          home: '/home',
          profile: 'work',
          pid: 1,
          epoch: 'epoch',
        })
      case 'plugins.list':
        return reply({
          plugins: ROWS.map(row => ({
            ...row,
            name: row.id,
            description: '',
            version: '1',
            source: 'user',
            state: row.enabled ? 'enabled' : 'disabled',
            compatible: true,
            revision: 'r',
            problems: [],
            capabilities: [],
            settings: [],
          })),
        })
      case 'plugins.page': {
        const plugin = String(field(field(frame, 'params'), 'plugin'))
        return reply({ plugin, label: plugin, source: `export default {id: '${plugin}'}`, sha256: 'x' })
      }
      case 'session.follow':
        return reply({ epoch: 'epoch', head: 0 })
      case 'session.unfollow':
        return reply({ ok: true })
      case 'processes.list':
        return reply({ processes: [] })
      case 'delegations.list':
        return reply({ delegations: [] })
      case 'sessions.messages':
        return reply({ messages: [], more: false })
      default:
        throw new Error('Unexpected method ' + String(method))
    }
  })
  await client.attach(io.transport)
  const push = (session: string, event: object) =>
    io.push(
      JSON.stringify({
        jsonrpc: '2.0',
        method: 'event',
        params: { session, epoch: 'epoch', seq: ++seq, event },
      }) + '\n',
    )
  return { client, push }
}

const started = (call: string, name: string, args: string) => ({
  kind: 'tool.started',
  turn: 't1',
  message: 'm1',
  call,
  name,
  arguments: args,
  preview: null,
  labels: [],
  started_at: 1,
})
const finished = (call: string, end = 'succeeded') => ({
  kind: 'tool.finished',
  call,
  is_error: end !== 'succeeded',
  result: 'r-' + call,
  end,
  duration_s: 2.5,
  refused_by: null,
})

test('a followed conversation reports each ended call with the name and arguments it started with', async () => {
  const { client, push } = await serve()
  const seen: Observed[] = []
  const session = newSessionId()
  const live = openSession(client, session, {
    kv: memoryKeyValue(),
    owner: owner('lab', 'work'),
    clock: () => 0,
    observe: observed => seen.push(observed),
  })
  await live.ready
  // A follow begins with the conversation's state; the events after it are live.
  push(session, {
    kind: 'reset',
    state: { session, turn: null, prompts: [], queue: [], held: false, last_message: null },
  })
  push(session, started('c1', 'make_sound', '{"prompt":"rain","loop":true}'))
  push(session, started('c2', 'terminal', '{"command":"ls"}'))
  push(session, finished('c2', 'failed'))
  push(session, finished('c1'))
  push(session, finished('c9'))
  push(session, { kind: 'plugin.event', plugin: 'sounds', event: 'library.changed', payload: { count: 3 } })
  await new Promise(resolve => setTimeout(resolve, 0))
  expect(seen).toEqual([
    { kind: 'tool', call: 'c2', name: 'terminal', arguments: '{"command":"ls"}', ok: false, duration: 2.5 },
    {
      kind: 'tool',
      call: 'c1',
      name: 'make_sound',
      arguments: '{"prompt":"rain","loop":true}',
      ok: true,
      duration: 2.5,
    },
    { kind: 'plugin', plugin: 'sounds', event: 'library.changed', payload: { count: 3 } },
  ])
  live.close()
})

test("the connected Hermes' enabled plugins' tools travel with their pages and with a copied half on disk", async () => {
  const { client } = await serve()
  const { pages, tools } = await connectedPlugins(client)
  expect(pages.map(page => [page.id, page.tools])).toEqual([['sounds', ['make_sound']]])
  expect([...tools]).toEqual([
    ['sounds', ['make_sound']],
    ['music', ['make_music']],
  ])
  const disk: Candidate = { id: 'music', path: '/desktop-plugins/music/plugin.js', source: 's', digest: 'd' }
  expect(merged([disk], pages, tools)).toEqual([{ ...disk, tools: ['make_music'] }, ...pages])
})

const tool = (name: string, args: string): Observed => ({
  kind: 'tool',
  call: 'c1',
  name,
  arguments: args,
  ok: true,
  duration: null,
})

test('each plugin hears only its own tools and its own events', () => {
  expect(eventFor('sounds', ['make_sound'], tool('make_sound', '{"prompt":"rain"}'))).toEqual({
    type: 'tool.complete',
    payload: { tool_id: 'c1', name: 'make_sound', args: { prompt: 'rain' }, duration_s: null, ok: true },
  })
  // Arguments that are not a JSON object (a model's broken call) arrive as an empty object.
  for (const args of ['not json', '[1,2]', '7', 'null'])
    expect(eventFor('sounds', ['make_sound'], tool('make_sound', args))?.payload).toMatchObject({ args: {} })
  expect(eventFor('sounds', ['make_sound'], tool('terminal', '{}'))).toBeNull()
  expect(eventFor('sounds', undefined, tool('make_sound', '{}'))).toBeNull()
  const sent: Observed = { kind: 'plugin', plugin: 'sounds', event: 'done', payload: [1] }
  expect(eventFor('sounds', [], sent)).toEqual({ type: 'plugin.sounds.done', payload: [1] })
  expect(eventFor('music', ['make_sound'], sent)).toBeNull()
})

test('the runtime sends an event to the running frame that owns it, and to no other', async () => {
  const prefs = createStore<Readonly<Record<string, string>>>({
    [reviewKey('sounds')]: 'd1',
    [reviewKey('music')]: 'd2',
  })
  const frames = new Map<string, Instruction[]>()
  const runtime = createRuntime({
    prefs,
    connected: createStore(true),
    scan: async () => [
      { id: 'sounds', path: 'hermes:sounds', source: 's', digest: 'd1', tools: ['make_sound'] },
      { id: 'music', path: 'hermes:music', source: 'm', digest: 'd2', tools: ['make_music'] },
      { id: 'pending', path: 'hermes:pending', source: 'p', digest: 'd3', tools: ['make_sound'] },
    ],
    read: async candidate => candidate,
    bundle: async () => 'bundle',
    launch: (_code, source, _values, receive) => {
      const sent: Instruction[] = []
      frames.set(source.id, sent)
      queueMicrotask(() => receive({ kind: 'ready', name: source.id, slots: [] }))
      return { send: message => sent.push(message), show: () => {}, close: () => {} }
    },
    save: async () => {},
    writePrefs: async () => {},
  })
  const stop = runtime.start()
  await runtime.reload()
  await Promise.resolve()
  runtime.observed('s1', {
    kind: 'tool',
    call: 'c1',
    name: 'make_sound',
    arguments: '{}',
    ok: true,
    duration: 1,
  })
  runtime.observed('s1', { kind: 'plugin', plugin: 'music', event: 'tick', payload: null })
  const events = (id: string) => frames.get(id)?.filter(message => message.kind === 'event')
  expect(events('sounds')).toEqual([
    {
      kind: 'event',
      type: 'tool.complete',
      session: 's1',
      payload: '{"tool_id":"c1","name":"make_sound","args":{},"duration_s":1,"ok":true}',
    },
  ])
  expect(events('music')).toEqual([
    { kind: 'event', type: 'plugin.music.tick', session: 's1', payload: 'null' },
  ])
  // Not approved, so never launched: it hears nothing although it lists the tool.
  expect(frames.has('pending')).toBe(false)
  stop()
})
