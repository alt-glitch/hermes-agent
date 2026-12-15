import { afterEach, expect, test } from 'bun:test'
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { field, lineTransport, newRequestId, parseJson, type Json } from '@hermes/wire'
import { parseLaunch } from '../../src/launch'
import { TerminalApp } from '../../src/run/app'
import type { Key } from '../../src/run/key'
import { NIGHT } from '../../src/views/palette'
import { Backend } from '../../src/wire/backend'

const homes: string[] = []
afterEach(() => {
  for (const dir of homes.splice(0)) rmSync(dir, { recursive: true, force: true })
})

async function start(accepted = true) {
  const home = mkdtempSync(join(tmpdir(), 'hermes-test-secret-'))
  homes.push(home)
  const launch = parseLaunch({ HERMES_HOME: home }, [], '/work', '1')
  const backend = new Backend({ ...launch, argv: [], env: {} }, () => {})
  let session: Json = null
  let seq = 0
  const frames: string[] = []
  const calls: Json[] = []
  const io = lineTransport(raw => {
    const request = parseJson(raw)
    if (request === undefined) throw new Error('Invalid request')
    const method = field(request, 'method')
    const params = field(request, 'params')
    const reply = (result: Json) =>
      io.push(JSON.stringify({ jsonrpc: '2.0', id: field(request, 'id'), result }) + '\n')
    if (method === 'hello')
      return reply({ protocol: 1, server_version: 'test', home, profile: 'default', pid: 1, epoch: 'epoch' })
    if (method === 'session.follow') {
      session = field(params, 'session') ?? null
      return reply({ epoch: 'epoch', head: 0 })
    }
    if (method === 'commands.list') return reply({ commands: [] })
    calls.push(request)
    if (method === 'turn.respond') return reply({ accepted })
    io.push(
      JSON.stringify({
        jsonrpc: '2.0',
        id: field(request, 'id'),
        error: { code: -32601, message: 'unsupported', data: { kind: 'method_not_found' } },
      }) + '\n',
    )
  })
  const app = new TerminalApp(
    launch,
    backend,
    { theme: NIGHT, density: 'compact', toolLines: 3, status: 'line' },
    () => ({ cols: 100, rows: 28 }),
    // The card over the rows is a Solid view (tests/property/prompt-card.test.tsx draws it); here the
    // frame records which prompt it is handed, so the secret's isolation covers it too.
    (screen, over) => {
      const p = over.card?.frame.prompt
      const card = p?.kind === 'secret' ? `\n[card ${p.name}: ${p.description}]` : ''
      frames.push(screen.rows.map(r => r.map(s => s.text).join('')).join('\n') + card)
    },
    () => {},
  )
  const attach = async () => {
    const hello = await backend.client.attach(io.transport)
    app.connectionChanged({ s: 'ready', hello })
    await new Promise(resolve => setTimeout(resolve, 0))
  }
  await attach()
  const emit = (event: Json) =>
    io.push(
      JSON.stringify({
        jsonrpc: '2.0',
        method: 'event',
        params: { session, epoch: 'epoch', seq: ++seq, event },
      }) + '\n',
    )
  emit({ kind: 'reset', state: null })
  calls.length = 0
  const ask = () => {
    const id = newRequestId()
    emit({
      kind: 'prompt.opened',
      prompt: {
        kind: 'secret',
        id,
        turn: newRequestId(),
        call: null,
        name: 'TEST_KEY',
        description: 'Provide test token',
      },
    })
    return id
  }
  const close = (id: string) =>
    emit({ kind: 'prompt.closed', prompt: id, outcome: 'withdrawn', reason: 'cancelled' })
  const key = (name: Key['name'], text = '') => {
    const stroke: Key = { name, text, ctrl: false, alt: false, shift: false }
    app.key(stroke)
  }
  const paste = (value: string) => app.paste(value)
  const history = () =>
    existsSync(join(home, '.hermes_history')) ? readFileSync(join(home, '.hermes_history'), 'utf8') : ''
  const answers = () => calls.filter(c => field(c, 'method') === 'turn.respond').map(c => field(c, 'params'))
  const reconnect = async () => {
    app.connectionChanged({ s: 'lost', code: 1 })
    backend.client.detach()
    await attach()
  }
  return { ask, key, paste, frames, calls, home, session, answers, history, close, reconnect }
}

const which = 'the terminal UI'
test(
  which + ' isolates secret input from display, ordinary draft, disk, commands and file completion',
  async () => {
    const t = await start()
    t.paste('keep my draft')
    const prompt = t.ask()
    t.paste('/syntheticX')
    t.key('backspace')
    t.paste(' @private.png')
    t.key('enter')
    await new Promise(resolve => setTimeout(resolve, 0))
    expect(t.history()).toBe('')
    expect(t.frames.join('\n')).not.toContain('synthetic')
    expect(t.frames.join('\n')).not.toContain('@private.png')
    expect(t.frames.join('\n')).toContain('Provide test token')
    expect(t.frames.join('\n')).toContain('****')
    expect(t.calls.map(c => field(c, 'method'))).toEqual(['turn.respond'])
    expect(t.answers()).toEqual([
      { session: t.session, prompt, answer: { kind: 'secret', value: '/synthetic @private.png' } },
    ])
    expect(existsSync(join(t.home, 'tui-pending-inputs'))).toBe(false)
    t.close(prompt)
    expect(t.frames.at(-1)).toContain('keep my draft')
  },
)

test(which + ' drops private buffers at withdrawal and disconnect, never resubmits a decision', async () => {
  const t = await start()
  const first = t.ask()
  t.paste('obsolete-secret')
  t.close(first)
  const prompt = t.ask()
  t.paste('disconnected-secret')
  await t.reconnect()
  t.paste('fresh-value')
  t.key('enter')
  t.key('enter')
  await t.reconnect()
  expect(t.answers()).toEqual([
    { session: t.session, prompt, answer: { kind: 'secret', value: 'fresh-value' } },
  ])
  expect(t.history()).toBe('')
  expect(t.frames.join('\n')).not.toMatch(/obsolete-secret|disconnected-secret|fresh-value/)
  t.close(prompt)
  const cancel = t.ask()
  t.paste('decline')
  t.key('escape')
  expect(t.answers().at(-1)).toEqual({
    session: t.session,
    prompt: cancel,
    answer: { kind: 'secret', value: null },
  })
})

test(which + ' handles rejected answers and uses a cursor over masked graphemes', async () => {
  const t = await start(false)
  const prompt = t.ask()
  t.paste('/cancel')
  t.key('enter')
  await new Promise(resolve => setTimeout(resolve, 0))
  t.paste('/tmp/file.png')
  t.key('home')
  t.key('delete')
  t.key('end')
  t.key('left')
  t.paste('👩‍💻x')
  t.key('backspace')
  expect(t.frames.at(-1)).toContain('***▍*')
  t.key('enter')
  expect(t.answers()).toEqual(
    ['/cancel', 'tmp/file.pn👩‍💻g'].map(value => ({
      session: t.session,
      prompt,
      answer: { kind: 'secret', value },
    })),
  )
  expect(t.calls).toHaveLength(2)
  expect(t.history()).toBe('')
  expect(t.frames.join('\n')).not.toMatch(/file.png|👩‍💻|\/cancel/)
})
