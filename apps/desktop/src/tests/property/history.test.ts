/** Real wire requests for page loads shared by the timeline and the search reveal. */
import { expect, test } from 'bun:test'
import { field, lineTransport, parseJson, newSessionId, WireClient } from '@hermes/wire'
import { owner } from '../../core/ids'
import { memoryKeyValue } from '../../core/kv'
import { openSession } from '../../session/live'

const message = (id: string) => ({
  id,
  role: 'user',
  created_at: 1,
  parts: [],
  display_kind: null,
  widget: null,
})
const history = async (malformed = false) => {
  const client = new WireClient({ client: 'desktop' })
  const cursors: unknown[] = []
  const held: Array<(fail?: boolean) => void> = []
  const io = lineTransport(raw => {
    const frame = parseJson(raw)
    const id = field(frame, 'id')
    const method = field(frame, 'method')
    const reply = (result: unknown) => io.push(JSON.stringify({ id, result, jsonrpc: '2.0' }) + '\n')
    switch (method) {
      case 'hello':
        return reply({
          protocol: 1,
          server_version: 'test',
          home: '/home',
          profile: 'work',
          pid: 1,
          epoch: 'epoch',
        })
      case 'session.follow':
        return reply({ epoch: 'epoch', head: 0 })
      case 'session.unfollow':
        return reply({ ok: true })
      case 'processes.list':
        return reply({ processes: [] })
      case 'delegations.list':
        return reply({ delegations: [] })
      case 'sessions.messages': {
        const before = field(field(frame, 'params'), 'before')
        cursors.push(before)
        if (before === null) return reply({ messages: malformed ? [] : [message('tail')], more: true })
        held.push(fail =>
          fail
            ? io.push(
                JSON.stringify({
                  id,
                  jsonrpc: '2.0',
                  error: { code: -32602, message: 'read failed', data: { kind: 'internal' } },
                }) + '\n',
              )
            : reply({ messages: [message('beginning')], more: false }),
        )
        return
      }
      default:
        throw new Error('Unexpected method ' + String(method))
    }
  })
  await client.attach(io.transport)
  const live = openSession(client, newSessionId(), {
    kv: memoryKeyValue(),
    owner: owner('lab', 'work'),
    clock: () => 0,
  })
  return {
    live,
    cursors,
    reset: () => {
      const state = {
        session: live.id,
        turn: null,
        prompts: [],
        queue: [],
        held: false,
        lost: [],
        last_message: 'tail',
      }
      const params = { session: live.id, epoch: 'epoch', seq: 1, event: { kind: 'reset', state } }
      io.push(JSON.stringify({ jsonrpc: '2.0', method: 'event', params }) + '\n')
    },
    respond: (fail = false) => {
      for (const finish of held.splice(0)) finish(fail)
    },
  }
}

test('overlapping scroll and jump share a read, including failures, and can retry', async () => {
  const { live, cursors, respond } = await history()
  await live.ready
  const attempts = Promise.allSettled([live.older(), live.older()])
  respond(true)
  expect((await attempts).map(row => row.status)).toEqual(['rejected', 'rejected'])
  expect(cursors).toEqual([null, 'tail'])
  const retry = Promise.all([live.older(), live.older()])
  respond()
  await retry
  expect(cursors).toEqual([null, 'tail', 'tail'])
  expect(live.transcript.get().runs[0]?.ids.map(String)).toEqual(['beginning', 'tail'])
  live.close()
})

test('a closed session ignores late history replies and cannot start another read', async () => {
  const { live, cursors, respond } = await history()
  await live.ready
  const before = live.transcript.get()
  const pending = live.older()
  live.close()
  respond()
  await pending
  expect(live.transcript.get()).toBe(before)
  const again = live.older()
  respond()
  await again
  expect(cursors).toEqual([null, 'tail'])
})

test('an empty initial page advertising more rows stops with an error on the first read', async () => {
  const { live, cursors } = await history(true)
  await expect(live.ready).rejects.toThrow('Empty history page')
  expect(cursors).toEqual([null])
  live.close()
})

test('a history read from before a stream reset cannot move the replacement window', async () => {
  const { live, reset, respond, cursors } = await history()
  await live.ready
  const older = live.older()
  reset()
  expect(live.transcript.get().generation).toBe(1)
  const after = live.transcript.get()
  respond()
  await older
  expect(live.transcript.get()).toBe(after)
  const current = live.older()
  respond()
  await current
  expect(cursors).toEqual([null, 'tail', 'tail'])
  expect(live.transcript.get().runs[0]?.ids.map(String)).toEqual(['beginning', 'tail'])
  live.close()
})
