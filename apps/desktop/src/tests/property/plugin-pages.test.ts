/** An agent plugin's desktop half from the connected Hermes (`plugins.page`): listed for enabled plugins with a
 * desktop page, digested over what the frame runs, behind the same consent as a `desktop-plugins/` module, and a
 * module on this machine with the same id wins (main's copied half of an upgraded home). */
import { expect, test } from 'bun:test'
import { field, lineTransport, parseJson, WireClient } from '@hermes/wire'

import { createStore } from '../../core/store'
import { discoverPages, merged, readPage, reviewKey, type Candidate } from '../../plugins/discovery'
import type { Notice } from '../../plugins/messages'
import { createRuntime } from '../../plugins/runtime'

interface Served {
  readonly rows: readonly { id: string; enabled: boolean; desktop_page: string }[]
  source: string
  refuse?: string
}

const connect = async (served: Served) => {
  const client = new WireClient({ client: 'desktop' })
  const io = lineTransport(raw => {
    const frame = parseJson(raw)
    const id = field(frame, 'id')
    const method = field(frame, 'method')
    const reply = (result: unknown) => io.push(JSON.stringify({ id, result, jsonrpc: '2.0' }) + '\n')
    if (method === 'hello')
      return reply({ protocol: 1, server_version: 'test', home: '/home', profile: 'p', pid: 1, epoch: 'e' })
    if (method === 'plugins.list')
      return reply({
        plugins: served.rows.map(row => ({
          ...row,
          name: row.id,
          description: '',
          version: '1',
          source: 'user',
          state: row.enabled ? 'enabled' : 'disabled',
          compatible: true,
          revision: 'r',
          problems: [],
          tools: [],
          capabilities: [],
          settings: [],
        })),
      })
    if (method === 'plugins.page') {
      const plugin = String(field(field(frame, 'params'), 'plugin'))
      if (served.refuse)
        return io.push(
          JSON.stringify({
            jsonrpc: '2.0',
            id,
            error: { code: -32602, message: served.refuse, data: { kind: 'invalid_params' } },
          }) + '\n',
        )
      return reply({ plugin, label: plugin, source: served.source, sha256: 'sent-by-the-server' })
    }
    throw new Error(String(method))
  })
  await client.attach(io.transport)
  return client
}

const hex = async (text: string) =>
  [...new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text)))]
    .map(n => n.toString(16).padStart(2, '0'))
    .join('')

test('only enabled plugins with a desktop page are asked for, and the digest is taken over the received source', async () => {
  const served: Served = {
    rows: [
      { id: 'sounds', enabled: true, desktop_page: 'Sounds' },
      { id: 'quiet', enabled: false, desktop_page: 'Quiet' },
      { id: 'tools-only', enabled: true, desktop_page: '' },
    ],
    source: "export default {id: 'sounds', name: 'Sounds', register() {}}",
  }
  const pages = await discoverPages(await connect(served))
  expect(pages).toEqual([
    {
      id: 'sounds',
      path: 'hermes:sounds',
      source: served.source,
      digest: await hex(served.source),
      tools: [],
    },
  ])
  served.refuse = 'sounds is not enabled. Enable it to load its desktop page.'
  const refused = await readPage(await connect(served), 'sounds')
  expect(refused.problem).toContain('is not enabled')
  expect(refused.digest).toBe('')
})

test("a module on this machine wins over the connected Hermes' page of the same plugin", () => {
  const disk: Candidate = {
    id: 'sounds',
    path: '/app/desktop-plugins/sounds/plugin.js',
    source: 'a',
    digest: '1',
  }
  const page: Candidate = { id: 'sounds', path: 'hermes:sounds', source: 'b', digest: '2' }
  const other: Candidate = { id: 'music', path: 'hermes:music', source: 'c', digest: '3' }
  expect(merged([disk], [page, other])).toEqual([disk, other])
})

test('a page loads only after its digest was approved, and its changed source needs a new approval', async () => {
  const served: Served = {
    rows: [{ id: 'sounds', enabled: true, desktop_page: 'Sounds' }],
    source: "export default {id: 'sounds', name: 'Sounds', register() {}}",
  }
  const client = await connect(served)
  const prefs = createStore<Readonly<Record<string, string>>>({})
  const launched: string[] = []
  const runtime = createRuntime({
    prefs,
    connected: createStore(true),
    scan: () => discoverPages(client),
    read: candidate => readPage(client, candidate.id),
    bundle: async () => 'bundle',
    launch: (_code, source, _values, receive) => {
      launched.push(source.digest)
      queueMicrotask(() => receive({ kind: 'ready', name: source.id, slots: [] }))
      return { send: () => {}, show: () => {}, close: () => {} }
    },
    save: async () => {},
    writePrefs: async changes => {
      const next = { ...prefs.get() }
      for (const [name, value] of Object.entries(changes)) {
        if (value === null) delete next[name]
        else next[name] = value
      }
      prefs.set(next)
    },
  })
  const stop = runtime.start()
  await runtime.reload()
  const [row] = runtime.state.get().plugins
  expect(row?.state).toBe('disabled')
  expect(launched).toEqual([])
  if (!row) throw new Error('missing page')
  await runtime.enable(row)
  expect(prefs.get()[reviewKey('sounds')]).toBe(await hex(served.source))
  expect(launched).toEqual([await hex(served.source)])
  served.source = "export default {id: 'sounds', name: 'Sounds v2', register() {}}"
  await runtime.reload()
  expect(runtime.state.get().plugins[0]?.state).toBe('changed')
  expect(launched).toHaveLength(1)
  stop()
})

test("ctx.rpc reaches plugin.call for the frame's own plugin only, and an answer never reaches a reloaded frame", async () => {
  const prefs = createStore<Readonly<Record<string, string>>>({ [reviewKey('sounds')]: 'd1' })
  const called: [string, string, string][] = []
  const sent: unknown[][] = []
  const receivers: ((message: Notice) => void)[] = []
  let answer = Promise.withResolvers<string>()
  const runtime = createRuntime({
    prefs,
    connected: createStore(true),
    scan: async () => [{ id: 'sounds', path: 'hermes:sounds', source: 's', digest: 'd1' }],
    read: async candidate => candidate,
    bundle: async () => 'bundle',
    launch: (_code, source, _values, receive) => {
      const frame: unknown[] = []
      sent.push(frame)
      receivers.push(receive)
      queueMicrotask(() => receive({ kind: 'ready', name: source.id, slots: [] }))
      return { send: message => frame.push(message), show: () => {}, close: () => {} }
    },
    save: async () => {},
    writePrefs: async () => {},
    call: (id, method, params) => {
      called.push([id, method, params])
      return answer.promise
    },
  })
  const stop = runtime.start()
  await runtime.reload()
  const [first] = receivers
  if (!first) throw new Error('not launched')
  first({ kind: 'rpc', call: 7, method: 'tracks.list', params: '{"limit":3}' })
  expect(called).toEqual([['sounds', 'tracks.list', '{"limit":3}']])
  answer.resolve('{"tracks":[]}')
  await answer.promise
  await Promise.resolve()
  expect(sent[0]).toContainEqual({ kind: 'rpc', call: 7, ok: true, result: '{"tracks":[]}' })
  answer = Promise.withResolvers<string>()
  first({ kind: 'rpc', call: 8, method: 'tracks.list', params: '{}' })
  await runtime.reload()
  answer.reject(new Error('late'))
  await answer.promise.catch(() => undefined)
  await Promise.resolve()
  expect(sent[0]?.some(message => JSON.stringify(message).includes('"call":8'))).toBe(false)
  stop()
})
