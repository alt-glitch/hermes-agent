/** Drive actual OpenTUI key handling through the wire while one reply is withheld. */
import { afterEach, expect, test } from 'bun:test'
import {
  chmodSync,
  existsSync,
  mkdirSync,
  renameSync,
  symlinkSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from 'node:fs'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { field, lineTransport, newRequestId, parseJson, type Json } from '@hermes/wire'
import { parseLaunch } from '../../src/launch'
import { TerminalApp } from '../../src/run/app'
import { NIGHT } from '../../src/views/palette'
import { Backend } from '../../src/wire/backend'

const homes: string[] = []
afterEach(() => {
  for (const home of homes.splice(0)) rmSync(home, { recursive: true, force: true })
})
const tick = () => new Promise(resolve => setTimeout(resolve, 0))
const attachment = { id: newRequestId(), name: 'diagram.png', mime: 'image/png', size: 51 }

async function start(edit: (text: string) => Promise<string | null> = async () => null, resume?: string) {
  const home = mkdtempSync(join(tmpdir(), 'hermes-test-input-'))
  homes.push(home)
  const dir = join(home, 'tui-pending-inputs')
  // /new is how these cases switch chats; its confirm card (main's default) is tested in the integration suite.
  const launch = parseLaunch(
    { HERMES_HOME: home, HERMES_TUI_RESUME: resume, HERMES_TUI_NO_CONFIRM: '1' },
    [],
    '/work',
    '1',
  )
  const backend = new Backend({ ...launch, argv: [], env: {} }, () => {})
  const calls: Json[] = []
  const stops: Json[] = []
  const resumes: Json[] = []
  const history = {
    rows: [] as Json[],
    opened: [] as Json[],
    saved: {} as Record<string, Json>,
    reads: [] as (() => void)[],
    hold: false,
  }
  const held: Array<(result: Json) => void> = []
  let session: Json = null
  let frame = ''
  let seq = 0
  let serverSeq = 0
  const subscriptions = { deny: false, hold: false, left: [] as Json[], current: () => session }
  const io = lineTransport(raw => {
    const r = parseJson(raw)
    const method = field(r, 'method')
    const params = field(r, 'params')
    const reply = (result: Json) =>
      io.push(JSON.stringify({ jsonrpc: '2.0', id: field(r, 'id'), result }) + '\n')
    if (method === 'hello')
      return reply({ protocol: 1, home, profile: 'default', epoch: 'epoch', pid: 1, server_version: 'test' })
    if (method === 'session.follow') {
      // The server's own stream (session null) is followed beside the conversation's.
      const followed = field(params, 'session') ?? null
      if (followed === null) return reply({ epoch: 'epoch', head: 0 })
      session = followed
      if (subscriptions.deny)
        return io.push(
          JSON.stringify({
            jsonrpc: '2.0',
            id: field(r, 'id'),
            error: { code: -32602, message: 'rejected', data: { kind: 'invalid_params' } },
          }) + '\n',
        )
      if (subscriptions.hold) {
        subscriptions.hold = false
        held.push(reply)
        return
      }
      return reply({ epoch: 'epoch', head: 0 })
    }
    if (method === 'session.unfollow') {
      subscriptions.left.push(field(params, 'session') ?? null)
      return reply({ ok: true })
    }
    if (method === 'sessions.messages') return reply({ messages: history.rows, more: false })
    if (method === 'sessions.get') {
      const id = field(params, 'session') ?? null
      history.opened.push(id)
      history.saved = {
        id,
        title: null,
        source: 'tui',
        model: 'fake',
        provider: 'custom',
        started_at: 1,
        last_active_at: 2,
        message_count: history.rows.length,
        preview: '',
        pinned: false,
        archived: false,
        unread: false,
        project: null,
        parent: null,
        title_source: null,
        first_branch_message: null,
        cwd: '/work',
        usage: {
          input_tokens: 0,
          output_tokens: 0,
          cache_read_tokens: 0,
          cache_write_tokens: 0,
          reasoning_tokens: 0,
          api_calls: 0,
          cost_usd: null,
          context_tokens: 0,
          prompt_tokens: 0,
          model_seconds: 0,
        },
        ended: false,
        system_prompt_chars: 0,
        reasoning: null,
      }
      const saved = history.saved
      if (!history.hold) return reply(saved)
      history.reads.push(() => reply(saved))
      return
    }
    if (method === 'models.plan' && field(params, 'args') === '')
      return reply({ step: { kind: 'pick', provider: null }, persist: false, revision: 'first' })
    if (method === 'commands.list') return reply({ commands: [] })
    if (method === 'turn.interrupt') {
      stops.push(params ?? null)
      return reply({ turn: field(params, 'turn') ?? null })
    }
    if (method === 'turn.resume') {
      resumes.push(params ?? null)
      return reply({ turn: null })
    }
    if (
      [
        'turn.send',
        'turn.unqueue',
        'attachments.add_path',
        'sessions.rewind',
        'commands.run',
        'models.plan',
        'models.set_default',
        'models.list',
        'sessions.list',
        'sessions.query',
        'sessions.update',
      ].includes(String(method))
    ) {
      if (params === undefined) throw new Error('no params')
      calls.push(params)
      held.push(reply)
      return
    }
    io.push(
      JSON.stringify({
        jsonrpc: '2.0',
        id: field(r, 'id'),
        error: { code: -32601, message: 'unsupported', data: { kind: 'method_not_found' } },
      }) + '\n',
    )
  })
  const app = new TerminalApp(
    launch,
    backend,
    { theme: NIGHT, density: 'compact', toolLines: 3, status: 'line' },
    () => ({ cols: 100, rows: 30 }),
    s => {
      frame = s.rows.map(row => row.map(p => p.text).join('')).join('\n')
    },
    () => {},
    { write: () => {}, status: () => {}, notify: () => {}, copy: () => false, suspend: () => {}, edit },
  )
  const emit = (event: Json, owner: Json = session) =>
    io.push(
      JSON.stringify({
        jsonrpc: '2.0',
        method: 'event',
        params: { session: owner, epoch: 'epoch', seq: owner === null ? ++serverSeq : ++seq, event },
      }) + '\n',
    )
  const attach = async () => {
    const hello = await backend.client.attach(io.transport)
    app.connectionChanged({ s: 'ready', hello })
    emit({ kind: 'reset', state: null })
    await tick()
  }
  await attach()
  const files = () => (existsSync(dir) ? readdirSync(dir).filter(n => n.endsWith('.json')) : [])
  const journal = () => files().map(n => parseJson(readFileSync(join(dir, n), 'utf8')))
  const reply = async (result: Json) => {
    const finish = held.shift()
    if (!finish) throw new Error('No pending call')
    finish(result)
    await tick()
  }
  const key = (name: string, alt = false) =>
    app.key({ name, alt, text: alt ? '' : name, ctrl: false, shift: false })
  const send = (text: string) => {
    app.paste(text)
    key('return')
  }
  const reconnect = async () => {
    io.end()
    app.connectionChanged({ s: 'lost', code: 1 })
    held.length = 0
    await tick()
    await attach()
  }
  return {
    home,
    subscriptions,
    history,
    app,
    session,
    emit,
    key,
    send,
    calls,
    stops,
    resumes,
    dir,
    journal,
    reply,
    reconnect,
    frame: () => frame,
  }
}

test('unwritable input journal leaves the OpenTUI draft editable without contacting the model', async () => {
  const t = await start()
  writeFileSync(t.dir, 'occupied')
  t.send('preserve this draft')
  await tick()
  expect(t.calls).toHaveLength(0)
  expect(t.frame()).toContain('preserve this draft')
  expect(t.frame()).toContain('not saved')
})

test('a lost send receipt keeps text and file ids together and requires one deliberate retry', async () => {
  const t = await start()
  t.app.paste('/work/diagram.png')
  await t.reply(attachment)
  t.send('view attached')
  const params = t.calls.at(-1)
  if (params === undefined) throw new Error('Missing send')
  const request = field(params, 'request')
  expect(field(params, 'attachments')).toEqual([attachment.id])
  expect(t.journal()).toHaveLength(1)
  await t.reconnect()
  expect(t.frame()).toContain('Alt+K')
  t.app.paste('new draft')
  t.key('k', true)
  t.key('k', true)
  await tick()
  expect(t.calls).toEqual([{ path: '/work/diagram.png' }, params, params])
  await t.reply({ request: request ?? null, status: 'done', turn: null, duplicate: true })
  expect(t.journal()).toHaveLength(0)
  expect(t.frame()).toContain('new draft')
  expect(t.frame()).not.toContain('Alt+K')
})

test('a resend the server answers unknown (lost with a server that died) says so and is not retried', async () => {
  // harness 34: the turn was stored and never answered; resent with the same id it is never run again
  const t = await start()
  t.send('lost one')
  const params = t.calls.at(-1)
  if (params === undefined) throw new Error('Missing send')
  const request = field(params, 'request')
  await t.reconnect()
  expect(t.frame()).toContain('Alt+K')
  t.key('k', true)
  await tick()
  await t.reply({ request: request ?? null, status: 'unknown', turn: null, duplicate: true })
  expect(t.journal()).toHaveLength(0)
  expect(t.frame()).toContain('Hermes stopped while answering this')
  expect(t.frame()).not.toContain('Alt+K')
  t.key('up') // what the notice says: ↑ brings the message back to send as a new one
  expect(t.frame()).toMatch(/❯ lost one/)
})

test('Alt+K stays available if the retry cannot be journaled', async () => {
  const t = await start()
  t.send('waiting')
  const params = t.calls.at(-1)
  expect(t.journal()).toHaveLength(1)
  await t.reconnect()
  expect(t.frame()).toContain('Alt+K')
  // The disk refuses the retry's record: nothing is sent, the input stays pending and on disk.
  chmodSync(t.dir, 0o500)
  try {
    t.key('k', true)
    await tick()
  } finally {
    chmodSync(t.dir, 0o700)
  }
  expect(t.calls.at(-1)).toBe(params)
  expect(t.frame()).toContain('Alt+K')
  expect(t.journal().map(input => field(input, 'text'))).toEqual(['waiting'])
})

test("a notice on the server's own stream is said once in the chat on screen", async () => {
  // users' first-open index build tells clients on the server stream (EventFrame.session null).
  const t = await start()
  const notice = {
    kind: 'notice',
    id: 'index-build',
    level: 'info',
    text: 'Hermes is indexing this profile.',
  }
  t.emit({ kind: 'reset', state: null }, null) // a follow's first frame
  t.emit(notice, null)
  await tick()
  t.emit(notice, null)
  await tick()
  expect(t.frame().split('Hermes is indexing this profile.')).toHaveLength(2)
})

test('an attachment reply cannot land in a newly opened chat', async () => {
  const t = await start()
  t.app.paste('/work/diagram.png')
  t.send('/new')
  await tick()
  await t.reply(attachment)
  expect(t.frame()).not.toContain('diagram.png')
  t.send('without files')
  expect(field(t.calls.at(-1), 'session')).not.toBe(t.session)
  expect(field(t.calls.at(-1), 'attachments')).toBeUndefined()
})

test('an outstanding withdrawal cannot insert its text in a newly opened chat', async () => {
  const t = await start()
  const old = { request: newRequestId(), text: 'old words', mode: 'queue', attachments: [], held: false }
  t.emit({ kind: 'queue.changed', held: false, lost: [], queue: [old] })
  t.key('up')
  t.send('/new')
  await tick()
  await t.reply({ removed: true })
  expect(t.frame()).not.toContain('old words')
  expect(t.journal().map(input => field(input, 'text'))).toEqual(['old words'])
})

test('a withdrawal restores attachment ownership along with text', async () => {
  const t = await start()
  const old = {
    request: newRequestId(),
    text: 'take this back',
    mode: 'queue',
    attachments: [attachment],
    held: false,
  }
  t.emit({ kind: 'queue.changed', held: false, lost: [], queue: [old] })
  t.key('up')
  await t.reply({ removed: true })
  expect(t.frame()).toContain('take this back')
  expect(t.frame()).toContain('diagram.png')
  t.key('return')
  expect(field(t.calls.at(-1), 'attachments')).toEqual([attachment.id])
})

test('a delayed editor result cannot overwrite another chat', async () => {
  const edited = Promise.withResolvers<string>()
  const t = await start(() => edited.promise)
  t.app.key({ name: 'g', ctrl: true, alt: false, shift: false, text: '' })
  t.send('/new')
  t.app.paste('other draft')
  edited.resolve('saved text')
  await tick()
  expect(t.frame()).toContain('other draft')
  expect(t.frame()).not.toContain('saved text')
})

test('a mismatched send receipt cannot remove pending text', async () => {
  const t = await start()
  t.send('mine')
  await t.reply({ request: newRequestId(), status: 'done', turn: null, duplicate: true })
  expect(t.journal().map(input => field(input, 'text'))).toEqual(['mine'])
  expect(t.frame()).toContain('Alt+K')
})

test('a prompt waits for a pending image without sending a partial message', async () => {
  const t = await start()
  t.app.paste('/work/diagram.png')
  t.send('with image')
  expect(t.calls).toHaveLength(1)
  expect(t.frame()).toContain('with image')
  await t.reply(attachment)
  expect(t.calls).toHaveLength(1)
  t.key('return')
  expect(field(t.calls.at(-1), 'attachments')).toEqual([attachment.id])
})

test('a misplaced or ambiguous record never becomes a fresh text retry', async () => {
  const t = await start()
  mkdirSync(t.dir)
  const destination = { sid: t.session, profileHome: t.home }
  for (const extra of [
    { destination: { ...destination, profileHome: '/other' } },
    { destination: { ...destination, profile: 'different' } },
    { attachments: [{ path: '/work/legacy.png', mime: 'image/png' }] },
    { legacyAttempted: true },
    { controlMethod: 'turn.steer' },
    { replaces: 12 },
    { preparedText: { value: 'no' } },
  ]) {
    const submissionId = newRequestId()
    writeFileSync(
      join(t.dir, submissionId + '.json'),
      JSON.stringify({
        submissionId,
        destination,
        text: 'private draft',
        display: 'private draft',
        ...extra,
      }),
    )
  }
  await t.reconnect()
  expect(t.frame()).toContain('Invalid pending input')
  expect(t.frame()).not.toContain('private draft')
  t.key('k', true)
  await tick()
  expect(t.calls).toEqual([])
  expect(t.journal()).toHaveLength(7)
})

test('a linked journal cannot receive private drafts', async () => {
  const t = await start()
  const elsewhere = join(t.home, 'other')
  mkdirSync(elsewhere)
  symlinkSync(elsewhere, t.dir, 'junction')
  t.send('private message')
  await tick()
  expect(t.calls).toEqual([])
  expect(readdirSync(elsewhere)).toEqual([])
  expect(t.frame()).toContain('private message')
})

test('a directory handoff cannot cause an earlier receipt to remove a new owner’s record', async () => {
  const t = await start()
  t.send('waiting')
  const input = t.journal()[0]
  const request = field(input, 'submissionId')
  if (typeof request !== 'string') throw new Error('Missing request')
  const old = t.home + '-before'
  renameSync(t.home, old)
  homes.push(old)
  mkdirSync(t.dir, { recursive: true })
  const record = join(t.dir, request + '.json')
  writeFileSync(record, 'new owner')
  await t.reply({ request, status: 'started', turn: null, duplicate: false })
  expect(readFileSync(record, 'utf8')).toBe('new owner')
  t.send('cannot deliver')
  await tick()
  expect(t.calls).toHaveLength(1)
})

test('after rapid navigation a delayed subscription cannot show a private prompt in the next chat', async () => {
  const t = await start()
  t.subscriptions.hold = true
  t.send('/new')
  const old = t.subscriptions.current()
  t.send('/new')
  const newest = t.subscriptions.current()
  await tick()
  expect(old).not.toBe(newest)
  t.emit({ kind: 'reset', state: null }, old)
  t.emit(
    {
      kind: 'prompt.opened',
      prompt: {
        kind: 'secret',
        id: newRequestId(),
        turn: newRequestId(),
        call: null,
        name: 'OLD',
        description: 'Previous chat only',
      },
    },
    old,
  )
  expect(t.frame()).not.toContain('Previous chat only')
  await t.reply({ epoch: 'epoch', head: 0 })
  expect(t.subscriptions.left).toEqual([t.session, old])
  t.emit({ kind: 'reset', state: null })
  t.emit({
    kind: 'queue.changed',
    held: false,
    lost: [],
    queue: [{ request: newRequestId(), text: 'current queue', mode: 'queue', attachments: [], held: false }],
  })
  expect(t.frame()).toContain('current queue')
  void t.app.stop()
  expect(t.subscriptions.left).toEqual([t.session, old, newest])
})

test('a refused stream keeps the draft and never sends into a chat it cannot display', async () => {
  const t = await start()
  t.subscriptions.deny = true
  t.send('/new')
  await tick()
  t.send('pending draft')
  await tick()
  expect(t.frame()).toContain('pending draft')
  expect(t.frame()).toContain('Cannot follow this chat')
  expect(t.calls).toHaveLength(0)
  t.subscriptions.deny = false
  await t.reconnect()
  expect(t.frame()).toContain('pending draft')
  t.key('return')
  expect(t.calls.map(c => field(c, 'text'))).toEqual(['pending draft'])
})

test('Enter cannot dispatch before an outstanding registration is accepted', async () => {
  const t = await start()
  t.subscriptions.hold = true
  t.send('/new')
  t.send('draft during registration')
  await tick()
  expect(t.calls).toHaveLength(0)
  expect(t.frame()).toContain('draft during registration')
  await t.reply({ epoch: 'epoch', head: 0 })
  await tick()
  expect(t.calls.map(c => field(c, 'text'))).toEqual(['draft during registration'])
})

function sentPicture(t: Awaited<ReturnType<typeof start>>) {
  const id = newRequestId()
  const message = {
    id,
    role: 'user',
    created_at: 1,
    display_kind: null,
    widget: null,
    parts: [
      { kind: 'text', text: 'read this' },
      { kind: 'attachment', attachment: attachment.id, name: attachment.name, mime: attachment.mime },
    ],
  }
  t.history.rows.push(message)
  t.emit({ kind: 'turn.started', turn: 'one', request: id, message })
  t.emit({ kind: 'reset', state: null })
  t.key('escape')
  t.key('escape')
  return id
}

test('an in-flight rewind retains original files and words without replacing a newer draft', async () => {
  const t = await start()
  const id = sentPicture(t)
  expect(field(t.calls[0], 'through')).toBe(id)
  t.app.paste('newer draft')
  await t.reply({ removed: [id], text: 'read this', last_message: null })
  expect(t.frame()).toContain('newer draft')
  expect(t.journal()).toHaveLength(1)
  t.key('k', true)
  expect(field(t.calls.at(-1), 'attachments')).toEqual([attachment.id])
  expect(field(t.calls.at(-1), 'text')).toBe('read this')
  expect(t.frame()).toContain('newer draft')
})

test('a rewind stages the original before removal and restores its attachment for editing', async () => {
  const t = await start()
  const id = sentPicture(t)
  expect(field(t.journal()[0], 'replaces')).toBe(id)
  t.emit({ kind: 'history.rewound', removed: [id] })
  await t.reply({ removed: [id], text: 'read this', last_message: null })
  expect(t.journal()).toEqual([])
  expect(t.frame()).toContain(attachment.name)
  t.send(' again')
  expect(field(t.calls.at(-1), 'attachments')).toEqual([attachment.id])
  expect(field(t.calls.at(-1), 'text')).toBe('read this again')
})

test('no rewind without a recovery copy, and no duplicate from an already-gone row', async () => {
  const t = await start()
  writeFileSync(t.dir, 'blocked')
  sentPicture(t)
  expect(t.calls).toEqual([])
  const gone = await start()
  sentPicture(gone)
  await gone.reply({ removed: [], text: 'do not restore', last_message: null })
  expect(gone.frame()).not.toContain('do not restore')
  expect(gone.journal()).toEqual([])
})

for (const removed of [true, false]) {
  test(`a lost rewind reply is checked against fresh history (removed=${removed})`, async () => {
    const t = await start()
    sentPicture(t)
    if (removed) t.history.rows = []
    await t.reconnect()
    expect(t.history.opened).toEqual([t.session])
    expect(t.journal()).toHaveLength(removed ? 1 : 0)
    expect(t.calls).toHaveLength(1)
    t.key('k', true)
    expect(t.calls).toHaveLength(removed ? 2 : 1)
    if (removed) expect(field(t.calls.at(-1), 'attachments')).toEqual([attachment.id])
  })
}

test('reconnecting a fresh draft cannot re-open a launch-time resume target', async () => {
  const t = await start(undefined, 'previous')
  expect(t.history.opened).toEqual(['previous'])
  t.send('/new')
  await tick()
  t.app.paste('private follow-up')
  const fresh = t.subscriptions.current()
  expect(fresh).not.toBe('previous')
  await t.reconnect()
  expect(t.history.opened).toEqual(['previous'])
  expect(t.frame()).toContain('private follow-up')
  t.key('return')
  expect(field(t.calls.at(-1), 'session')).toBe(fresh)
})

const offered = { provider: 'custom:lab', model: 'solver' }
const models = {
  current: null,
  providers: [
    {
      id: offered.provider,
      name: 'Lab',
      configured: true,
      auth_type: '',
      key_env: '',
      aliases: [],
      credential: null,
      models: [{ id: offered.model, name: 'Lab Solver', context_length: null, reasoning_levels: [] }],
    },
  ],
}

test('a late branch cannot open or print in a newer chat', async () => {
  const t = await start()
  t.send('/branch')
  t.send('/new')
  await tick()
  const fresh = t.subscriptions.current()
  t.app.paste('private follow-up')
  await t.reply({ output: 'old branch', session: 'previous', lines: [], effect: null })
  expect(t.history.opened).toEqual([])
  expect(t.frame()).not.toContain('old branch')
  t.key('return')
  expect(field(t.calls.at(-1), 'session')).toBe(fresh)
})

test('a command returns an exact session ID, even if that ID spells latest', async () => {
  const t = await start()
  t.send('/branch')
  await t.reply({ output: '', session: 'latest', lines: [], effect: null })
  expect(t.history.opened).toEqual(['latest'])
  expect(t.subscriptions.current()).toBe('latest')
})

test('a late /model menu cannot capture Enter in another chat', async () => {
  const t = await start()
  t.send('/model')
  await tick() // the plan is ready, but the picker data is still in flight
  t.send('/new')
  await tick()
  t.app.paste('independent draft')
  await t.reply(models)
  t.key('return')
  expect(field(t.calls.at(-1), 'text')).toBe('independent draft')
})

test("the switcher's late pages cannot capture Enter in another chat once it closed", async () => {
  const t = await start()
  // The switcher's frame opens at once (its rows arrive into it); Esc closes it before they do.
  t.send('/sessions')
  await tick()
  t.key('escape')
  t.send('/new')
  await tick()
  t.app.paste('independent draft')
  const page = { rows: [], next: null, used: 'none', took_ms: 1 }
  await t.reply(page)
  await t.reply(page)
  t.key('return')
  expect(field(t.calls.at(-1), 'text')).toBe('independent draft')
})

test('a draft model selection affects its own first send without writing the profile', async () => {
  const t = await start()
  t.send('/model')
  await tick()
  await t.reply(models)
  expect(t.frame()).toContain('Lab Solver')
  t.key('return')
  expect(t.calls).toHaveLength(1)
  t.send('draft model')
  expect(field(field(t.calls.at(-1), 'create'), 'model')).toEqual(offered)
  t.send('/new')
  await tick()
  t.send('fresh')
  expect(field(field(t.calls.at(-1), 'create'), 'model')).toBeUndefined()
})

test('a stored chat cannot dispatch to the previous provider while a model change is pending', async () => {
  const t = await start(undefined, 'previous')
  t.send('/model')
  await tick()
  await t.reply(models)
  // The picker starts on the chat's current model (main Ink): move to the offered one, then choose it.
  t.key('down')
  t.key('return')
  expect(t.calls.at(-1)).toEqual({ session: 'previous', model: offered })
  t.send('send to solver')
  expect(t.calls).toHaveLength(2)
  expect(t.frame()).toContain('send to solver')
  await t.reply({ ...t.history.saved, ...offered })
  expect(t.frame()).toContain('solver')
  t.key('return')
  expect(field(t.calls.at(-1), 'session')).toBe('previous')
  expect(field(t.calls.at(-1), 'text')).toBe('send to solver')
})

test('a stored chat model cannot follow a late response to the next draft', async () => {
  const t = await start(undefined, 'previous')
  t.send('/model')
  await tick()
  await t.reply(models)
  // The picker starts on the chat's current model (main Ink): move to the offered one, then choose it.
  t.key('down')
  t.key('return')
  t.send('/new')
  await tick()
  await t.reply({ ...t.history.saved, ...offered })
  expect(t.frame()).not.toContain('solver')
  t.send('send to default')
  expect(field(field(t.calls.at(-1), 'create'), 'model')).toBeUndefined()
})

test('the newest navigation wins when two stored page reads overlap', async () => {
  const t = await start()
  t.history.hold = true
  t.send('/branch')
  await t.reply({ output: '', session: 'earlier', lines: [], effect: null })
  t.send('/branch')
  await t.reply({ output: '', session: 'later', lines: [], effect: null })
  expect(t.history.opened).toEqual(['earlier', 'later'])
  t.history.reads[0]?.()
  await tick()
  expect(t.subscriptions.current()).toBe(t.session)
  t.history.reads[1]?.()
  await tick()
  expect(t.subscriptions.current()).toBe('later')
})

test('an explicit resume ID opens the named session without showing the picker', async () => {
  const t = await start()
  t.send('/resume previous')
  await tick()
  expect(t.history.opened).toEqual(['previous'])
  expect(t.subscriptions.current()).toBe('previous')
})

test('leaving a stored chat before model resolution cancels both session and global writes', async () => {
  const t = await start(undefined, 'previous')
  t.send('/model solver --global')
  expect(t.calls).toEqual([{ args: 'solver --global', current: { provider: 'custom', model: 'fake' } }])
  t.send('/new')
  await tick()
  await t.reply({
    step: { kind: 'apply', choice: offered, reasoning: 'high' },
    persist: true,
    revision: 'prior',
  })
  expect(t.calls).toHaveLength(1)
  t.send('same profile')
  expect(field(field(t.calls.at(-1), 'create'), 'model')).toBeUndefined()
})

test('a saved model change uses the same profile revision and effort as the session', async () => {
  const t = await start(undefined, 'previous')
  t.send('/model solver --global --reasoning high')
  await t.reply({
    step: { kind: 'apply', choice: offered, reasoning: 'high' },
    persist: true,
    revision: 'prior',
  })
  expect(t.calls.at(-1)).toEqual({ session: 'previous', model: offered, reasoning: 'high' })
  await t.reply({ ...t.history.saved, ...offered, reasoning: 'high' })
  expect(t.calls.at(-1)).toEqual({ choice: offered, reasoning: 'high', revision: 'prior' })
  await t.reply(models)
  expect(t.frame()).toContain('Saved as the default')
})

const userMessage = (id: string, text: string) => ({
  id,
  role: 'user',
  created_at: 1,
  display_kind: null,
  widget: null,
  parts: [{ kind: 'text', text }],
})

test('a stop names the turn on screen, so a late one cannot stop the queued turn after it', async () => {
  // Harness 24 / main a218e81c0d: the server refuses a stop for a turn that already ended; the client must say
  // which turn it means. Esc Esc while turn one runs names turn one, even if it reaches the server as turn two runs.
  const t = await start()
  const usage = {
    input_tokens: 0,
    output_tokens: 0,
    cache_read_tokens: 0,
    cache_write_tokens: 0,
    reasoning_tokens: 0,
    context_tokens: 0,
    prompt_tokens: 0,
    model_seconds: 0,
    api_calls: 1,
    cost_usd: null,
  }
  const one = newRequestId()
  t.emit({ kind: 'turn.started', turn: 'one', request: one, message: userMessage(one, 'first') })
  await tick()
  t.key('escape')
  t.key('escape')
  await tick()
  t.emit({
    kind: 'turn.finished',
    request: one,
    turn: 'one',
    outcome: 'answered',
    error: null,
    failure: null,
    stopped_by: 'nobody',
    withheld: false,
    usage,
  })
  await tick()
  // Idle: Esc Esc and Ctrl+C stop nothing.
  t.key('escape')
  t.key('escape')
  t.app.key({ name: 'c', alt: false, text: '', ctrl: true, shift: false })
  await tick()
  const two = newRequestId()
  t.emit({ kind: 'turn.started', turn: 'two', request: two, message: userMessage(two, 'second') })
  await tick()
  t.app.key({ name: 'c', alt: false, text: '', ctrl: true, shift: false })
  await tick()
  const session = t.subscriptions.current()
  expect(t.stops).toEqual([
    { session, turn: 'one', hold: true },
    { session, turn: 'two', hold: true },
  ])
})

test('a stop is said once: the end row, with no notice repeating it; another stop keeps its words', async () => {
  const t = await start()
  const usage = {
    input_tokens: 0,
    output_tokens: 0,
    cache_read_tokens: 0,
    cache_write_tokens: 0,
    reasoning_tokens: 0,
    context_tokens: 0,
    prompt_tokens: 0,
    model_seconds: 0,
    api_calls: 1,
    cost_usd: null,
  }
  const run = async (turn: string, error: string) => {
    const id = newRequestId()
    const message = { id, role: 'user', created_at: 1, display_kind: null, widget: null, parts: [] }
    t.emit({
      kind: 'turn.started',
      turn,
      request: id,
      message: { ...message, parts: [{ kind: 'text', text: turn }] },
    })
    await tick()
    t.key('escape')
    expect(t.frame()).toContain('esc again to interrupt')
    t.key('escape')
    await tick()
    expect(t.frame()).not.toContain('esc again') // the second Esc acted: the hint has nothing left to say
    t.emit({
      kind: 'turn.finished',
      request: id,
      turn,
      outcome: 'interrupted',
      error,
      failure: null,
      stopped_by: 'user',
      withheld: false,
      usage,
    })
    await tick()
  }
  await run('one', 'interrupted')
  expect(t.frame().match(/stopped by you/g)).toHaveLength(1)
  expect(
    t
      .frame()
      .split('\n')
      .filter(l => l.trim().endsWith('interrupted')),
  ).toEqual([])
  await run('two', 'the session was closed')
  expect(t.frame().match(/stopped by you/g)).toHaveLength(1) // turn one's; turn two was not stopped by the person
  expect(t.frame()).toContain('■ stopped · ')
  expect(t.frame()).toContain('the session was closed')
})

test("after a person's stop the queue is on hold, says so, and Enter on an empty line runs it (harness 33)", async () => {
  const t = await start()
  const usage = {
    input_tokens: 0,
    output_tokens: 0,
    cache_read_tokens: 0,
    cache_write_tokens: 0,
    reasoning_tokens: 0,
    context_tokens: 0,
    prompt_tokens: 0,
    model_seconds: 0,
    api_calls: 1,
    cost_usd: null,
  }
  const one = newRequestId()
  const queued = newRequestId()
  t.emit({ kind: 'turn.started', turn: 'one', request: one, message: userMessage(one, 'first') })
  t.emit({
    kind: 'queue.changed',
    queue: [{ request: queued, text: 'and then deploy it', mode: 'queue', attachments: [], held: false }],
    held: false,
    lost: [],
  })
  await tick()
  expect(t.frame()).toContain('queued and then deploy it')
  t.key('escape')
  t.key('escape')
  await tick()
  expect(t.stops.at(-1)).toMatchObject({ turn: 'one', hold: true })
  t.emit({
    kind: 'turn.finished',
    request: one,
    turn: 'one',
    outcome: 'interrupted',
    error: 'interrupted',
    failure: null,
    stopped_by: 'user',
    withheld: false,
    usage,
  })
  t.emit({
    kind: 'queue.changed',
    queue: [{ request: queued, text: 'and then deploy it', mode: 'queue', attachments: [], held: true }],
    held: true,
    lost: [],
  })
  await tick()
  expect(t.frame()).toContain('on hold and then deploy it')
  expect(t.frame()).toContain('stopped: enter on an empty line runs them')
  expect(t.resumes).toEqual([])
  t.key('return')
  await tick()
  expect(t.resumes).toEqual([{ session: t.subscriptions.current() }])
})
