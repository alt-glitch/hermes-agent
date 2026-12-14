/** The background MCP health sweep (main's store/mcp-health.ts and its tests; fixes 68eb059863 daily re-nudge
 *  with Disable, c9277d25b9 snooze kept across a restart, 42f2067092 reconnects coalesced, d2b3465bf6 local
 *  servers never nag, fd267bb324 config and status from one source), driven through a real WireClient over
 *  a stand-in gateway transport, a manual clock and a manual 30-minute tick. */
import { expect, test } from 'bun:test'
import { WireClient, type JsonObject, type McpServerStatus, type Transport } from '@hermes/wire'
import fc from 'fast-check'

import {
  CHECK_INTERVAL_MS,
  healthOf,
  shouldNotify,
  SNOOZE_KEY_PREFIX,
  SNOOZE_MS,
  watchMcpHealth,
  type McpHealth,
} from '../../capabilities/mcp-health'
import { memoryKeyValue, type KeyValue } from '../../core/kv'
import { createStore } from '../../core/store'
import { loadTranslator } from '../../i18n/load'
import { createToasts } from '../../notify/toasts'

const health = fc.constantFrom<McpHealth>('error', 'needs-auth', 'offline', 'ok')

test('only a bad state notifies: on a transition, or once its snooze has run out', () => {
  fc.assert(
    fc.property(
      fc.option(health, { nil: null }),
      health,
      fc.nat(),
      fc.nat(),
      (previous, next, until, now) => {
        const bad = next === 'error' || next === 'needs-auth'
        const expected = bad && (previous === null ? now >= until : previous !== next || now >= until)
        expect(shouldNotify(previous, next, until, now)).toBe(expected)
      },
    ),
  )
})

const row = (fields: Partial<McpServerStatus> & { readonly name: string }): McpServerStatus => ({
  transport: 'http',
  tools: 0,
  connected: false,
  disabled: false,
  status: 'configured',
  needs_auth: false,
  source: 'config',
  local: false,
  ...fields,
})

test('only a failed connect is unhealthy, and a local one is offline, not an error', () => {
  expect(healthOf(row({ name: 'a', needs_auth: true, status: 'failed' }))).toBe('needs-auth')
  expect(healthOf(row({ name: 'a', status: 'failed' }))).toBe('error')
  expect(healthOf(row({ name: 'a', status: 'failed', local: true }))).toBe('offline')
  for (const status of ['connected', 'connecting', 'lazy', 'configured', 'disabled'])
    expect(healthOf(row({ name: 'a', status }))).toBe('ok')
})

interface Server {
  readonly name: string
  readonly enabled?: boolean
}

/** A gateway that answers `mcp.list`, `mcp.status` and `mcp.enable` from `world`; `hold` parks status reads. */
const gateway = (profile: string, world: { servers: Server[]; status: McpServerStatus[] }) => {
  let receive: (text: string) => void = () => undefined
  const calls: { method: string; params: JsonObject }[] = []
  const held: (() => void)[] = []
  let hold = false
  const answer = (id: unknown, result: unknown) => receive(JSON.stringify({ id, jsonrpc: '2.0', result }))
  const transport: Transport = {
    listen: onMessage => {
      receive = onMessage
    },
    close() {},
    send(text) {
      const message: JsonObject = JSON.parse(text)
      const method = String(message['method'])
      const params = (message['params'] ?? {}) as JsonObject
      calls.push({ method, params })
      const id = message['id']
      if (method === 'hello')
        answer(id, { profile, home: '/test', pid: 1, protocol: 1, epoch: 'abc', server_version: 'dev' })
      else if (method === 'mcp.list')
        answer(id, {
          revision: 'r1',
          servers: world.servers.map(server => ({
            name: server.name,
            enabled: server.enabled ?? true,
            transport: 'http',
            target: 'example.org',
            oauth: false,
            signed_in: false,
            include: null,
            exclude: [],
            problem: '',
          })),
        })
      else if (method === 'mcp.status') {
        const reply = () => answer(id, { servers: world.status, checked_at: 0 })
        if (hold) held.push(reply)
        else reply()
      } else if (method === 'mcp.enable') answer(id, { ok: true })
    },
  }
  return {
    transport,
    calls,
    statusReads: () => calls.filter(call => call.method === 'mcp.status').length,
    hold: (on: boolean) => {
      hold = on
    },
    release: () => held.splice(0).forEach(reply => reply()),
  }
}

const settle = async () => {
  for (let i = 0; i < 20; i += 1) await Promise.resolve()
}

const harness = async (options: {
  readonly world: { servers: Server[]; status: McpServerStatus[] }
  readonly kv?: KeyValue
  readonly connection?: string
}) => {
  const profile = createStore('work')
  const connected = createStore(true)
  const gateways = new Map<string, ReturnType<typeof gateway>>()
  const clients = new Map<string, WireClient>()
  const client = async (name: string) => {
    const known = clients.get(name)
    if (known) return known
    const fake = gateway(name, options.world)
    const opened = new WireClient({ client: 'desktop' })
    await opened.attach(fake.transport, name)
    gateways.set(name, fake)
    clients.set(name, opened)
    return opened
  }
  let now = 1_000_000
  let tick: () => void = () => undefined
  const ticks: number[] = []
  const toasts = createToasts({ after: () => () => undefined })
  const opened: [string, string][] = []
  const kv = options.kv ?? memoryKeyValue()
  const stop = watchMcpHealth({
    connection: options.connection ?? 'local',
    connected,
    profile,
    client,
    kv,
    toasts,
    t: createStore(await loadTranslator('en')),
    now: () => now,
    every: (ms, run) => {
      ticks.push(ms)
      tick = run
      return () => {
        tick = () => undefined
      }
    },
    open: (name, server) => opened.push([name, server]),
  })
  await settle()
  return {
    profile,
    connected,
    toasts,
    kv,
    opened,
    ticks,
    stop,
    gateway: (name = 'work') => gateways.get(name),
    later: async (ms: number) => {
      now += ms
      tick()
      await settle()
    },
  }
}

const shown = (h: Awaited<ReturnType<typeof harness>>) =>
  h.toasts.state.get().filter(toast => toast.id.startsWith('mcp-health-'))

test('an expired sign-in toasts with Sign in and Disable, stays quiet for a day, then nudges again', async () => {
  const world = { servers: [{ name: 'linear' }], status: [row({ name: 'linear', needs_auth: true })] }
  const h = await harness({ world })
  expect(h.ticks).toEqual([CHECK_INTERVAL_MS])
  const [toast] = shown(h)
  expect(toast?.title).toBe('MCP server needs re-authentication')
  expect(toast?.message).toBe('linear MCP needs re-authentication.')
  expect([toast?.action?.label, toast?.secondary?.label]).toEqual(['Sign in', 'Disable'])
  expect(h.kv.get(`${SNOOZE_KEY_PREFIX}work::linear`)).toBe(String(1_000_000 + SNOOZE_MS))
  toast?.action?.run()
  expect(h.opened).toEqual([['work', 'linear']])
  h.toasts.clear(shown(h).map(item => item.id))
  for (let i = 0; i < 47; i += 1) await h.later(CHECK_INTERVAL_MS) // 23.5 hours of sweeps: still snoozed
  expect(shown(h)).toHaveLength(0)
  await h.later(CHECK_INTERVAL_MS)
  expect(shown(h)).toHaveLength(1)
  h.stop()
})

test('Disable turns the server off at the revision it read and says so', async () => {
  const world = { servers: [{ name: 'linear' }], status: [row({ name: 'linear', status: 'failed' })] }
  const h = await harness({ world })
  const [toast] = shown(h)
  expect(toast?.title).toBe('MCP server unreachable')
  expect(toast?.action?.label).toBe('View')
  toast?.secondary?.run()
  await settle()
  const enable = h.gateway()?.calls.find(call => call.method === 'mcp.enable')
  expect(enable?.params).toEqual({ name: 'linear', revision: 'r1', enabled: false })
  expect(h.toasts.state.get()[0]?.message).toBe(
    'linear MCP disabled. Re-enable it any time from Capabilities → MCP.',
  )
  h.stop()
})

test('a snooze stored before a restart holds in a fresh watcher, and lapses on time', async () => {
  const kv = memoryKeyValue()
  kv.set(`${SNOOZE_KEY_PREFIX}work::linear`, String(1_000_000 + 60_000))
  const world = { servers: [{ name: 'linear' }], status: [row({ name: 'linear', needs_auth: true })] }
  const h = await harness({ world, kv })
  expect(shown(h)).toHaveLength(0)
  await h.later(CHECK_INTERVAL_MS)
  expect(shown(h)).toHaveLength(1)
  h.stop()
})

test('a local server that is down never nags; a remote one does; off and plugin servers are not judged', async () => {
  const world = {
    servers: [{ name: 'editor' }, { name: 'remote' }, { name: 'off', enabled: false }],
    status: [
      row({ name: 'editor', status: 'failed', local: true }),
      row({ name: 'remote', status: 'failed' }),
      row({ name: 'off', status: 'failed' }),
      row({ name: 'bundled', status: 'failed', source: 'plugin' }),
    ],
  }
  const h = await harness({ world, connection: 'conn-7' })
  expect(shown(h).map(toast => toast.id)).toEqual(['mcp-health-conn-7::work::remote'])
  h.stop()
})

test('reconnects during a sweep ask for one more sweep, not one each', async () => {
  const world = { servers: [{ name: 'linear' }], status: [row({ name: 'linear' })] }
  const h = await harness({ world })
  const fake = h.gateway()
  expect(fake?.statusReads()).toBe(1)
  fake?.hold(true)
  await h.later(CHECK_INTERVAL_MS)
  expect(fake?.statusReads()).toBe(2)
  for (let i = 0; i < 3; i += 1) {
    h.connected.set(false)
    h.connected.set(true)
  }
  await settle()
  expect(fake?.statusReads()).toBe(2)
  fake?.hold(false)
  fake?.release()
  await settle()
  expect(fake?.statusReads()).toBe(3)
  h.stop()
})

test('a sweep for an agent the window has left records nothing; the new agent is read from its own backend', async () => {
  const world = { servers: [{ name: 'linear' }], status: [row({ name: 'linear', needs_auth: true })] }
  const kv = memoryKeyValue()
  kv.set(`${SNOOZE_KEY_PREFIX}work::linear`, String(1_000_000 + SNOOZE_MS))
  const h = await harness({ world, kv })
  h.gateway()?.hold(true)
  await h.later(SNOOZE_MS)
  h.profile.set('home')
  h.gateway()?.release()
  await settle()
  expect(shown(h).map(toast => toast.id)).toEqual(['mcp-health-home::linear'])
  expect(h.gateway('home')?.calls.map(call => call.method)).toEqual(['hello', 'mcp.list', 'mcp.status'])
  h.stop()
})
