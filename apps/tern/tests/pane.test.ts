import { afterEach, expect, test } from 'bun:test'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { decode, field, lineTransport, parseId, parseJson, WireClient, type Json } from '@hermes/wire'
import { View } from '@stencil-hq/tern'
import { launch } from '../src/launch'
import { Pane } from '../src/pane'
import { view } from '../src/presentation'

const scratch: string[] = []

/** A models.plan step that switches to `model` (the fake backend's plans). */
function applyStep(reasoning: string | null, model = 'New') {
  return { kind: 'apply', choice: { model, provider: 'provider' }, reasoning }
}
afterEach(() => {
  for (const folder of scratch.splice(0)) rmSync(folder, { recursive: true, force: true })
})

function setup(lostReply?: 'accepted' | 'refused', jobCharts?: boolean) {
  const home = mkdtempSync(join(tmpdir(), 'hermes-tern-'))
  scratch.push(home)
  if (jobCharts !== undefined) {
    mkdirSync(join(home, 'hermes-tern'))
    writeFileSync(join(home, 'hermes-tern', 'settings.json'), JSON.stringify({ jobCharts }))
  }
  const spec = launch({
    HERMES_HOME: home,
    TERM: 'xterm',
    TERN_PANE: '93',
    TERN_WINDOW_KEY: 'pane-key',
    TERN_OTHER: 'private',
    HERMES_TERN_LAUNCH: JSON.stringify({
      session_file: join(home, 'quit.json'),
      hermes: ['hermes', '-p', 'test'],
      create: { source: 'tui', cwd: home, max_turns: 3 },
      pane_cwd: home,
      resume: '',
      query: '',
      image: '',
      tool_progress: '',
    }),
  })
  const sent: Json[] = []
  const reviews: { linked: Json } = { linked: {} }
  const reminder = { active: false }
  const refused = new Set<string>()
  const config: Record<string, Json> = {}
  let lost: Json | null = null
  const client = new WireClient({ client: 'hermes-tern' })
  function respond(method: Json | undefined, params: Json | undefined): Json {
    if (typeof method !== 'string') throw new Error('Invalid method')
    switch (method) {
      case 'hello':
        return { protocol: 1, server_version: 'test', home, profile: 'test', pid: 7, epoch: 'epoch' }
      case 'sessions.prune_advice':
        return reminder.active
          ? { offer: 'A', lines: ['Only 1 GB remains.', 'Pruning deletes old sessions.'] }
          : { offer: null, lines: [] }
      case 'commands.run':
        if (field(params, 'line') !== '/autoprune later') throw new Error('Unexpected command')
        reminder.active = false
        return {
          output: 'Snoozed',
          session: null,
          lines: [[{ text: 'Snoozed', tone: 'plain' }]],
          effect: null,
        }
      case 'commands.list':
        return {
          commands: [
            {
              name: 'trail-map',
              category: 'Skills',
              args: '',
              aliases: [],
              description: 'Route instructions',
              runs: 'server',
              shared: true,
            },
          ],
        }
      case 'session.follow':
        return { epoch: 'epoch', head: 0 }
      case 'session.unfollow':
        return { ok: true }
      case 'models.plan': {
        const args = String(field(params, 'args'))
        const sample = { revision: 'before', persist: false, step: applyStep(null) }
        switch (args) {
          case '':
            return { ...sample, step: { kind: 'pick', provider: null } }
          case 'New --provider provider':
            return sample
          case 'New --provider provider --reasoning low --session':
            return { ...sample, step: applyStep('low') }
          case 'New --global':
            return { ...sample, persist: true }
          case 'New --reasoning high --global':
            return { ...sample, persist: true, step: applyStep('high') }
          case 'reset':
            return { ...sample, step: applyStep('inherit', 'M') }
          default:
            throw new Error('Unexpected model plan')
        }
      }
      case 'models.list':
      case 'models.set_default':
        return {
          current: { provider: 'provider', model: 'M' },
          providers: [
            {
              id: 'provider',
              name: 'Provider',
              configured: true,
              auth_type: '',
              key_env: '',
              aliases: [],
              credential: null,
              models: [
                { id: 'New', name: 'New', context_length: null, reasoning_levels: ['none', 'low', 'high'] },
              ],
            },
          ],
        }
      case 'config.get':
        return { values: config, revision: 'before', auxiliary_pins: {}, explicit: Object.keys(config) }
      case 'config.set':
        return { values: {}, revision: 'new', auxiliary_pins: {}, explicit: [] }
      case 'session.info':
        return {
          session: field(params, 'session') ?? '',
          model: field(field(field(params, 'create'), 'model'), 'model') ?? 'M',
          provider: 'provider',
          tools: [],
          cwd: home,
          context_window: 1024,
          reasoning: field(field(params, 'create'), 'reasoning') ?? null,
          reasoning_levels: ['none', 'low', 'high'],
        }
      case 'plugin.call':
        if (field(params, 'method') === 'pull_requests.linked') return { result: reviews.linked }
        return { result: {} }
      case 'turn.respond':
        return { accepted: true, closed: null, reason: null }
      case 'turn.unqueue':
        return { removed: field(params, 'request') !== 'already-started' }
      case 'turn.send':
        return { request: field(params, 'request') ?? null, status: 'done', duplicate: true, turn: null }
      case 'processes.list':
        return { processes: [] }
      case 'delegations.list':
        return { delegations: [] }
      case 'sessions.update':
      case 'sessions.get':
        return {
          id: field(params, 'session') ?? null,
          title: null,
          source: 'tui',
          model: field(field(params, 'model'), 'model') ?? 'M',
          provider: 'provider',
          started_at: 1,
          last_active_at: 3,
          message_count: 2,
          preview: '',
          pinned: false,
          archived: false,
          unread: false,
          project: null,
          parent: null,
          cwd: home,
          ended: false,
          system_prompt_chars: null,
          title_source: null,
          first_branch_message: null,
          reasoning: field(params, 'reasoning') ?? null,
          usage: {
            input_tokens: 4,
            output_tokens: 4,
            cache_read_tokens: 0,
            cache_write_tokens: 0,
            reasoning_tokens: 0,
            api_calls: 1,
            cost_usd: null,
            context_tokens: 8,
            prompt_tokens: 0,
            model_seconds: 1,
          },
        }
      case 'sessions.messages':
        return {
          more: false,
          messages: [
            {
              id: field(lost, 'request') ?? null,
              role: 'user',
              parts: [{ kind: 'text', text: field(lost, 'text') ?? null }],
              created_at: 1,
              display_kind: null,
              widget: null,
            },
            {
              id: 'reply1',
              role: 'assistant',
              parts: [{ kind: 'text', text: 'Already answered' }],
              created_at: 2,
              display_kind: null,
              widget: null,
            },
          ],
        }
      default:
        throw new Error('Unexpected call ' + method)
    }
  }
  const io = lineTransport(text => {
    const data = parseJson(text)
    if (!data) throw new Error('Bad outbound frame')
    sent.push(data)
    const id = field(data, 'id')
    const method = field(data, 'method')
    if (method === 'turn.send' && lostReply && !lost) {
      lost = field(data, 'params') ?? null
      io.end()
      return
    }
    const result =
      (method === 'models.plan' &&
        ['New --bogus', 'New --global --session', 'New --provider unknown --global'].includes(
          String(field(field(data, 'params'), 'args')),
        )) ||
      (method === 'turn.send' && lostReply !== 'accepted') ||
      (typeof method === 'string' && refused.has(method))
        ? { error: { message: 'Refused', code: -32602, data: { kind: 'invalid_params' } } }
        : method === 'sessions.get' && lostReply === 'refused'
          ? { error: { message: 'Not saved', code: -32001, data: { kind: 'not_found' } } }
          : { result: respond(method, field(data, 'params')) }
    io.push(JSON.stringify({ jsonrpc: '2.0', id, ...result }) + '\n')
  })
  const display = () => View.from(view(app))
  const sheets: (string | null)[] = []
  const app = new Pane(
    client,
    spec,
    display,
    () => client.detach(),
    css => sheets.push(css),
  )
  return { home, spec, client, io, sent, app, display, reviews, refused, config, sheets, reminder }
}

for (const outcome of ['accepted', 'refused'] as const) {
  test('a lost first reply is retried exactly once and ' + outcome, async () => {
    const { app, client, io, sent } = setup(outcome)
    await client.attach(io.transport)
    await app.start()
    const profileCalls = (method: string) =>
      sent.filter(
        call => field(call, 'method') === method && field(field(call, 'params'), 'session') === null,
      )
    expect(profileCalls('session.follow')).toHaveLength(1)
    app.chat.draft.set('Once')
    app.chat.attachments.push(
      decode('Attachment', { id: 'image1', name: 'image', mime: 'image/png', size: 4 }),
    )
    await app.run(() => app.submit())
    expect(app.online).toBe(false)
    expect(app.chat.unconfirmed?.attachments).toEqual(app.chat.attachments.map(item => item.id))
    const first = app.chat.unconfirmed
    if (!first) throw new Error('Unconfirmed prompt lost')
    await client.attach(io.transport)
    await app.reconnected()
    expect(app.online).toBe(true)
    expect(app.chat.unconfirmed).toBeNull()
    const calls = sent.filter(data => field(data, 'method') === 'turn.send')
    expect(calls.map(call => decode('Send', field(call, 'params')))).toEqual([first, first])
    if (outcome === 'accepted') {
      expect(app.chat.draft.text).toBe('')
      expect(app.chat.attachments).toHaveLength(0)
      expect(app.chat.transcript.rows().map(row => row.text)).toEqual(['Once', 'Already answered'])
    } else {
      expect(app.error).toBe('Refused')
      expect(app.chat.draft.text).toBe('Once')
      expect(app.chat.attachments).toHaveLength(1)
      expect(app.chat.transcript.rows()).toHaveLength(0)
    }
    expect(profileCalls('session.follow')).toHaveLength(2)
    expect(client.cursor(null)).not.toBeNull()
    await app.close()
    expect(profileCalls('session.unfollow')).toHaveLength(1)
    expect(client.cursor(null)).toBeNull()
    expect(client.cursor(app.chat.id)).toBeNull()
  })
}

test('a real TSP tree, profile-local viewer registration, refused send and clean quit', async () => {
  const { app, display, client, io, home, sent } = setup()
  expect(display().find('dock.draft')?.kind).toBe('editor')
  await client.attach(io.transport)
  await app.start()
  const session = app.chat.id
  expect(field(sent[1], 'method')).toBe('session.follow')
  expect(field(sent[1], 'params')).toEqual({ session: null, epoch: null, after: null })
  expect(field(sent[2], 'method')).toBe('plugin.call')
  expect(field(sent[2], 'params')).toEqual({
    plugin: 'hermes-tern',
    method: 'viewer.set',
    session,
    params: { pid: process.pid, tern: { TERN_PANE: '93', TERN_WINDOW_KEY: 'pane-key' } },
  })
  const marker = join(home, 'plugin-data/hermes-tern/panes/93.json')
  expect(field(parseJson(readFileSync(marker, 'utf8')), 'session_id')).toBe(session)
  app.chat.draft.insert('Retain this text')
  await app.run(() => app.submit())
  expect(app.error).toBe('Refused')
  expect(app.chat.draft.text).toBe('Retain this text')
  expect(app.chat.transcript.rows()).toEqual([])
  expect(display().find('dock.error')?.props['text']).toBe('Refused')
  expect(field(field(field(sent.at(-1), 'params'), 'create'), 'max_turns')).toBe(3)
  await app.close()
  expect(existsSync(marker)).toBe(false)
  expect(field(field(sent.at(-1), 'params'), 'method')).toBe('viewer.clear')
})

test('secret and multiple choice prompts leave the draft and history private', async () => {
  const { app, display, client, io, home, sent } = setup()
  await client.attach(io.transport)
  await app.start()
  app.chat.draft.set('unsubmitted message')
  const turn = 'turn1'
  function prompt(data: Json) {
    app.chat.apply(decode('Event', { kind: 'prompt.opened', prompt: data }))
    return display()
  }
  const sheet = prompt({
    kind: 'secret',
    turn,
    id: 'secret1',
    call: null,
    name: 'KEY',
    description: 'Enter credential',
  })
  expect(sheet.regions[1]?.children.find(t => t.kind === 'input')?.props['secret']).toBe(true)
  app.chat.form?.editor.set('sensitive')
  await app.submit()
  expect(field(field(sent.at(-1), 'params'), 'answer')).toEqual({ kind: 'secret', value: 'sensitive' })
  app.chat.apply(
    decode('Event', { kind: 'prompt.closed', prompt: 'secret1', outcome: 'answered', reason: null }),
  )
  prompt({
    kind: 'clarify',
    turn,
    id: 'q',
    call: null,
    expires_at: null,
    locked: {},
    questions: [
      { id: 'a', question: 'Colors?', multi_select: true, choices: ['red', 'blue'] },
      { id: 'b', question: 'Which?', multi_select: false, choices: [] },
    ],
  })
  app.chat.form?.pick('blue')
  app.chat.form?.pick('red')
  await app.submit()
  app.chat.form?.editor.set('both')
  await app.submit()
  expect(field(field(sent.at(-1), 'params'), 'answer')).toEqual({
    kind: 'clarify',
    answers: { a: ['blue', 'red'], b: 'both' },
  })
  expect(app.chat.draft.text).toBe('unsubmitted message')
  expect(existsSync(join(home, '.hermes_history'))).toBe(false)
  expect(JSON.stringify(display().regions)).not.toContain('sensitive')
  await app.close()
})

test('palette completion, background controls and a live review guide share one surface', async () => {
  const { app, display, client, io, reviews, home } = setup()
  await client.attach(io.transport)
  await app.start()
  app.chat.draft.set('/att')
  expect(app.suggestions[0]?.name).toBe('/attach')
  await app.key({ name: 'tab', shift: false, meta: false, ctrl: false, alt: false })
  expect(app.chat.draft.text).toBe('/attach ')
  const delegation = {
    id: 'deleg_test',
    parent: app.chat.id,
    mode: 'background',
    call: null,
    started_at: 1,
    children: [
      {
        index: 0,
        goal: 'Inspect changes',
        subagent: 'sa-1',
        session: 'child',
        model: 'm',
        tokens: { input: 0, output: 0, cache_read: 0, reasoning: 0, calls: 0 },
        state: { kind: 'running', since: 1, activity: 'Reading', tools: 2 },
      },
    ],
  }
  app.chat.apply(decode('Event', { kind: 'delegation.changed', delegation }))
  const process = job(app.chat.id)
  app.chat.apply(decode('Event', { kind: 'process.changed', process }))
  reviews.linked = {
    linked: [
      {
        host: 'github.com',
        url: 'https://github.com/Owner/repo/pull/2',
        repository: 'Owner/repo',
        number: 2,
      },
    ],
    guides: {
      'owner/repo#2': {
        summary: 'Review together',
        stops: [{ title: 'Start here', notes: 'Read this', files: ['file.ts'], questions: ['Why?'] }],
      },
    },
  }
  function deliver(seq: number, event: Json) {
    const params = { seq, epoch: 'epoch', session: app.chat.id, event }
    io.push(JSON.stringify({ jsonrpc: '2.0', method: 'event', params }) + '\n')
  }
  deliver(0, { kind: 'reset', state: null })
  deliver(1, { kind: 'plugin.event', plugin: 'hermes-tern', event: 'pull_requests.changed', payload: {} })
  await new Promise(resolve => setImmediate(resolve))
  const file = join(home, 'plugin-data/hermes-tern/panes/93.prs.json')
  expect(readFileSync(file, 'utf8')).toContain('Review together')
  const text = JSON.stringify(display().regions[0]?.wire())
  for (const label of ['Stop process', 'Send draft to agent', 'View chat', 'Review together', 'Start here'])
    expect(text).toContain(label)
  expect(display().find('main.activity')?.children).toHaveLength(2)
  await app.open(null)
  expect(readFileSync(file, 'utf8')).not.toContain('Review together')
  await app.close()
  expect(existsSync(file)).toBe(false)
})

function job(session: string) {
  return {
    id: 'job1',
    command: 'check',
    cwd: '/work',
    backend: 'local',
    pty: false,
    started_by: { session, turn: 1, call: null, via: 'terminal' },
    started_at: 1,
    notify: true,
    heartbeat_s: 0,
    persist: false,
    state: { kind: 'running', since: 1 },
    watch: { patterns: [], hits: 0, off: null },
    output: {
      seen: 1,
      kept: 1,
      tail: 'latency=14ms\nlatency=12ms',
      tail_cut: 0,
      truncated: false,
      receipt: null,
      read: false,
    },
    reattached_at: null,
  }
}

for (const preference of [true, false, undefined]) {
  test('redacted process charts with jobCharts ' + String(preference), async () => {
    const { app, display, client, io, sent } = setup(undefined, preference)
    await client.attach(io.transport)
    await app.start()
    const chat = app.chat
    const process = job(chat.id)
    chat.apply(decode('Event', { kind: 'process.changed', process }))
    const charts = chat.activity.charts
    const tree = () => JSON.stringify(display().regions[0]?.wire())
    await chat.activity.tick(app)
    if (preference === false) {
      expect(charts.states.size).toBe(0)
      expect(tree()).not.toContain('Chart redacted')
      await app.close()
      return
    }
    if (preference === undefined) {
      expect(tree()).toContain('Chart redacted')
      expect(charts.states.size).toBe(0)
      await charts.request(client, chat.id, decode('Process', process))
    }
    const state = charts.states.get(process.id)
    if (state?.kind !== 'pending') throw new Error('Missing model request')
    const params = field(sent.at(-1), 'params')
    expect(field(params, 'method')).toBe('charts.author')
    expect(field(field(params, 'params'), 'user')).toBe(process.output.tail)
    const answer = { title: 'Latency', unit: 'ms', marker: 'latency=', column: 1 }
    function result(request: string) {
      chat.apply(
        decode('Event', {
          kind: 'plugin.event',
          plugin: 'hermes-tern',
          event: 'charts.authored',
          payload: { job: request, answer },
        }),
      )
    }
    result('another-pane')
    expect(charts.states.get(process.id)?.kind).toBe('pending')
    result(state.request)
    expect(tree()).toContain('"series":[14,12]')
    process.output.tail += '\nlatency=8ms'
    chat.apply(decode('Event', { kind: 'process.changed', process }))
    expect(tree()).toContain('"series":[14,12,8]')
    await app.close()
  })
}

test('a chart model cannot supply code and late replies cannot overwrite new requests', async () => {
  const { app, client, io } = setup()
  await client.attach(io.transport)
  await app.start()
  const { id, activity } = app.chat
  const charts = activity.charts
  const process = decode('Process', job(id))
  async function request() {
    await charts.request(client, id, process)
    const pending = charts.states.get(process.id)
    if (pending?.kind !== 'pending') throw new Error('Missing model request')
    return pending
  }
  const first = await request()
  charts.receive({
    job: first.request,
    answer: {
      title: 'Latency',
      unit: 'ms',
      marker: '(a+)+$',
      column: 1,
    },
  })
  expect(charts.states.get(process.id)?.kind).toBe('failed')
  const retry = await request()
  expect(charts.expire(retry.expires)).toBe(true)
  const next = await request()
  charts.receive({ job: retry.request, error: true })
  expect(charts.states.get(process.id)).toEqual(next)
  await app.close()
})

test('the pane offers a workspace skill and sends it as a user turn even in steer mode', async () => {
  const { app, client, io, sent, home } = setup()
  await client.attach(io.transport)
  await app.start()
  const list = sent.find(call => field(call, 'method') === 'commands.list')
  expect(field(list, 'params')).toEqual({ session: app.chat.id, cwd: home })
  app.chat.draft.set('/trai')
  expect(app.suggestions[0]?.name).toBe('/trail-map')
  app.mode = 'steer'
  app.chat.draft.set('/trail-map route home')
  await app.run(() => app.submit())
  const params = field(sent.at(-1), 'params')
  expect(field(sent.at(-1), 'method')).toBe('turn.send')
  expect(field(params, 'skill')).toBe(true)
  expect(field(params, 'mode')).toBe('queue')
  expect(app.chat.draft.text).toBe('/trail-map route home')
  await app.close()
})

test('queue editing retains draft and files, lost races leave the draft untouched and Alt+Enter steers once', async () => {
  const { app, client, io, sent, display } = setup()
  await client.attach(io.transport)
  await app.start()
  const chat = app.chat
  const press = (name: string) => app.key({ name, alt: true, meta: false, ctrl: false, shift: false })
  chat.turn = parseId('TurnId', 't1')
  function queue(request: string, text: string, attachments: Json[] = []) {
    chat.apply(
      decode('Event', {
        kind: 'queue.changed',
        held: false,
        lost: [],
        queue: [{ request, text, attachments, mode: 'queue', held: false }],
      }),
    )
  }
  chat.draft.set('My text')
  queue('already-started', 'Too late')
  await press('up')
  expect(chat.draft.text).toBe('My text')
  expect(app.error).toContain('already started')
  queue('edit-me', 'Queued', [{ id: 'image1', name: 'image', mime: 'image/png', size: 4 }])
  await press('up')
  expect(chat.draft.text).toBe('Queued\nMy text')
  expect(chat.attachments[0]?.name).toBe('image')
  chat.attachments.length = 0
  chat.draft.set('')
  queue('steer-me', 'Adjust course')
  expect(JSON.stringify(display().regions[1]?.wire())).toContain('Steer')
  await press('enter')
  const steer = field(sent.at(-1), 'params')
  expect(field(sent.at(-2), 'method')).toBe('turn.unqueue')
  expect(field(steer, 'mode')).toBe('steer')
  expect(field(steer, 'request')).not.toBe('steer-me')
  expect(field(steer, 'text')).toBe('Adjust course')
  expect(app.mode).toBe('queue')
  expect(chat.draft.text).toBe('Adjust course')
  expect(chat.queue).toHaveLength(0)
  await app.close()
})

test('draft options reach the first send and never change a later new conversation', async () => {
  const { app, client, io, sent, display } = setup()
  await client.attach(io.transport)
  await app.start()
  await app.command('/model')
  expect(display().find('dock.model-picker')?.kind).toBe('card')
  await app.command('/model New --provider provider')
  await app.command('/effort')
  expect(display().find('dock.effort-picker')?.kind).toBe('card')
  await app.command('/reasoning high')
  app.chat.draft.set('Hello')
  await app.run(() => app.submit())
  const create = () => field(field(sent.at(-1), 'params'), 'create')
  expect(create()).toEqual({
    ...app.spec.create,
    model: { model: 'New', provider: 'provider' },
    reasoning: 'high',
  })
  expect(sent.map(call => field(call, 'method'))).not.toContain('sessions.update')
  expect(sent.map(call => field(call, 'method'))).not.toContain('config.set')
  await app.command('/new')
  app.chat.draft.set('Later')
  await app.run(() => app.submit())
  expect(decode('NewSession', create())).toEqual(app.spec.create)
  await app.close()
})

test('the stored chat owns its next-turn settings and only --global changes its profile', async () => {
  const { app, client, io, sent, refused, config } = setup()
  await client.attach(io.transport)
  await app.start()
  const session = app.chat.id
  app.chat.header = await client.call('sessions.get', { session })
  const calls = (method: string) =>
    sent.filter(frame => field(frame, 'method') === method).map(frame => field(frame, 'params'))
  await app.command('/model New --provider provider --reasoning low --session')
  expect(calls('sessions.update')).toEqual([
    { session, model: { provider: 'provider', model: 'New' }, reasoning: 'low' },
  ])
  expect(calls('models.set_default')).toHaveLength(0)
  await app.key({ name: 'tab', shift: true, meta: false, ctrl: false, alt: false })
  expect(calls('sessions.update').at(-1)).toEqual({ session, reasoning: 'high' })
  expect(calls('config.set')).toHaveLength(0)
  await app.command('/model New --global')
  expect(calls('models.set_default')).toEqual([
    { choice: { provider: 'provider', model: 'New' }, revision: 'before' },
  ])
  await app.command('/effort off --global')
  expect(calls('config.set')).toEqual([{ revision: 'before', changes: { 'agent.reasoning_effort': 'none' } }])
  config['model.reasoning_effort'] = false
  await app.command('/effort high --global')
  expect(calls('config.set').at(-1)).toEqual({
    revision: 'before',
    changes: { 'model.reasoning_effort': 'high' },
  })
  refused.add('config.set')
  await app.command('/effort low --global')
  expect(app.chat.header.reasoning).toBe('low')
  expect(app.chat.transcript.rows().at(-1)?.text).toContain('saving the default failed')
  await app.close()
})

test('the same revision saves a model and effort together and reset restores only the chat', async () => {
  const { app, client, io, sent } = setup()
  await client.attach(io.transport)
  await app.start()
  const calls = (method: string) =>
    sent.filter(frame => field(frame, 'method') === method).map(frame => field(frame, 'params'))
  await app.command('/model New --reasoning high --global')
  expect(calls('models.plan')).toEqual([
    { args: 'New --reasoning high --global', current: { provider: 'provider', model: 'M' } },
  ])
  expect(calls('models.set_default')).toEqual([
    { choice: { provider: 'provider', model: 'New' }, reasoning: 'high', revision: 'before' },
  ])
  expect(calls('config.set')).toEqual([])
  await app.command('/model reset')
  expect(app.chat.create.model).toEqual({ provider: 'provider', model: 'M' })
  expect(app.chat.create.reasoning).toBeNull()
  expect(calls('models.set_default')).toHaveLength(1)
  await app.close()
})

test('bad flags, unsupported settings and failed writes preserve the command and previous selection', async () => {
  const { app, client, io, sent, refused } = setup()
  await client.attach(io.transport)
  await app.start()
  const command = async (line: string) => {
    app.chat.draft.set(line)
    await app.run(() => app.submit())
    expect(app.error).not.toBe('')
    expect(app.chat.draft.text).toBe(line)
  }
  await command('/model New --bogus')
  await command('/model New --global --session')
  await command('/model New --provider unknown --global')
  await command('/effort ultra --global')
  refused.add('session.info')
  await command('/model New --global')
  expect(app.chat.create).toEqual(app.spec.create)
  const header = await client.call('sessions.get', { session: app.chat.id })
  app.chat.header = header
  refused.add('sessions.update')
  await command('/effort low --global')
  expect(app.chat.header).toBe(header)
  expect(sent.map(call => field(call, 'method'))).not.toContain('models.set_default')
  expect(sent.map(call => field(call, 'method'))).not.toContain('config.set')
  await app.close()
})

test('theme preview cancels without writing and a confirmed theme preserves sibling settings', async () => {
  const { app, client, io, home, display, sheets, config, sent } = setup(undefined, false)
  const file = join(home, 'hermes-tern', 'settings.json')
  const stored = { jobCharts: false, thoughts: false, unfamiliar: { name: 'keep' }, theme: 'nous' }
  writeFileSync(file, JSON.stringify(stored))
  await client.attach(io.transport)
  await app.start()
  expect(app.showReasoning).toBe(false)
  expect(sheets.at(-1)).toContain('light-dark(#956E00, #F5B820)')
  await app.command('/theme')
  expect(display().find('layer')?.kind).toBe('picker')
  const key = (name: string) => app.key({ name, shift: false, meta: false, ctrl: false, alt: false })
  await key('down')
  expect(sheets.at(-1)).toContain('light-dark(#D89B04, #FFBF00)')
  await key('escape')
  expect(display().find('layer')).toBeUndefined()
  expect(sheets.at(-1)).toContain('#F5B820')
  expect(readFileSync(file, 'utf8')).toBe(JSON.stringify(stored))
  config['display.skin'] = 'slate'
  await app.command('/theme')
  await key('down')
  await key('enter')
  expect(display().find('layer')).toBeUndefined()
  expect(sheets.at(-1)).toContain('#7eb8f6')
  expect(parseJson(readFileSync(file, 'utf8'))).toEqual({ ...stored, theme: 'skin' })
  config['display.skin'] = 'ares'
  const params = { seq: 0, epoch: 'epoch', session: null, event: { kind: 'reset', state: null } }
  io.push(JSON.stringify({ jsonrpc: '2.0', method: 'event', params }) + '\n')
  const changed = { ...params, seq: 1, event: { kind: 'config.changed', keys: ['display.skin'] } }
  io.push(JSON.stringify({ jsonrpc: '2.0', method: 'event', params: changed }) + '\n')
  await new Promise(resolve => setImmediate(resolve))
  expect(sheets.at(-1)).toContain('#DD4A3A')
  expect(sent.map(call => field(call, 'method'))).not.toContain('config.set')
  await app.command('/theme tern')
  expect(sheets.at(-1)).toBeNull()
  await app.close()
})

test('only confirmed skin writes repaint the Tern surface and corrupt preferences survive', async () => {
  const { app, client, home, io, sheets, sent, refused } = setup()
  await client.attach(io.transport)
  await app.start()
  await app.command('/theme skin')
  await app.command('/skin mono')
  expect(field(sent.at(-1), 'params')).toEqual({ changes: { 'display.skin': 'mono' }, revision: 'before' })
  expect(sheets.at(-1)).toContain('#aaaaaa')
  refused.add('config.set')
  await app.run(() => app.command('/skin slate'))
  expect(app.error).toContain('Refused')
  expect(sheets.at(-1)).toContain('#aaaaaa')
  const file = join(home, 'hermes-tern', 'settings.json')
  writeFileSync(file, '{"jobCharts":')
  await app.run(() => app.command('/theme nous'))
  expect(app.error).toContain('settings.json')
  expect(readFileSync(file, 'utf8')).toBe('{"jobCharts":')
  expect(sheets.at(-1)).toContain('#aaaaaa')
  await app.close()
})

test('reasoning cards follow Tern preferences across chats without changing the CLI or model', async () => {
  const { app, client, io, sent, display, home } = setup()
  await client.attach(io.transport)
  await app.start()
  const delta = decode('Event', {
    kind: 'reasoning.delta',
    message: 'message1',
    offset: 0,
    text: 'Test detail',
  })
  const tree = () => JSON.stringify(display().find('main')?.wire())
  app.chat.apply(delta)
  expect(tree()).toContain('Test detail')
  expect(tree()).toContain('"collapsed":true')
  await app.command('/reasoning hide')
  expect(tree()).not.toContain('Test detail')
  await app.command('/new')
  app.chat.apply(delta)
  expect(tree()).not.toContain('Test detail')
  await app.command('/reasoning show')
  await app.command('/reasoning full')
  expect(tree()).toContain('Test detail')
  expect(tree()).toContain('"collapsed":false')
  const path = join(home, 'hermes-tern', 'settings.json')
  expect(parseJson(readFileSync(path, 'utf8'))).toEqual({ thoughts: true, reasoningFull: true })
  writeFileSync(path, JSON.stringify({ thoughts: false }))
  await app.command('/new')
  app.chat.apply(delta)
  expect(tree()).not.toContain('Test detail')
  expect(sent.map(call => field(call, 'method'))).not.toContain('commands.run')
  expect(sent.map(call => field(call, 'method'))).not.toContain('config.set')
  expect(sent.map(call => field(call, 'method'))).not.toContain('sessions.update')
  await app.close()
})

test('a low disk reminder stays in the dock until the profile accepts a choice', async () => {
  const { app, client, io, sent, display, reminder } = setup()
  reminder.active = true
  await client.attach(io.transport)
  await app.start()
  await new Promise(resolve => setTimeout(resolve, 0))
  expect(display().find('dock.low-disk')?.props['text']).toContain('/autoprune on|off|later')
  expect(JSON.stringify(display().find('main')?.wire())).toContain('Pruning deletes old sessions.')
  await app.command('/autoprune later')
  await new Promise(resolve => setTimeout(resolve, 0))
  expect(display().find('dock.low-disk')).toBeUndefined()
  expect(sent.filter(call => field(call, 'method') === 'commands.run')).toHaveLength(1)
  expect(sent.filter(call => field(call, 'method') === 'sessions.prune_decide')).toHaveLength(0)
  await app.close()
})
