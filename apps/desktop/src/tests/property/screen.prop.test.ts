import { expect, test } from 'bun:test'
import {
  newRequestId,
  newSessionId,
  parseId,
  type DisplayFrame,
  type LiveTool,
  type Transport,
} from '@hermes/wire'
import { createBackends, secureScreenSocket } from '../../app/backends'
import { emptyTranscript } from '../../transcript/reduce'
import type { LiveTurnMirror } from '../../transcript/types'
import { screenKey, screenPanel, startedScreenTool } from '../../workspace/screen'

const gateway = (profile: string, frame: () => Promise<DisplayFrame>, screenSecure = true) => {
  let deliver: (text: string) => void
  let lost: (reason: string) => void
  const calls: string[] = []
  const transport: Transport = {
    listen(reply, drop) {
      deliver = reply
      lost = drop
    },
    close() {},
    send(text) {
      const { method, id } = JSON.parse(text) as { method: string; id: number }
      calls.push(method)
      const reply = (result: unknown) => deliver(JSON.stringify({ jsonrpc: '2.0', id, result }))
      if (method === 'hello')
        reply({ profile, home: '/profile', pid: 1, protocol: 1, epoch: 'test', server_version: 'dev' })
      else if (method === 'display.frame') void frame().then(reply)
      else reply({ ok: true })
    },
  }
  return { profile, connection: 'lab', screenSecure, transport, calls, drop: () => lost('offline') }
}

const frame = (jpeg: string): DisplayFrame => ({
  status: {
    running: true,
    control: 'self',
    width: 640,
    height: 480,
    generation: 'one',
    blocker: null,
    installable: false,
    memory_available_mb: null,
    memory_limit_mb: null,
  },
  jpeg,
})

const settled = () => new Promise<void>(resolve => setTimeout(resolve, 0))

test('retiring a profile cuts off its client and a late dial cannot grant access to its namesake', async () => {
  const primary = gateway('default', async () => frame('home'))
  const old = gateway('old', async () => frame('private'))
  const current = gateway('old', async () => frame('replacement'))
  const delayed = Promise.withResolvers<typeof old>()
  let dials = 0
  const backends = await createBackends(async profile => {
    if (!profile) return primary
    dials++
    if (dials === 1) return old
    if (dials === 2) return delayed.promise
    return current
  }, '1')
  const first = await backends.client('old')
  const reconnecting = backends.reconnect('old')
  await settled()
  backends.retire('old')
  expect(backends.screenAllowed(first)).toBe(false)
  expect(backends.attached('old').get()).toBe(false)
  await expect(first.call('display.frame')).rejects.toThrow()
  const next = await backends.client('old')
  expect(next).not.toBe(first)
  delayed.resolve(old)
  await expect(reconnecting).rejects.toThrow()
  expect(await backends.client('old')).toBe(next)
  expect(backends.screenAllowed(next)).toBe(true)
  expect(backends.attached('old').get()).toBe(true)
  expect((await next.call('display.frame')).jpeg).toBe('replacement')
  expect(backends.connected.get()).toBe(true)
  expect(dials).toBe(3)
})

test('retiring before hello does not let an obsolete connection erase its replacement', async () => {
  const primary = gateway('default', async () => frame('home'))
  const old = gateway('other', async () => frame('retired'))
  const replacement = gateway('other', async () => frame('current'))
  const late = Promise.withResolvers<typeof old>()
  let attempts = 0
  const backends = await createBackends(async name => {
    if (!name) return primary
    return ++attempts === 1 ? late.promise : replacement
  }, '1')
  const pending = backends.client('other')
  backends.retire('other')
  const current = await backends.client('other')
  late.resolve(old)
  await expect(pending).rejects.toThrow()
  expect(old.calls).toEqual([])
  expect(await backends.client('other')).toBe(current)
  expect(backends.screenAttachment('other')?.client).toBe(current)
  expect(attempts).toBe(2)
})

test('a late frame and a pending key cannot cross Screen profiles, even with the same generation', async () => {
  const late = Promise.withResolvers<DisplayFrame>()
  let frames = 0
  const work = gateway('work', async () => (frames++ ? late.promise : frame('work')))
  const other = gateway('other', async () => frame('other'))
  const panel = screenPanel(await createBackends(async name => (name === 'other' ? other : work), '1'))
  const seen: (string | null)[] = []
  panel.view.subscribe(() => seen.push(panel.view.get()?.frame?.jpeg ?? null))
  try {
    panel.open('work')
    await settled()
    panel.watch()
    await settled()
    panel.input({ key: 'a', pressed: true })
    panel.open('other')
    late.resolve(frame('private'))
    await settled()
    expect(seen).not.toContain('private')
    expect(panel.view.get()?.frame?.jpeg).toBe('other')
    expect(work.calls).toEqual(['hello', 'display.frame', 'display.frame', 'display.detach'])
    expect(other.calls).toEqual(['hello', 'display.frame'])
    panel.close()
    panel.open('other', true)
    await settled()
    expect(panel.view.get()).toBeNull()
    expect(other.calls.at(-1)).toBe('display.detach')
  } finally {
    panel.close()
  }
})

test('a disconnected Screen clears immediately and cannot resume over downgraded or unverified sockets', async () => {
  for (const url of ['wss://lab.test/api/ws', 'ws://localhost:30', 'ws://127.0.0.1', 'ws://[::1]'])
    expect(secureScreenSocket(url)).toBe(true)
  for (const url of [
    'ws://lab.test/api/ws',
    'ws://localhost.example.com',
    'ws://localhost@lab.test',
    'invalid',
  ])
    expect(secureScreenSocket(url)).toBe(false)
  let next = gateway('work', async () => frame('work'))
  const backends = await createBackends(async () => next, '1')
  const panel = screenPanel(backends)
  try {
    panel.open('work')
    await settled()
    expect(panel.view.get()?.frame?.jpeg).toBe('work')
    next.drop()
    expect(panel.view.get()?.frame).toBeNull()
    next = gateway('work', async () => frame('insecure'), false)
    await backends.reconnect('work')
    panel.watch()
    await settled()
    expect(panel.view.get()?.error).toContain('secure gateway')
    expect(next.calls).toEqual(['hello'])
    next = gateway('different', async () => frame('unrelated'))
    await expect(backends.reconnect('work')).rejects.toThrow('Expected profile work')
    panel.watch()
    await settled()
    expect(panel.view.get()?.frame).toBeNull()
    expect(next.calls).toEqual(['hello'])
    next = gateway('work', async () => frame('recovered'))
    await backends.reconnect('work')
    panel.watch()
    await settled()
    expect(panel.view.get()?.frame?.jpeg).toBe('recovered')
  } finally {
    panel.close()
  }
})

test('only fresh browser or computer actions in the current turn reveal Screen', () => {
  const id = parseId('TurnId', 'turn')
  const message = parseId('MessageId', 'message')
  const call = parseId('ToolCallId', 'call')
  if (!id || !message || !call) throw new Error('invalid fixture')
  const turn: LiveTurnMirror = {
    id,
    request: newRequestId(),
    startedAt: 1,
    phase: 'tools',
    stopping: false,
    tools: [],
  }
  const before = { ...emptyTranscript(newSessionId()), turn }
  const added = (name: string) => {
    const tool: LiveTool = {
      call,
      message,
      name,
      arguments: '{}',
      status: 'running',
      progress: '',
      end: null,
      preview: null,
      labels: [],
      started_at: 1,
    }
    return { ...before, turn: { ...turn, tools: [tool] } }
  }
  const after = added('computer_use')
  expect(startedScreenTool(before, after)).toBe(true)
  expect(startedScreenTool(before, added('browser_navigate'))).toBe(true)
  expect(startedScreenTool(before, added('terminal'))).toBe(false)
  expect(startedScreenTool(after, after)).toBe(false)
  expect(startedScreenTool(before, { ...after, generation: before.generation + 1 })).toBe(false)
  expect(startedScreenTool({ ...before, turn: null }, after)).toBe(false)
  expect(screenKey('ArrowLeft')).toBe('Left')
  expect(screenKey('toString')).toBeUndefined()
})

test('an automatically revealed panel observes a later tool startup without starting Screen itself', async () => {
  const running = frame('ready')
  const off: DisplayFrame = {
    status: { ...running.status, running: false, control: 'agent', width: 0, height: 0 },
    jpeg: null,
  }
  let first = true
  const main = gateway('work', async () => {
    if (!first) return running
    first = false
    return off
  })
  const panel = screenPanel(await createBackends(async () => main, '1'))
  const appeared = Promise.withResolvers<void>()
  const unsubscribe = panel.view.subscribe(() => {
    if (panel.view.get()?.frame?.jpeg === 'ready') appeared.resolve()
  })
  try {
    panel.open('work', true)
    await settled()
    expect(panel.view.get()?.frame?.status.running).toBe(false)
    await appeared.promise
    expect(main.calls).toEqual(['hello', 'display.frame', 'display.frame'])
  } finally {
    unsubscribe()
    panel.close()
  }
}, 3500)

test('a paste is ordered with keys, refused for observers, and cannot survive a profile switch', async () => {
  const watching = frame('observing')
  const viewer = gateway('observer', async () => ({
    ...watching,
    status: { ...watching.status, control: 'agent' },
  }))
  const owner = gateway('driver', async () => frame('owner'))
  const panel = screenPanel(await createBackends(async name => (name === 'driver' ? owner : viewer), '1'))
  let confirmed = 0
  const accepted = () => {
    confirmed++
  }
  try {
    panel.open('observer')
    await settled()
    panel.paste('private', accepted)
    await settled()
    expect(viewer.calls).toEqual(['hello', 'display.frame'])
    panel.open('driver')
    await settled()
    expect(panel.paste('📎'.repeat(65537), accepted)).toBe(false)
    expect(panel.paste('x\0y', accepted)).toBe(false)
    panel.input({ key: 'a', pressed: true })
    panel.paste('plain 🪴', accepted)
    panel.input({ key: 'a', pressed: false })
    await settled()
    expect(owner.calls).toEqual(['hello', 'display.frame', 'display.input', 'display.paste', 'display.input'])
    expect(confirmed).toBe(1)
    panel.paste('pending', accepted)
    panel.open('observer')
    await settled()
    expect(owner.calls.filter(method => method === 'display.paste')).toHaveLength(1)
    expect(viewer.calls).not.toContain('display.paste')
    expect(confirmed).toBe(1)
  } finally {
    panel.close()
  }
})

test('a sidebar lookup neither dials idle profiles nor borrows a secure connection after a reconnect', async () => {
  const secure = gateway('work', async () => frame('work'))
  const plain = gateway('work', async () => frame('other'), false)
  const dials: (string | null)[] = []
  const backends = await createBackends(async name => {
    dials.push(name)
    return dials.length === 1 ? secure : plain
  }, 'test')
  expect(backends.screenAttachment('idle')).toBeUndefined()
  expect(backends.attached('idle').get()).toBe(false)
  expect(backends.screenAttachment('work')?.client).toBe(await backends.client('work'))
  expect(dials).toEqual([null])
  expect(secure.calls).toEqual(['hello'])
  await backends.reconnect('work')
  expect(backends.attached('work').get()).toBe(true)
  expect(backends.screenAttachment('work')).toBeUndefined()
  expect(plain.calls).toEqual(['hello'])
  expect(dials).toEqual([null, 'work'])
})

test('a new secure handshake drops old sidebar authority even if the wire and server epoch are reused', async () => {
  const first = gateway('work', async () => frame('work'))
  const next = gateway('work', async () => frame('again'))
  const backends = await createBackends(async profile => (profile ? next : first), 'test')
  const previous = backends.screenAttachment('work')
  expect(previous).toBeDefined()
  await backends.reconnect('work')
  const current = backends.screenAttachment('work')
  expect(current?.client).toBe(previous?.client)
  expect(current?.sequence).not.toBe(previous?.sequence)
  expect(next.calls).toEqual(['hello'])
})

test('Start never sends a request while this profile reports a resource blocker', async () => {
  const status = {
    ...frame('ready').status,
    running: false,
    control: 'agent' as const,
    width: 0,
    height: 0,
    blocker: 'Screen needs 1536 MB free. Only 900 MB is available.',
    memory_available_mb: 900,
    memory_limit_mb: 2048,
  }
  const remote = gateway('work', async () => ({ status, jpeg: null }))
  const panel = screenPanel(await createBackends(async () => remote, '1'))
  try {
    panel.open('work')
    await settled()
    expect(panel.view.get()?.frame?.status.blocker).toBe(status.blocker)
    panel.act('display.start')
    await settled()
    expect(remote.calls).toEqual(['hello', 'display.frame'])
  } finally {
    panel.close()
  }
})
