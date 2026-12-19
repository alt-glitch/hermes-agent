import { expect, test } from 'bun:test'
import type { GroupRecord, GroupIntent } from '@hermes/desktop-ipc'
import { decode, field, lineTransport, parseJson, WireClient, type GroupPost } from '@hermes/wire'
import { admitted, submitGroup } from '../../bots/group-send'

const group = decode('Group', {
  room_id: 'studio',
  name: 'Studio',
  epoch: 1,
  revision: 1,
  members: [],
  local: true,
  latest: 0,
  settings: { purpose: '', notes: '', routing: 'everyone', lead_member_id: '' },
  authority: 'install:home',
})
const prior = {
  version: 'v1',
  post: { request: 'original', text: 'Earlier', attempts: 1, epoch: 1, revision: 1 },
}

async function run(
  options: {
    reply?: 'refused' | 'lost'
    retry?: GroupIntent
    stale?: boolean
    blocked?: boolean
    changed?: boolean
    cleanup?: boolean
    files?: { attachment_id: string; name: string }[]
  } = {},
) {
  const client = new WireClient({ client: 'desktop' })
  const sent: GroupPost[] = []
  const io = lineTransport(raw => {
    const frame = parseJson(raw)
    const reply = (fields: unknown) =>
      io.push(
        JSON.stringify({
          id: field(frame, 'id'),
          jsonrpc: '2.0',
          ...(typeof fields === 'object' ? fields : {}),
        }) + '\n',
      )
    if (field(frame, 'method') === 'hello')
      return reply({
        result: {
          protocol: 1,
          server_version: 'test',
          home: '/home',
          profile: 'default',
          pid: 1,
          epoch: 'epoch',
        },
      })
    if (field(frame, 'method') !== 'groups.send') throw new Error('Unexpected call')
    sent.push(decode('GroupPost', field(frame, 'params')))
    if (options.reply === 'refused')
      return reply({ error: { code: -32602, message: 'Failed', data: { kind: 'conflict' } } })
    if (options.reply === 'lost') return reply({ result: {} })
    return reply({ result: { seq: 1, duplicate: false } })
  })
  await client.attach(io.transport)
  let active = true
  let current: GroupRecord | null = options.retry ? { ...prior, post: options.retry } : null
  let count = 1
  const notes: (GroupRecord | null)[] = []
  const outcome = await submitGroup({
    client,
    group,
    current,
    text: 'Fresh',
    files: options.files ?? [],
    retry: !!options.retry,
    active: () => active,
    saved: entry => notes.push(entry),
    journal: async change => {
      if (!change) throw new Error('unexpected read')
      if (options.stale) active = false
      if (options.blocked || (options.cleanup && !change.next)) throw new Error('disk full')
      if (options.changed) return { applied: false, current: prior }
      expect(change.expected).toBe(current?.version ?? null)
      current = change.next ? { version: 'v' + ++count, post: change.next } : null
      return { applied: true, current }
    },
  })
  return { outcome, sent, entry: notes.at(-1) }
}

test('group sends require a durable reservation and the same room after the write', async () => {
  await expect(run({ blocked: true })).rejects.toThrow('disk full')
  expect(await run({ changed: true })).toEqual({ sent: [], entry: prior, outcome: 'changed' })
  expect((await run({ stale: true })).sent).toHaveLength(0)
  expect((await run({ retry: { ...prior.post, epoch: 2 } })).sent).toHaveLength(0)
  expect((await run({ retry: { ...prior.post, revision: 2 } })).sent).toHaveLength(0)
})

test('a refusal restores words but does not withdraw an earlier unconfirmed attempt', async () => {
  const refused = await run({ reply: 'refused' })
  expect(refused.entry).toMatchObject({ post: { attempts: 0, text: 'Fresh' } })
  expect(refused.outcome).toBe('refused')
  const unknown = await run({ reply: 'lost' })
  expect(unknown.entry).toMatchObject({ post: { attempts: 1, text: 'Fresh' } })
  expect(unknown.outcome).toBe('uncertain')
  const late = await run({ retry: prior.post, reply: 'refused' })
  expect(late.outcome).toBe('uncertain')
  expect(late.entry).toMatchObject({ post: prior.post })
  expect(late.sent).toEqual([
    decode('GroupPost', {
      room_id: 'studio',
      request: 'original',
      text: 'Earlier',
      epoch: 1,
      revision: 1,
      files: [],
    }),
  ])
})

test('failure to remove an acknowledged post cannot return the draft for a second send', async () => {
  const result = await run({ cleanup: true })
  expect(result.outcome).toBe('acknowledged')
  expect(result.entry).toMatchObject({ post: { attempts: 1, text: 'Fresh' } })
  expect(result.sent).toHaveLength(1)
})

test('an identical message with a different request or authority is not a receipt', async () => {
  const event = {
    seq: 1,
    kind: 'message.user',
    text: 'Earlier',
    event_id: 'user-0682c5f2076f099c34cfdd15a9e063849ed437a4',
    author: 'You',
    label: 'You',
    created_at: 100,
    discussion: '',
    assignment: null,
    attachments: [],
  }
  expect(await admitted({ epoch: 1, events: [event] }, prior.post)).toBe(true)
  expect(await admitted({ epoch: 2, events: [event] }, prior.post)).toBe(false)
  expect(await admitted({ epoch: 1, events: [event] }, { ...prior.post, request: 'other' })).toBe(false)
})

test('a retry resends exactly the files saved with its message, never the new draft', async () => {
  const savedId = 'att_' + '1'.repeat(32)
  const draftId = 'att_' + '2'.repeat(32)
  const saved = [{ attachment_id: savedId, name: 'plot.png' }]
  const draft = [{ attachment_id: draftId, name: 'new.txt' }]
  const fresh = await run({ files: draft })
  expect(fresh.sent.map(post => post.files)).toEqual([[draftId]])
  const refused = await run({ files: draft, reply: 'refused' })
  expect(refused.entry).toMatchObject({ post: { files: draft, attempts: 0 } })
  const again = await run({ retry: { ...prior.post, files: saved }, files: draft })
  expect(again.sent.map(post => post.files)).toEqual([[savedId]])
})
