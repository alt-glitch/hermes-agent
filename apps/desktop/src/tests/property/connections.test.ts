import { expect, test } from 'bun:test'
import type { Transport } from '@hermes/wire'
import { createBackends } from '../../app/backends'
import { parseRoute, scopedNavigation } from '../../app/routes'
import { createStore } from '../../core/store'

function dialed(profile: string, connection = 'lab') {
  let deliver: (text: string) => void
  let disconnected: (reason: string) => void
  let closed = false
  const calls: string[] = []
  const transport: Transport = {
    listen: (next, lost) => {
      deliver = next
      disconnected = lost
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
  return { transport, connection, profile, calls, closed: () => closed, drop: () => disconnected('dropped') }
}

test('reconnect follows streams only after verifying both gateway and profile', async () => {
  let next = dialed('work')
  const backends = await createBackends(async () => next, '0')
  const client = await backends.client()
  await client.follow(null, () => {})
  expect(backends.home()).toBe('work')
  next = dialed('work', 'local')
  await expect(backends.reconnect('work')).rejects.toThrow('gateway has changed')
  expect(backends.connected.get()).toBe(true)
  expect(next.calls).toEqual([])
  expect(next.closed()).toBe(true)
  next = dialed('default')
  await expect(backends.reconnect('work')).rejects.toThrow('Expected profile work')
  expect(backends.connected.get()).toBe(false)
  expect(next.calls).toEqual(['hello'])
  expect(next.closed()).toBe(true)
  next = dialed('work')
  await Promise.all([backends.reconnect('work'), backends.reconnect('work')])
  expect(backends.connected.get()).toBe(true)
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

test('a failed manual redial after socket loss still recovers and follows its stream automatically', async () => {
  const initial = dialed('work')
  const recovered = dialed('work')
  let attempts = 0
  const backends = await createBackends(async () => {
    attempts++
    if (attempts === 1) return initial
    if (attempts === 2) throw new Error('listener still starting')
    return recovered
  }, '0')
  const client = await backends.client()
  await client.follow(null, () => {})
  initial.drop()
  expect(backends.connected.get()).toBe(false)
  const ready = Promise.withResolvers<void>()
  const unsubscribe = backends.connected.subscribe(() => {
    if (backends.connected.get()) ready.resolve()
  })
  try {
    await expect(backends.reconnect('work')).rejects.toThrow('listener still starting')
    await ready.promise
    expect(await backends.client()).toBe(client)
    expect(recovered.calls).toEqual(['hello', 'session.follow'])
    expect(attempts).toBe(3)
    initial.drop()
    expect(backends.connected.get()).toBe(true)
  } finally {
    unsubscribe()
  }
}, 2500)

test('each agent loses access to its own previews until it reconnects', async () => {
  const primary = dialed('work', 'local')
  let agent = dialed('photo', 'local')
  const backends = await createBackends(async profile => (profile === null ? primary : agent), '0')
  const photos = backends.attached('photo')
  expect(photos.get()).toBe(false)
  expect(agent.calls).toEqual([])
  const seen: boolean[] = []
  const stop = photos.subscribe(() => seen.push(photos.get()))
  await backends.client('photo')
  agent.drop()
  expect(backends.connected.get()).toBe(true)
  expect(photos.get()).toBe(false)
  agent = dialed('photo', 'local')
  await backends.reconnect('photo')
  primary.drop()
  expect(backends.connected.get()).toBe(false)
  expect(photos.get()).toBe(true)
  expect(seen).toEqual([true, false, true])
  stop()
})
