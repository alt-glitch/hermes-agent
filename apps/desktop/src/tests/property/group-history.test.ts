import { expect, test } from 'bun:test'
import {
  decode,
  field,
  lineTransport,
  parseJson,
  WireClient,
  type ReadGroup,
  type GroupLog,
} from '@hermes/wire'
import { loadTranslator } from '../../i18n/load'
import { assignmentLabel, readGroup } from '../../bots/group-history'

const room = decode('ReadGroup', { room_id: 'studio' }).room_id
const page = (latest: number, rows: readonly number[], epoch = 1, id = room): GroupLog => ({
  group: {
    room_id: id,
    name: 'Studio',
    epoch,
    latest,
    revision: 1,
    members: [],
    local: true,
    settings: { purpose: '', notes: '', routing: 'everyone', lead_member_id: '' },
    authority: 'install:home',
  },
  events: rows.map(seq => ({
    seq,
    event_id: String(seq),
    kind: 'message.user',
    author: 'user',
    label: 'You',
    text: epoch + '-' + seq,
    created_at: 200,
    discussion: '',
    assignment: null,
    attachments: [],
  })),
  pending: [],
  pauses: [],
  activity: null,
  peers: [],
})
async function read(
  pages: GroupLog[],
  previous: GroupLog | null = null,
  onRead?: (request: ReadGroup, controller: AbortController) => void,
) {
  const client = new WireClient({ client: 'desktop' })
  const controller = new AbortController()
  const io = lineTransport(raw => {
    const frame = parseJson(raw)
    const reply = (result: unknown) =>
      io.push(JSON.stringify({ id: field(frame, 'id'), result, jsonrpc: '2.0' }) + '\n')
    if (field(frame, 'method') === 'hello')
      return reply({
        protocol: 1,
        server_version: 'test',
        home: '/home',
        profile: 'default',
        pid: 1,
        epoch: 'epoch',
      })
    if (field(frame, 'method') !== 'groups.log') throw new Error('Unexpected request')
    onRead?.(decode('ReadGroup', field(frame, 'params')), controller)
    const next = pages.shift()
    if (!next) throw new Error('Unexpected extra page')
    return reply(next)
  })
  await client.attach(io.transport)
  return readGroup({ client: () => Promise.resolve(client) }, room, previous, controller.signal)
}

test('room history refuses a gap, duplicate cursor, missing tail or events beyond the group snapshot', async () => {
  for (const response of [page(3, [1, 3]), page(2, [1, 1]), page(1, []), page(1, [1, 2])]) {
    await expect(read([response])).rejects.toThrow()
  }
})

test('a shorter room log is read again from the beginning before showing any events', async () => {
  const calls: ReadGroup[] = []
  const current = await read([page(2, []), page(2, [1, 2])], page(3, [1, 2, 3]), input => calls.push(input))
  expect(calls.map(row => row.after)).toEqual([3, 0])
  expect(current).toEqual(page(2, [1, 2]))
  expect(await read([page(0, [])], page(1, [1]))).toEqual(page(0, []))
})

test('a room switch discards unrelated history and rejects a different room in the reply', async () => {
  const other = decode('ReadGroup', { room_id: 'elsewhere' }).room_id
  const prior = page(1, [1], 1, other)
  const calls: ReadGroup[] = []
  expect(await read([page(1, [1])], prior, input => calls.push(input))).toEqual(page(1, [1]))
  expect(calls).toEqual([{ room_id: room, after: 0, epoch: 0 }])
  await expect(read([prior])).rejects.toThrow('different group')
})

test('the first page can reset authority, but history cannot combine different snapshots or publish after abort', async () => {
  const prior = page(1, [1])
  const reset = await read([page(2, [1], 2), page(3, [2], 2)], prior)
  expect(reset).toEqual(page(3, [1, 2], 2))
  expect(await read([page(3, [3], 2)], reset)).toEqual(page(3, [1, 2, 3], 2))
  await expect(read([page(3, [2]), page(1, [1], 2)], prior)).rejects.toThrow('changed')
  await expect(read([page(3, [2]), page(2, [])], prior)).rejects.toThrow('changed')
  await expect(
    read([page(2, [2])], prior, (_, controller) => controller.abort(new Error('left room'))),
  ).rejects.toThrow('left room')
  expect(prior).toEqual(page(1, [1]))
})

test('automatic routing distinguishes departed picks, a deliberate broadcast and a failed decision', async () => {
  const t = await loadTranslator('en')
  const group = {
    ...page(1, [1]).group,
    members: [{ profile: 'ada', handle: 'math', display_name: 'Ada' }],
  }
  const route = (member_ids: string[], fallback = false) =>
    assignmentLabel(t, group, { lead_member_id: null, member_ids, fallback })
  expect(route(['gone', 'ada'])).toBe('Assigned to Ada')
  expect(route(['gone'])).toBeNull()
  expect(route([])).toBe('Assigned to everyone')
  expect(route([], true)).toBe("Couldn't choose who answers, so everyone will")
})
