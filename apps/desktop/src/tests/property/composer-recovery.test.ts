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
import { owner } from '../../core/ids'
import { openSession } from '../../session/live'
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
  let outcome: 'lost' | 'accepted' | 'refused' = 'lost'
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
        if (outcome === 'refused')
          return io.push(
            JSON.stringify({
              jsonrpc: '2.0',
              id: request,
              error: { code: -32602, message: 'Refused', data: { kind: 'invalid_params' } },
            }) + '\n',
          )
        return answer({ request: input.request, status: 'done', duplicate: true, turn: null })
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
    outcome: (next: typeof outcome) => {
      outcome = next
    },
  }
}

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
  const refusal = await first.live.send({ ...prompt, prepared: () => undefined })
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
