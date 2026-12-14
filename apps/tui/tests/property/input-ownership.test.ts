import { afterEach, expect, test } from 'bun:test'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { field, lineTransport, newRequestId, newSessionId, parseId, parseJson, type Json } from '@hermes/wire'
import { App } from '../../src/app/app'
import { parseLaunch } from '../../src/launch'
import { Terminal } from '../../src/term/terminal'
import { Backend } from '../../src/wire/backend'

const homes: string[] = []
afterEach(() => {
  for (const home of homes.splice(0)) rmSync(home, { recursive: true, force: true })
})

async function setup() {
  const home = mkdtempSync(join(tmpdir(), 'hermes-queue-test-'))
  homes.push(home)
  const launch = parseLaunch({ HERMES_HOME: home }, [], '/work', '1')
  const backend = new Backend({ ...launch, argv: [], env: {} }, () => {})
  const app = new App(
    launch,
    new Terminal({ stdin: process.stdin, stdout: process.stdout }),
    backend,
    () => {},
  )
  app.render = () => {}
  const original = newSessionId()
  app.session = original
  const calls: Json[] = []
  const during = { withdraw: undefined as (() => void) | undefined }
  const io = lineTransport(raw => {
    const message = parseJson(raw)
    const params = field(message, 'params')
    const method = field(message, 'method')
    const reply = (result: Json) =>
      io.push(JSON.stringify({ jsonrpc: '2.0', id: field(message, 'id'), result }) + '\n')
    if (method === 'hello')
      return reply({ protocol: 1, home, profile: 'default', epoch: 'epoch', pid: 1, server_version: 'test' })
    if (params === undefined) throw new Error('No parameters')
    calls.push(params)
    if (method === 'turn.unqueue') {
      during.withdraw?.()
      return reply({ removed: true })
    }
    if (method === 'turn.send')
      return reply({
        request: field(params, 'request') ?? null,
        status: 'queued',
        turn: null,
        duplicate: false,
      })
    throw new Error('Unexpected method')
  })
  await backend.client.attach(io.transport)
  const journal = app.inputs.journal
  const queue = app.inputs.queue
  const change = () => {
    app.inputs.reset()
    app.transcript.clear()
    app.session = newSessionId()
    app.draft.set('other chat')
  }
  return { app, original, calls, change, journal, queue, home, during, disconnect: io.end }
}

test('a submitted request keeps its original session across a switch before dispatch', async () => {
  const { app, original, calls, change, journal, queue } = await setup()
  const sending = app.inputs.submit('first chat', null, [])
  change()
  await sending
  expect(calls.map(call => field(call, 'session'))).toEqual([original])
  expect(app.transcript.rows()).toEqual([])
  expect(app.draft.text()).toBe('other chat')
  expect(queue.rows()).toEqual([])
  expect(journal.load(original).inputs).toEqual([])
})

test('a full disk while editing a pending retry leaves both original and new words available', async () => {
  const { app, original, calls, journal, queue, home } = await setup()
  const request = newRequestId()
  const item = {
    request,
    session: original,
    text: 'original',
    display: 'original',
    prepared: 'original',
    createdAt: journal.stamp(),
    replaces: null,
  }
  journal.save(item, home)
  app.inputs.reload(() => false)
  queue.editing = request
  app.draft.set('edited')
  journal.save = () => {
    throw new Error('ENOSPC')
  }
  await app.inputs.commitEdit('edited')
  expect(calls).toEqual([])
  expect(queue.editing).toBe(request)
  expect(queue.unconfirmed).toEqual([{ request, text: 'original' }])
  expect(journal.load(original).inputs).toEqual([item])
  expect(app.draft.text()).toBe('edited')
  expect(app.transcript.rows().some(row => row.kind === 'note' && row.text.includes('ENOSPC'))).toBe(true)
})

test('when queue editing runs out of disk before withdrawing anything the original queue and draft survive', async () => {
  const { app, original, calls, journal, queue } = await setup()
  const request = newRequestId()
  const first = { request, text: 'old', mode: 'queue' as const, attachments: [], held: false }
  queue.server = [first, { ...first, request: newRequestId(), text: 'behind' }]
  queue.editing = request
  app.draft.set('edited')
  const save = journal.save.bind(journal)
  journal.save = (item, home) => {
    if (item.text === 'behind') throw new Error('ENOSPC')
    save(item, home)
  }
  await app.inputs.commitEdit('edited')
  expect(calls).toEqual([])
  expect(queue.editing).toBe(request)
  expect(queue.server).toHaveLength(2)
  expect(journal.load(original).inputs).toEqual([])
  expect(app.draft.text()).toBe('edited')
})

test('switching mid-reorder never withdraws or sends in the other chat', async () => {
  const { app, original, calls, change, journal, queue, during } = await setup()
  const first = { request: newRequestId(), text: 'old', mode: 'queue' as const, attachments: [], held: false }
  const behind = { ...first, request: newRequestId(), text: 'behind' }
  queue.server = [first, behind]
  queue.editing = first.request
  app.draft.set('edited')
  during.withdraw = () => {
    expect(journal.load(original).inputs.map(i => i.text)).toEqual(['edited', 'behind'])
    during.withdraw = undefined
    change()
  }
  await app.inputs.commitEdit('edited')
  expect(calls.map(c => field(c, 'session'))).toEqual([original, original, original, original])
  expect(calls.slice(0, 2).map(c => field(c, 'request'))).toEqual([behind.request, first.request])
  expect(calls.slice(2).map(c => field(c, 'text'))).toEqual(['edited', 'behind'])
  expect(app.draft.text()).toBe('other chat')
  expect(queue.rows()).toEqual([])
  expect(journal.load(original).inputs).toEqual([])
})

test('a second edit typed while waiting for the outbox is not cleared by a stale save', async () => {
  const { app, calls, queue } = await setup()
  const first = { request: newRequestId(), text: 'old', mode: 'queue' as const, attachments: [], held: false }
  queue.server = [first]
  queue.editing = first.request
  app.draft.set('edited')
  const sending = app.inputs.commitEdit('edited')
  app.draft.set('newer words')
  await sending
  expect(calls).toHaveLength(0)
  expect(app.draft.text()).toBe('newer words')
  expect(queue.editing).toBe(first.request)
})

for (const removed of [true, false]) {
  test(
    'a lost withdrawal reply waits for replay before offering the removed tail, removed=' + removed,
    async () => {
      const { app, original, calls, journal, queue, during, disconnect } = await setup()
      const target = {
        request: newRequestId(),
        text: 'old',
        mode: 'queue' as const,
        attachments: [],
        held: false,
      }
      const behind = { ...target, request: newRequestId(), text: 'behind' }
      const tail = { ...target, request: newRequestId(), text: 'tail' }
      queue.server = [target, behind, tail]
      queue.editing = target.request
      app.draft.set('edited')
      during.withdraw = () => {
        if (calls.length === 2) disconnect('lost withdrawal reply')
      }
      await app.inputs.commitEdit('edited')
      expect(calls.map(c => field(c, 'request'))).toEqual([tail.request, behind.request])
      const records = journal.load(original).inputs
      expect(records.map(i => [i.text, i.replaces])).toEqual([
        ['edited', null],
        ['behind', behind.request],
        ['tail', tail.request],
      ])
      expect(queue.unconfirmed).toHaveLength(0)
      app.inputs.reset()
      queue.server = removed ? [target] : [target, behind]
      app.inputs.reload(request => queue.server.some(row => row.request === request))
      expect(queue.unconfirmed.map(u => u.text)).toEqual(
        removed ? ['edited', 'behind', 'tail'] : ['edited', 'tail'],
      )
      expect(journal.load(original).inputs.map(i => i.request)).toEqual(queue.unconfirmed.map(u => u.request))
      expect(calls).toHaveLength(2)
    },
  )
}

test('a text-only reorder cannot withdraw and silently strip another queued message’s attachments', async () => {
  const { app, original, calls, journal, queue } = await setup()
  const first = { request: newRequestId(), text: 'old', mode: 'queue' as const, attachments: [], held: false }
  const id = parseId('AttachmentId', newRequestId())
  if (!id) throw new Error('invalid test attachment')
  const file = { id, name: 'notes.txt', mime: 'text/plain', size: 4 }
  queue.server = [first, { ...first, request: newRequestId(), text: 'behind', attachments: [file] }]
  queue.editing = first.request
  app.draft.set('edited')
  await app.inputs.commitEdit('edited')
  expect(calls).toHaveLength(0)
  expect(queue.editing).toBe(first.request)
  expect(journal.load(original).inputs).toEqual([])
  expect(app.draft.text()).toBe('edited')
  expect(app.transcript.rows().some(row => row.kind === 'note' && row.text.includes('attachments'))).toBe(
    true,
  )
})
