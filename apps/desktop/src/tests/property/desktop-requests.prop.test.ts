import { expect, test } from 'bun:test'
import type { DesktopEndpoint, JsonObject, Transport } from '@hermes/wire'
import fc from 'fast-check'
import { createBackends } from '../../app/backends'
import { readLines } from '../../workspace/terminals'
import { holds } from './support/holds'

const socket = (connection: string, profile = 'default') => {
  let deliver: (text: string) => void
  const sent: JsonObject[] = []
  const request = (method = 'terminal.read', params: unknown = { session: 'chat-a', args: { start: 7 } }) =>
    deliver(JSON.stringify({ id: 'desktop:test', jsonrpc: '2.0', method, params }))
  const transport: Transport = {
    listen: receive => {
      deliver = receive
      request()
    },
    close() {},
    send(text) {
      const frame: JsonObject = JSON.parse(text)
      sent.push(frame)
      if (frame['method'] === 'hello')
        deliver(
          JSON.stringify({
            id: frame['id'],
            jsonrpc: '2.0',
            result: { profile, home: '/test', pid: 1, protocol: 1, epoch: 'abc', server_version: 'dev' },
          }),
        )
    },
  }
  return { profile, connection, sent, request, transport }
}

test('only a local desktop handshake may advertise renderer capabilities or dispatch requests', async () => {
  const calls: string[] = []
  const endpoint = (profile: string): DesktopEndpoint => ({
    methods: ['terminal.read'],
    async handle(session, name, args) {
      calls.push(profile)
      return { session, name, args }
    },
  })
  const remote = socket('lab')
  await createBackends(async () => remote, 'test', endpoint)
  expect(remote.sent[0]?.['params']).not.toHaveProperty('desktop')
  remote.request()
  expect(remote.sent).toHaveLength(1)
  const main = socket('local')
  const work = socket('local', 'work')
  const backends = await createBackends(async profile => (profile === 'work' ? work : main), 'test', endpoint)
  await backends.client('work')
  expect(calls).toHaveLength(0)
  expect(work.sent[0]?.['params']).toHaveProperty('desktop', ['terminal.read'])
  work.request()
  await Promise.resolve()
  expect(work.sent[1]).toMatchObject({
    id: 'desktop:test',
    result: { session: 'chat-a', name: 'terminal.read', args: { start: 7 } },
  })
  main.request('preview.open')
  main.request('terminal.read', { session: 'bad id', args: {} })
  main.request('terminal.read', { session: 'chat-a', args: [] })
  expect(calls).toEqual(['work'])
  expect(main.sent.slice(1).map(frame => frame['error'])).toEqual([
    expect.objectContaining({ code: -32603 }),
    expect.objectContaining({ code: -32603 }),
    expect.objectContaining({ code: -32603 }),
  ])
})

test('late page text never follows the client across a reconnect', async () => {
  const pending = Promise.withResolvers<JsonObject>()
  const initial = socket('local')
  let current = initial
  const next = socket('local')
  const backends = await createBackends(
    async () => current,
    'test',
    () => ({
      methods: ['preview.read'],
      handle: () => pending.promise,
    }),
  )
  initial.request('preview.read')
  current = next
  await backends.reconnect('default')
  pending.resolve({ text: 'old page' })
  await Promise.resolve()
  expect(initial.sent).toHaveLength(1)
  expect(next.sent).toHaveLength(1)
})

test('the terminal reader pages physical lines using absolute scrollback offsets', () => {
  holds(
    fc.property(
      fc.array(fc.string()),
      fc.nat(200),
      fc.integer({ min: 1, max: 200 }),
      (lines, start, count) => {
        const read = readLines(lines.length, 24, 0, 0, index => lines[index] ?? '', start, count)
        expect(read.total_lines).toBe(lines.length)
        expect(read.start).toBe(Math.min(start, lines.length))
        expect(read.end).toBe(Math.min(start + count, lines.length))
        expect(read.text).toBe(
          lines
            .slice(start, start + count)
            .join('\n')
            .trimEnd(),
        )
      },
    ),
    500,
  )
})
