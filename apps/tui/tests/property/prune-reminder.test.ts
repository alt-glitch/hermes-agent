import { expect, test } from 'bun:test'
import { field, lineTransport, parseJson, type Json } from '@hermes/wire'
import { parseLaunch } from '../../src/launch'
import { TerminalApp } from '../../src/run/app'
import { NIGHT } from '../../src/views/palette'
import type { Screen } from '../../src/views/screen'
import { Backend } from '../../src/wire/backend'

const wait = () => new Promise(resolve => setTimeout(resolve, 0))

async function start(delayed = false) {
  const launch = parseLaunch({ HERMES_HOME: '/nonexistent' }, [], '/work', '1')
  const backend = new Backend({ ...launch, argv: [], env: {} }, () => {})
  const size = { cols: 120, rows: 36 }
  const screens: Screen[] = []
  const app = new TerminalApp(
    launch,
    backend,
    { theme: NIGHT, density: 'compact', toolLines: 3, status: 'line' },
    () => size,
    frame => screens.push(frame),
    () => {},
  )
  const sent: string[] = []
  const offer = {
    offer: 'notice',
    lines: ['Only 1 GB remains.', 'Review ended chats before enabling deletion.'],
  }
  let active = true
  let profile = 'default'
  let release: (() => void) | undefined
  const io = lineTransport(raw => {
    const message = parseJson(raw)
    const method = field(message, 'method')
    if (typeof method !== 'string') throw new Error('bad method')
    sent.push(method)
    const respond = (result: Json) =>
      io.push(JSON.stringify({ jsonrpc: '2.0', id: field(message, 'id'), result }) + '\n')
    if (method === 'hello')
      return respond({
        protocol: 1,
        server_version: 'test',
        home: launch.home,
        profile,
        pid: 1,
        epoch: 'epoch',
      })
    if (method === 'session.follow') return respond({ epoch: 'epoch', head: 0 })
    if (method === 'commands.list') return respond({ commands: [] })
    if (method === 'commands.run') {
      if (field(field(message, 'params'), 'line') === '/autoprune later') active = false
      return respond({
        output: active ? 'Still undecided' : 'Remind me later',
        session: null,
        lines: [],
        effect: null,
      })
    }
    if (method === 'sessions.prune_advice' && profile === 'default') {
      if (delayed && active) {
        release = () => respond(offer)
        return
      }
      return respond(active ? offer : { offer: null, lines: [] })
    }
    io.push(
      JSON.stringify({
        jsonrpc: '2.0',
        id: field(message, 'id'),
        error: { code: -32601, message: 'unsupported', data: { kind: 'method_not_found' } },
      }) + '\n',
    )
  })
  const ready = async () => {
    const hello = backend.client.hello
    if (!hello) throw new Error('No hello')
    app.connectionChanged({ s: 'ready', hello })
    await wait()
  }
  const screen = () => (screens.at(-1)?.rows ?? []).map(row => row.map(span => span.text).join('')).join('\n')
  /** A slash line typed into the composer and sent with Enter. */
  const slash = async (line: string) => {
    for (const ch of line) app.key({ name: ch, text: ch, ctrl: false, alt: false, shift: false })
    app.key({ name: 'return', text: '\r', ctrl: false, alt: false, shift: false })
    await wait()
    await wait()
  }
  await backend.client.attach(io.transport)
  await ready()
  const reconnect = async (next = profile) => {
    profile = next
    app.connectionChanged({ s: 'lost', code: 1 })
    backend.client.detach()
    await backend.client.attach(io.transport)
    await ready()
  }
  return { app, backend, launch, reconnect, sent, screen, slash, release: () => release?.() }
}

test('terminal shows a low-disk reminder once and only the typed decision is sent', async () => {
  const { reconnect, sent, screen, slash } = await start()
  expect(screen()).toContain('/autoprune on|off|later')
  expect(screen()).toContain('Review ended chats before enabling deletion.')
  await reconnect()
  await slash('/autoprune status')
  // After a reconnect and a command the offer is not said again; its one-line reminder stays, once.
  expect(screen().match(/Only 1 GB remains/g) ?? []).toHaveLength(0)
  expect(screen().match(/\/autoprune on\|off\|later/g)).toHaveLength(1)
  await slash('/autoprune later')
  await reconnect()
  expect(screen()).not.toContain('/autoprune on|off|later')
  expect(sent.filter(m => m === 'commands.run')).toHaveLength(2)
  expect(sent).not.toContain('sessions.prune_decide')
})

test('a late startup offer cannot undo a later decision or block the composer', async () => {
  const { sent, release, screen, slash } = await start(true)
  expect(sent).toContain('sessions.prune_advice')
  await slash('/autoprune later')
  release()
  await wait()
  expect(screen()).not.toContain('Only 1 GB remains')
  expect(screen()).not.toContain('/autoprune on|off|later')
})

test('the notice wraps and keeps the cursor visible in a short window', async () => {
  const started = await start()
  void started.app.stop()
  const { backend, launch } = started
  const hello = backend.client.hello
  if (!hello) throw new Error('No hello')
  const size = { cols: 39, rows: 23 }
  const screens: Screen[] = []
  const app = new TerminalApp(
    launch,
    backend,
    { theme: NIGHT, density: 'compact', toolLines: 3, status: 'line' },
    () => size,
    frame => screens.push(frame),
    () => {},
  )
  app.connectionChanged({ s: 'ready', hello })
  await wait()
  const text = () =>
    screens
      .at(-1)
      ?.rows.flatMap(row => row.map(span => span.text))
      .join('')
      .replaceAll(/\s/g, '')
  expect(text()).toContain('Reviewendedchatsbeforeenablingdeletion.')
  size.rows = 5
  app.render()
  const cursor = screens.at(-1)?.cursor
  expect(cursor).toBeTruthy()
  expect(cursor?.row).toBeLessThan(size.rows)
  void app.stop()
})

test('a replacement backend cannot inherit a different profile’s reminder', async () => {
  const { reconnect, screen, sent } = await start()
  expect(screen()).toContain('/autoprune on|off|later')
  await reconnect('other')
  expect(screen()).not.toContain('/autoprune on|off|later')
  expect(sent).not.toContain('commands.run')
})
