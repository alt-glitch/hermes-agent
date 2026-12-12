import { expect, test } from 'bun:test'
import type { Transport } from '@hermes/wire'
import { createBackends } from '../../app/backends'
import { parseRoute, scopedNavigation } from '../../app/routes'
import { createStore } from '../../core/store'

function dialed(profile: string, connection = 'lab') {
  let deliver: (text: string) => void
  let closed = false
  const calls: string[] = []
  const transport: Transport = {
    listen: next => {
      deliver = next
    },
    close: () => {
      closed = true
    },
    send: text => {
      const { id, method } = JSON.parse(text) as { id: number; method: string }
      calls.push(method)
      const result =
        method === 'hello'
          ? { profile, home: '/private', pid: 1, protocol: 1, epoch: 'test', server_version: 'dev' }
          : { epoch: 'test', head: 0 }
      deliver(JSON.stringify({ jsonrpc: '2.0', id, result }))
    },
  }
  return { transport, connection, profile, calls, closed: () => closed }
}

test('reconnect follows streams only after verifying both gateway and profile', async () => {
  let next = dialed('work')
  const backends = await createBackends(async () => next, '0')
  const client = await backends.client()
  await client.follow(null, () => {})
  expect(backends.home()).toBe('work')
  next = dialed('work', 'local')
  await expect(backends.reconnect('work')).rejects.toThrow('gateway has changed')
  expect(next.calls).toEqual([])
  expect(next.closed()).toBe(true)
  next = dialed('default')
  await expect(backends.reconnect('work')).rejects.toThrow('Expected profile work')
  expect(next.calls).toEqual(['hello'])
  expect(next.closed()).toBe(true)
  next = dialed('work')
  await Promise.all([backends.reconnect('work'), backends.reconnect('work')])
  expect(next.calls).toEqual(['hello', 'session.follow'])
  expect(await backends.client('work')).toBe(client)
})

test('a stale location cannot resume an identically named session on a different machine', () => {
  const route = createStore(parseRoute('#/1234?connection=other&profile=work'))
  const scoped = scopedNavigation({ route, navigate: route.set }, 'lab', 'work')
  expect(scoped.route.get()).toEqual({ kind: 'new-chat' })
  scoped.navigate(parseRoute('#/1234'))
  expect(route.get()).toEqual(parseRoute('#/1234?connection=lab&profile=work'))
  scoped.navigate(parseRoute('#/4321?connection=other&profile=work'))
  scoped.navigate(parseRoute('#/4321?profile=work'))
  expect(route.get()).toEqual(parseRoute('#/1234?connection=lab&profile=work'))
  route.set(parseRoute('#/1234?profile=work'))
  expect(scoped.route.get()).toEqual({ kind: 'new-chat' })
})
