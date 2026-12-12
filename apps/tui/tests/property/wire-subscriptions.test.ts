import { expect, test } from 'bun:test'
import { field, lineTransport, newSessionId, parseJson, WireClient } from '@hermes/wire'

async function start() {
  const client = new WireClient({ client: 'test' })
  const session = newSessionId()
  const calls: string[] = []
  const replies: Array<(success: boolean) => void> = []
  const io = lineTransport(raw => {
    const request = parseJson(raw)
    const method = field(request, 'method')
    const id = field(request, 'id')
    const reply = (result: object) => io.push(JSON.stringify({ jsonrpc: '2.0', id, result }) + '\n')
    if (typeof method !== 'string') throw new Error('missing method')
    calls.push(method)
    if (method === 'hello')
      return reply({
        protocol: 1,
        home: '/home',
        profile: 'default',
        epoch: 'epoch',
        pid: 1,
        server_version: 'test',
      })
    if (method === 'session.unfollow') return reply({ ok: true })
    if (method === 'session.follow') {
      replies.push(success =>
        success
          ? reply({ epoch: 'epoch', head: 0 })
          : io.push(
              JSON.stringify({
                jsonrpc: '2.0',
                id,
                error: { code: -32602, message: 'not allowed', data: { kind: 'invalid_params' } },
              }) + '\n',
            ),
      )
      return
    }
    throw new Error('unknown method ' + method)
  })
  const emit = () =>
    io.push(
      JSON.stringify({
        jsonrpc: '2.0',
        method: 'event',
        params: { session, epoch: 'epoch', seq: 1, event: { kind: 'reset', state: null } },
      }) + '\n',
    )
  const respond = (success = true) => {
    const reply = replies.shift()
    if (!reply) throw new Error('follow request missing')
    reply(success)
  }
  await client.attach(io.transport)
  return { client, session, calls, emit, respond, io }
}

test('a refused first follow cannot retain callbacks or claim another subscriber succeeded', async () => {
  const { client, session, calls, respond, emit, io } = await start()
  const events: string[] = []
  const following = Promise.allSettled([
    client.follow(session, () => events.push('a')),
    client.follow(session, () => events.push('b')),
  ])
  respond(false)
  expect((await following).map(result => result.status)).toEqual(['rejected', 'rejected'])
  expect(client.cursor(session)).toBeNull()
  emit()
  expect(events).toEqual([])
  await client.attach(io.transport)
  expect(calls.filter(c => c === 'session.follow')).toHaveLength(1)
  const active = client.follow(session, () => events.push('active'))
  respond()
  const leave = await active
  emit()
  expect(events).toEqual(['active'])
  leave()
  expect(client.cursor(session)).toBeNull()
})

test('each subscription owns exactly one release, even with the same callback and stale cleanup', async () => {
  const { client, session, calls, respond, emit } = await start()
  const events: string[] = []
  const handler = () => events.push('update')
  const first = client.follow(session, handler)
  const second = client.follow(session, handler)
  respond()
  const [leaveA, leaveB] = await Promise.all([first, second])
  leaveA()
  leaveA()
  emit()
  expect(events).toEqual(['update'])
  expect(calls).toEqual(['hello', 'session.follow'])
  leaveB()
  const fresh = client.follow(session, handler)
  respond()
  const leave = await fresh
  leaveA()
  emit()
  expect(events).toEqual(['update', 'update'])
  leave()
  expect(calls.filter(c => c === 'session.unfollow')).toHaveLength(2)
})

test('a dropped transport during registration leaves nothing to replay on the next connection', async () => {
  const { client, session, io, calls } = await start()
  const attempt = client.follow(session, () => {})
  io.end()
  await expect(attempt).rejects.toThrow()
  expect(client.cursor(session)).toBeNull()
  await client.attach(io.transport)
  expect(calls).toEqual(['hello', 'session.follow', 'hello'])
})
