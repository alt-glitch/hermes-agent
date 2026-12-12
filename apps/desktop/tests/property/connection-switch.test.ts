import { expect, test } from 'bun:test'
import { DEFAULT_PROFILE } from '@hermes/desktop-ipc'
import { ProfileBackend, type Dialer, type Endpoint } from '../../main/backend.ts'

const backend = (dial: Dialer) =>
  new ProfileBackend(DEFAULT_PROFILE, {
    target: { key: 'one', gateway: 'lab', generation: 1, kind: 'remote', dial },
    onStatus: () => undefined,
    onExit: () => undefined,
    log: { debug() {}, info() {}, warn() {}, error() {}, flush() {} },
  })
const ticket = (name: string): Endpoint => ({
  httpOrigin: 'http://127.0.0.1:9',
  wsUrl: 'ws://127.0.0.1:9/api/ws',
  token: name,
  singleUse: true,
})

test('an old dial cannot expose its credential or become ready after switching target', async () => {
  const waiting = Promise.withResolvers<Endpoint>()
  const previous = backend(() => waiting.promise)
  const pending = previous.connect()
  previous.stop()
  waiting.resolve(ticket('retired'))
  expect((await pending).ok).toBe(false)
  expect((await previous.connect()).ok).toBe(false)
  expect(previous.status.state).not.toBe('ready')
})

test('simultaneous windows never share a one-shot ticket', async () => {
  let count = 0
  const server = backend(async () => ticket('ticket-' + ++count))
  try {
    const attempts = await Promise.all([server.connect(), server.connect(), server.connect()])
    const received = attempts.flatMap(attempt => (attempt.ok ? [attempt.connection.token] : []))
    expect(new Set(received).size).toBe(3)
  } finally {
    server.stop()
  }
})
