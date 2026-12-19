import { expect, test } from 'bun:test'
import {
  decode,
  field,
  lineTransport,
  newSessionId,
  parseJson,
  WireClient,
  type Send,
  type SessionId,
} from '@hermes/wire'
import { owner, refKey } from '../../core/ids'
import { createDrafts } from '../../composer/drafts'
import { createBuffer } from '../../composer/buffer'
import { insertChip, emptyDraft, insertText, outgoing } from '../../composer/draft'
import { openSession } from '../../session/live'
import { shownStatus } from '../../transcript/view'
import { sharedStorage } from './support/shared-storage'

const session = newSessionId()
const files = [decode('Attachment', { id: 'file1', name: 'report.txt', mime: 'text/plain', size: 42 })]
const prompt = {
  text: 'Check the report',
  attachments: files,
  contextPaths: ['notes'],
  create: { source: 'desktop', cwd: '/project' },
}
const scope = owner('local', 'work')

async function pane(
  storage: ReturnType<typeof sharedStorage>,
  name: string,
  who = scope,
  id: SessionId = session,
) {
  const client = new WireClient({ client: 'desktop' })
  const kv = storage.view(name)
  let outcome: 'lost' | 'disconnected' | 'accepted' | 'refused' | 'internal' | 'unknown' = 'lost'
  const sent: Send[] = []
  const io = lineTransport(raw => {
    const message = parseJson(raw)
    const method = field(message, 'method')
    const request = field(message, 'id')
    const answer = (result: unknown) =>
      io.push(JSON.stringify({ jsonrpc: '2.0', id: request, result }) + '\n')
    switch (method) {
      case 'hello':
        return answer({
          protocol: 1,
          server_version: 'test',
          home: '/home',
          profile: who.profile,
          pid: 1,
          epoch: 'epoch',
        })
      case 'session.follow':
        return answer({ epoch: 'epoch', head: 0 })
      case 'session.unfollow':
        return answer({ ok: true })
      case 'turn.send': {
        const input = decode('Send', field(message, 'params'))
        sent.push(input)
        if (outcome === 'lost') return io.end()
        if (outcome === 'disconnected') return io.end('not connected')
        if (outcome === 'refused' || outcome === 'internal')
          return io.push(
            JSON.stringify({
              jsonrpc: '2.0',
              id: request,
              error: {
                code: -32602,
                message: 'Refused',
                data: { kind: outcome === 'internal' ? 'internal' : 'invalid_params' },
              },
            }) + '\n',
          )
        // `unknown`: the resend of a request whose turn died with the server that ran it (harness 34).
        const status = outcome === 'unknown' ? 'unknown' : 'done'
        return answer({ request: input.request, status, duplicate: true, turn: null })
      }
      default:
        throw new Error('Unexpected ' + String(method))
    }
  })
  const connect = () => client.attach(io.transport)
  await connect()
  const live = openSession(client, id, { fresh: true, clock: () => 1000, project: 'sandbox', kv, owner: who })
  await live.ready
  return {
    live,
    sent,
    connect,
    disconnect: io.end,
    event: (seq: number, event: unknown) => {
      const params = { session: id, seq, epoch: 'epoch', event }
      io.push(JSON.stringify({ jsonrpc: '2.0', method: 'event', params }) + '\n')
    },
    outcome: (next: typeof outcome) => {
      outcome = next
    },
  }
}

test('a disconnect before dispatch restores only the original chat and preserves newer edits and attachments', async () => {
  const storage = sharedStorage()
  const key = refKey({ owner: scope, sessionId: session })
  const drafts = createDrafts(storage.view('window'))
  const buffer = createBuffer(drafts, key)
  const draft = insertText(emptyDraft, 0, prompt.text)
  const later = insertText(emptyDraft, 0, ' and my appendix')
  const extra = decode('Attachment', { id: 'file2', name: 'more.txt', mime: 'text/plain', size: 3 })
  buffer.edit(draft)
  buffer.files(() => files)
  const app = await pane(storage, 'window')
  const result = app.live.send({
    ...prompt,
    prepared: () => {
      buffer.clear()
      app.disconnect()
    },
    restore: (target, request) => buffer.restoreOnce(target, request, draft, files),
  })
  buffer.edit(later)
  buffer.files(() => [extra])
  expect(await result).toEqual({ refused: 'not connected' })
  expect(app.sent).toEqual([])
  expect(app.live.recovery.get()).toEqual([])
  const restored = buffer.state.get()
  expect(outgoing(restored.draft).text).toBe('Check the report and my appendix')
  expect(restored.files).toEqual([...files, extra])
  expect(createBuffer(drafts, key).state.get()).toEqual(restored)
  await app.connect()
  expect(app.sent).toEqual([])
  app.live.close()
})

test('a transport loss after dispatch and a disconnected Retry preserve the original request', async () => {
  const app = await pane(sharedStorage(), 'window')
  app.outcome('disconnected')
  let restored = false
  const result = await app.live.send({
    ...prompt,
    prepared: () => undefined,
    restore: () => {
      restored = true
    },
  })
  expect(result).toEqual({ refused: 'not connected', unconfirmed: true })
  expect(restored).toBe(false)
  const original = app.sent[0]
  if (!original) throw new Error('Expected dispatch')
  await app.live.retry(original.request)
  expect(app.live.recovery.get()[0]?.input).toEqual(original)
  await app.connect()
  expect(app.sent).toHaveLength(1)
  app.outcome('accepted')
  await app.live.retry(original.request)
  expect(app.sent).toEqual([original, original])
  expect(app.live.recovery.get()).toEqual([])
  app.live.close()
})

test('a lost composer receipt keeps the exact request through reconnect and restart, only on explicit retry', async () => {
  const storage = sharedStorage()
  const first = await pane(storage, 'a')
  let saved = false
  const reply = await first.live.send({
    ...prompt,
    prepared: () => {
      saved = storage.data.size === 1
    },
  })
  expect(saved).toBe(true)
  expect(reply).toMatchObject({ unconfirmed: true })
  expect(first.sent).toHaveLength(1)
  const request = first.sent[0]?.request
  if (!request) throw new Error('No request')
  expect(first.sent[0]?.create?.project).toBe('sandbox')
  await first.connect()
  expect(first.sent).toHaveLength(1)
  expect(first.live.recovery.get().map(row => row.input.request)).toEqual([request])
  first.live.close()
  const other = await pane(storage, 'b', owner('remote', 'work'))
  const sibling = await pane(storage, 'c', owner('local', 'other'))
  const unrelated = await pane(storage, 'd', scope, newSessionId())
  for (const tab of [other, sibling, unrelated]) {
    expect(tab.live.recovery.get()).toEqual([])
    tab.live.close()
  }
  const reopened = await pane(storage, 'e')
  expect(reopened.sent).toHaveLength(0)
  expect(reopened.live.recovery.get()[0]?.attachments).toEqual(files)
  reopened.outcome('accepted')
  await Promise.all([reopened.live.retry(request), reopened.live.retry(request)])
  expect(reopened.sent).toEqual(first.sent)
  expect(reopened.live.recovery.get()).toEqual([])
  expect(storage.data.size).toBe(0)
  reopened.live.close()
})

test('a refusal retires only the original pending record, damaged journal keys never retry, and dismissal sends nothing', async () => {
  const storage = sharedStorage()
  const first = await pane(storage, 'a')
  first.outcome('refused')
  const refusal = await first.live.send({
    ...prompt,
    prepared: () => undefined,
    restore: () => {
      expect(storage.data.size).toBe(1)
    },
  })
  expect(refusal).toEqual({ refused: 'Refused' })
  expect(storage.data.size).toBe(0)
  first.outcome('lost')
  await first.live.send({ ...prompt, prepared: () => undefined })
  const original = [...storage.data.entries()][0]
  if (!original) throw new Error('Missing journal entry')
  const [key, raw] = original
  first.live.close()
  const request = first.sent.at(-1)?.request
  if (!request) throw new Error('Missing request')
  const wrong = key.replace(request, 'different-request')
  storage.data.set(wrong, raw)
  storage.data.set(key, 'bad json')
  const corrupt = await pane(storage, 'corrupt')
  expect(corrupt.live.recovery.get()).toEqual([])
  await corrupt.live.retry(request)
  expect(corrupt.sent).toEqual([])
  corrupt.live.close()
  storage.data.set(key, raw)
  const next = await pane(storage, 'b')
  expect(next.live.recovery.get()).toHaveLength(1)
  next.live.dismiss(request)
  await next.live.retry(request)
  expect(next.sent).toEqual([])
  expect([...storage.data.keys()]).toEqual([wrong])
  next.live.close()
})

test('an abandoned preparation and a failed journal write both leave the prompt unsent', async () => {
  const storage = sharedStorage()
  const original = await pane(storage, 'first')
  await expect(
    original.live.send({
      ...prompt,
      prepared: () => {
        throw new Error('Draft changed')
      },
    }),
  ).rejects.toThrow('Draft changed')
  expect(original.sent).toEqual([])
  expect(storage.data.size).toBe(0)
  original.live.close()
  const full = await pane(storage, 'quota')
  const set = storage.data.set
  let cleared = false
  try {
    storage.data.set = () => {
      throw new Error('Quota exhausted')
    }
    await expect(
      full.live.send({
        ...prompt,
        prepared: () => {
          cleared = true
        },
      }),
    ).rejects.toThrow('Quota exhausted')
  } finally {
    storage.data.set = set
  }
  expect(cleared).toBe(false)
  expect(full.sent).toEqual([])
  full.live.close()
})

test('a late queue confirmation withdraws Retry without sending and invalidates stale controls in another window', async () => {
  const storage = sharedStorage()
  const lost = await pane(storage, 'lost')
  await lost.live.send({ ...prompt, prepared: () => undefined })
  const request = lost.sent[0]?.request
  if (!request) throw new Error('No request')
  lost.live.close()
  const first = await pane(storage, 'first')
  const second = await pane(storage, 'second')
  expect(first.live.recovery.get()).toHaveLength(1)
  expect(second.live.recovery.get()).toHaveLength(1)
  first.event(0, { kind: 'reset', state: null })
  first.event(1, {
    kind: 'queue.changed',
    held: false,
    lost: [],
    queue: [{ request, text: prompt.text, mode: 'queue', attachments: files, held: false }],
  })
  expect(first.live.recovery.get()).toEqual([])
  expect(storage.data.size).toBe(0)
  await second.live.retry(request)
  expect(second.live.recovery.get()).toEqual([])
  expect(second.sent).toEqual([])
  first.live.close()
  second.live.close()
})

test('an uncertain internal error never restores a fresh draft, and a failed refusal restore keeps the record', async () => {
  const storage = sharedStorage()
  const app = await pane(storage, 'window')
  let restores = 0
  const restore = () => {
    expect(storage.data.size).toBe(1)
    restores++
    throw new Error('No space for the draft')
  }
  app.outcome('internal')
  const result = await app.live.send({ ...prompt, prepared: () => undefined, restore })
  expect(result).toMatchObject({ unconfirmed: true })
  expect(restores).toBe(0)
  if ('refused' in result) {
    const first = app.sent[0]
    if (!first) throw new Error('Missing request')
    app.live.dismiss(first.request)
  }
  app.outcome('refused')
  await app.live.send({ ...prompt, prepared: () => undefined, restore })
  expect(restores).toBe(1)
  expect(app.live.recovery.get()).toHaveLength(1)
  expect(storage.data.size).toBe(1)
  app.live.close()
})

test('journal cleanup failure cannot reverse a verified receipt', async () => {
  const storage = sharedStorage()
  const app = await pane(storage, 'window')
  app.outcome('accepted')
  const remove = storage.data.delete
  try {
    storage.data.delete = () => {
      throw new Error('Storage unavailable')
    }
    const result = await app.live.send({ ...prompt, prepared: () => undefined })
    expect(result).toMatchObject({ status: 'done', duplicate: true })
    expect(app.live.recovery.get()).toEqual([])
  } finally {
    storage.data.delete = remove
    app.live.close()
  }
})

test('refusal after fresh tab promotion restores once even if cleanup fails and another window tries to recover it', async () => {
  const storage = sharedStorage()
  const drafts = createDrafts(storage.view('window'))
  const key = refKey({ owner: scope, sessionId: session })
  const buffer = createBuffer(drafts, 'fresh')
  const draft = insertText(emptyDraft, 0, prompt.text)
  buffer.edit(draft)
  const first = await pane(storage, 'window')
  buffer.moved(key)
  first.outcome('refused')
  const remove = storage.data.delete
  try {
    storage.data.delete = () => {
      throw new Error('Disk unavailable')
    }
    await first.live.send({
      ...prompt,
      prepared: buffer.clear,
      restore: (target, request) => buffer.restoreOnce(target, request, draft, files),
    })
  } finally {
    storage.data.delete = remove
  }
  const request = first.sent[0]?.request
  if (!request) throw new Error('Missing request')
  expect(drafts.read('fresh')?.draft).toBeNull()
  expect(drafts.read(key)?.restored).toEqual([request])
  first.live.close()
  const next = await pane(storage, 'other')
  next.outcome('refused')
  await next.live.retry(request)
  const reopened = createBuffer(createDrafts(storage.view('other')), key)
  next.live.restore(request, reopened)
  expect(reopened.state.get().draft).toEqual(draft)
  expect(reopened.state.get().files).toEqual(files)
  expect(drafts.read(key)?.restored).toEqual([request])
  next.live.close()
})

test('explicit Restore checks the live owner and preserves chips, staged files and later words exactly once', async () => {
  const storage = sharedStorage()
  const first = await pane(storage, 'first')
  const draft = insertChip(emptyDraft, 0, {
    kind: 'ref',
    id: 'path',
    text: '@notes',
    label: 'notes',
    status: 'ready',
    href: null,
  })
  await first.live.send({ ...prompt, text: outgoing(draft).text, draft, prepared: () => undefined })
  const request = first.sent[0]?.request
  if (!request) throw new Error('Missing request')
  first.live.close()
  const second = await pane(storage, 'second')
  const stale = await pane(storage, 'stale')
  second.outcome('refused')
  await second.live.retry(request)
  expect(second.live.recovery.get()[0]?.refused).toBe(true)
  const drafts = createDrafts(storage.view('second'))
  const wrong = createBuffer(drafts, 'other')
  expect(second.live.restore(request, wrong)).toBe(false)
  expect(wrong.state.get().draft).toEqual(emptyDraft)
  const key = refKey({ owner: scope, sessionId: session })
  const buffer = createBuffer(drafts, key)
  const later = insertText(emptyDraft, 0, 'Later draft')
  buffer.edit(later)
  expect(second.live.restore(request, buffer)).toBe(true)
  expect(buffer.state.get().draft.segments).toEqual([...draft.segments, ...later.segments])
  expect(buffer.state.get().files).toEqual(files)
  expect(stale.live.restore(request, buffer)).toBe(false)
  await stale.live.retry(request)
  expect(stale.sent).toEqual([])
  expect(drafts.read(key)?.restored).toEqual([request])
  second.live.close()
  stale.live.close()
})

test('failed cleanup cannot reoffer a refused prompt after the restored draft is sent', async () => {
  const storage = sharedStorage()
  const key = refKey({ owner: scope, sessionId: session })
  const buffer = createBuffer(createDrafts(storage.view('first')), key)
  const draft = insertText(emptyDraft, 0, prompt.text)
  buffer.edit(draft)
  const first = await pane(storage, 'first')
  const stale = await pane(storage, 'stale')
  first.outcome('refused')
  const remove = storage.data.delete
  try {
    storage.data.delete = () => {
      throw new Error('Cleanup blocked')
    }
    await first.live.send({
      ...prompt,
      prepared: () => {
        buffer.clear()
        storage.deliver('stale', false)
      },
      restore: (target, request) => buffer.restoreOnce(target, request, draft, files),
    })
  } finally {
    storage.data.delete = remove
  }
  const request = first.sent[0]?.request
  if (!request) throw new Error('Missing request')
  expect(stale.live.recovery.get()).toHaveLength(1)
  first.outcome('accepted')
  await first.live.send({ ...prompt, prepared: buffer.clear })
  first.live.close()
  stale.outcome('accepted')
  await stale.live.retry(request)
  expect(stale.sent).toEqual([])
  stale.live.close()
  const reopened = await pane(storage, 'third')
  expect(reopened.live.recovery.get()).toEqual([])
  reopened.live.close()
})

test('failure to clear a journaled draft leaves the composer text and files ready for another attempt', async () => {
  const storage = sharedStorage()
  const key = refKey({ owner: scope, sessionId: session })
  const buffer = createBuffer(createDrafts(storage.view('first')), key)
  const draft = insertText(emptyDraft, 0, prompt.text)
  buffer.edit(draft)
  buffer.files(() => files)
  const first = await pane(storage, 'first')
  const set = storage.data.set
  try {
    storage.data.set = (path, value) => {
      if (path.startsWith('hermes.desktop.draft.')) throw new Error('Draft unavailable')
      return set.call(storage.data, path, value)
    }
    await expect(first.live.send({ ...prompt, prepared: buffer.clear })).rejects.toThrow('Draft unavailable')
    expect(first.sent).toEqual([])
    expect(buffer.state.get()).toEqual({ draft, files })
    expect(storage.data.size).toBe(1)
  } finally {
    storage.data.set = set
    first.live.close()
  }
})

test('a delayed storage event cannot clear a newer draft in another window before dispatch', async () => {
  for (const action of ['edit', 'attach', 'send'] as const) {
    const storage = sharedStorage()
    const key = refKey({ owner: scope, sessionId: session })
    const first = createBuffer(createDrafts(storage.view('first')), key)
    const sent = insertText(emptyDraft, 0, prompt.text)
    first.edit(sent)
    first.files(() => files)
    const app = await pane(storage, 'first')
    const peer = createBuffer(createDrafts(storage.view('peer')), key)
    if (action === 'edit') peer.edit(insertText(sent, prompt.text.length, ' with new details'))
    if (action === 'attach') peer.files(() => [])
    if (action === 'send') peer.clear()
    expect(storage.pendingFor('first')).toBeGreaterThan(0)
    expect(first.state.get()).not.toEqual(peer.state.get())
    await expect(app.live.send({ ...prompt, prepared: first.clear })).rejects.toThrow('draft changed')
    expect(app.sent).toEqual([])
    expect(app.live.recovery.get()).toEqual([])
    expect(first.state.get()).toEqual(peer.state.get())
    const reopened = createBuffer(createDrafts(storage.view('third')), key)
    expect(reopened.state.get()).toEqual(peer.state.get())
    app.live.close()
  }
})

test('a Retry the server answers `unknown` is never shown working or retried under its id; only a new request sends it again', async () => {
  const storage = sharedStorage()
  const first = await pane(storage, 'a')
  await first.live.send({ ...prompt, prepared: () => undefined })
  const original = first.sent[0]
  if (!original) throw new Error('Expected dispatch')
  await first.connect()
  first.outcome('unknown')
  await first.live.retry(original.request)
  expect(first.sent).toEqual([original, original])
  expect(shownStatus(first.live.transcript.get()).running).toBe(false)
  expect(first.live.recovery.get().map(row => [row.input.request, row.lost])).toEqual([
    [original.request, true],
  ])
  // A stored row for it (the dead server stored it before it ran) does not retire the record.
  first.event(0, { kind: 'reset', state: null })
  expect(first.live.recovery.get()).toHaveLength(1)
  await first.live.retry(original.request)
  expect(first.sent).toHaveLength(2)
  first.live.close()

  const reopened = await pane(storage, 'b')
  expect(reopened.live.recovery.get()[0]?.lost).toBe(true)
  reopened.outcome('accepted')
  await Promise.all([reopened.live.sendAgain(original.request), reopened.live.sendAgain(original.request)])
  expect(reopened.sent).toHaveLength(1)
  const again = reopened.sent[0]
  expect(again?.request).not.toBe(original.request)
  const { request: _old, create: _created, ...words } = original
  expect(again).toEqual({ ...words, request: again?.request ?? original.request })
  expect(reopened.live.recovery.get()).toEqual([])
  expect(storage.data.size).toBe(0)
  reopened.live.close()

  const discarded = await pane(sharedStorage(), 'c')
  await discarded.live.send({ ...prompt, prepared: () => undefined })
  const lost = discarded.sent[0]
  if (!lost) throw new Error('Expected dispatch')
  await discarded.connect()
  discarded.outcome('unknown')
  await discarded.live.retry(lost.request)
  discarded.live.dismiss(lost.request)
  expect(discarded.live.recovery.get()).toEqual([])
  await discarded.live.sendAgain(lost.request)
  expect(discarded.sent).toHaveLength(2)
  discarded.live.close()
})
