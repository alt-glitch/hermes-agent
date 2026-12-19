import { expect, test } from 'bun:test'
import { field, parseJson, type Transport } from '@hermes/wire'
import { createBackends } from '../../app/backends'
import { memoryKeyValue } from '../../core/kv'
import { createConversations } from '../../session/conversations'

/** A server that answers `hello` and `session.follow` and can push frames on its own stream. */
const server = () => {
  let deliver: ((text: string) => void) | null = null
  let seq = 0
  const frame = (event: unknown) =>
    deliver?.(
      JSON.stringify({ jsonrpc: '2.0', method: 'event', params: { session: null, epoch: 'e1', seq, event } }),
    )
  const follows: unknown[] = []
  const transport: Transport = {
    listen: next => {
      deliver = next
    },
    close: () => {},
    send: text => {
      const request = parseJson(text)
      const method = field(request, 'method')
      if (method === 'session.follow') {
        follows.push(field(field(request, 'params'), 'session'))
        // A follow from no cursor starts with the stream's reset (rpc/live/streams.py follow).
        frame({ kind: 'reset', state: null })
      }
      const result =
        method === 'hello'
          ? { profile: 'default', home: '/test', pid: 1, protocol: 1, epoch: 'e1', server_version: 'dev' }
          : { epoch: 'e1', head: 0 }
      deliver?.(JSON.stringify({ jsonrpc: '2.0', id: field(request, 'id'), result }))
    },
  }
  const push = (event: unknown) => {
    seq += 1
    frame(event)
  }
  return { transport, follows, push }
}

// users' index build (rpc/assembly.py _indexing) tells clients on the SERVER stream, before any chat is
// open: the window must follow that stream from the start and show each notice once, keyed by its id.
test("the home's server-stream notices reach the person before any chat opens", async () => {
  const fake = server()
  const backends = await createBackends(async () => ({ profile: 'default', transport: fake.transport }), '0')
  const notices: [string, unknown][] = []
  const lists: string[] = []
  const conversations = createConversations(backends, {
    kv: memoryKeyValue(),
    clock: () => 0,
    answered: () => {},
    listChanged: profile => lists.push(profile),
    notice: (profile, notice) => notices.push([profile, notice]),
    turnStarted: () => undefined,
  })
  conversations.follow(backends.home())
  conversations.follow(backends.home())
  // Joins the window's follow of the same stream: settled once the server has answered it.
  await (await backends.client()).follow(null, () => {})
  expect(fake.follows).toEqual([null])
  const started = { kind: 'notice', id: 'n1', level: 'info', text: 'Hermes is indexing this profile.' }
  fake.push(started)
  fake.push({ kind: 'sessions.changed', session: '20261219_000000_abcdef', change: 'updated' })
  fake.push({ kind: 'notice', id: 'n2', level: 'warning', text: 'Hermes could not index.' })
  expect(notices).toEqual([
    ['default', started],
    ['default', { kind: 'notice', id: 'n2', level: 'warning', text: 'Hermes could not index.' }],
  ])
  expect(lists).toEqual(['default'])
})
