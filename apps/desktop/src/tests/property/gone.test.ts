/** Two windows may work on the same agent before either receives a storage event. */
import { expect, test } from 'bun:test'
import { decode, field, lineTransport, parseJson, newRequestId, newSessionId, WireClient } from '@hermes/wire'
import { owner, refKey } from '../../core/ids'
import { openSession } from '../../session/live'
import type { Route } from '../../app/routes'
import { emptyDraft, insertText, outgoing } from '../../composer/draft'
import { createDrafts, draftStorageKey } from '../../composer/drafts'
import { carryUnsent } from '../../composer/gone'
import { memoryKeyValue, type KeyValue } from '../../core/kv'
import { createStore } from '../../core/store'
import type { Split } from '../../panes/split'
import { createChatTabs } from '../../panes/tabs'

const receipt = decode('Attachment', { id: 'file1', name: 'notes.txt', mime: 'text/plain', size: 42 })
const text = (value: string) => insertText(emptyDraft, 0, value)
const setup = (kv: KeyValue = memoryKeyValue()) => {
  const route = createStore<Route>({ kind: 'new-chat' })
  const profiles = new Set(['default', 'work'])
  const tabs = createChatTabs(
    { route, kv, navigate: route.set },
    {
      profiles,
      home: 'default',
      connection: 'lab',
      splits: createStore<Split>(null),
      persist: true,
      running: () => false,
    },
  )
  const current = {
    kind: 'session',
    session: newSessionId(),
    owner: { connection: 'lab', profile: 'work' },
  } as const
  tabs.open(current)
  const source = tabs.active.get()
  source.buffer.edit(text('saved'))
  source.buffer.files(() => [receipt])
  const drafts = createDrafts(kv)
  const read = (key: string) => outgoing(drafts.read(key)?.draft ?? emptyDraft).text
  return { kv, profiles, tabs, source, current, drafts, read }
}
test('a stale read cannot restore a retired agent or replace a newly selected tab', () => {
  const { profiles, tabs, source, current, read } = setup()
  tabs.newTab()
  const next = tabs.active.get()
  tabs.recoverGone(source)
  expect(tabs.active.get()).toBe(next)
  expect(read(source.key)).toBe('saved')
  tabs.select(source)
  profiles.delete('work')
  tabs.recoverGone(source)
  expect(tabs.active.get()).toBe(source)
  tabs.prepareProfileChange('work')()
  profiles.add('work')
  tabs.open(current)
  const reused = tabs.active.get()
  tabs.recoverGone(source)
  expect(tabs.active.get()).toBe(reused)
  expect(read(reused.key)).toBe('')
  expect(reused.buffer.state.get().files).toEqual([])
})

test('a replacement attachment with the same id cannot authorize the earlier receipt', () => {
  const { tabs, source, drafts } = setup()
  drafts.write(source.key, text('saved'), [{ ...receipt, size: 13 }])
  tabs.recoverGone(source)
  expect(tabs.active.get()).toBe(source)
  expect(drafts.read(source.key)?.files?.[0]?.size).toBe(13)
})

test('copying a gone draft is reversible only while both keys stay unchanged', () => {
  for (const side of ['source', 'target']) {
    const { tabs, source, drafts, read, kv } = setup()
    tabs.startIn('work', undefined)
    const next = tabs.active.get()
    const transfer = carryUnsent(kv, drafts, source, next)
    expect(transfer?.notice).toBeTruthy()
    const changed = side === 'target' ? next.key : source.key
    drafts.write(changed, text('other window'))
    transfer?.finish()
    expect(transfer?.notice?.undo()).toBe(false)
    expect(read(changed)).toBe('other window')
    expect(read(side === 'target' ? source.key : next.key)).toBe('saved')
  }
})

test('a failed tab save leaves the only original draft and attachments intact', () => {
  let full = false
  const kv = memoryKeyValue()
  const { tabs, source, read, drafts } = setup({
    ...kv,
    set(key, value) {
      if (full && key === 'hermes.desktop.tabs.v1:lab/default') throw new Error('quota')
      kv.set(key, value)
    },
  })
  full = true
  expect(() => tabs.recoverGone(source)).toThrow('quota')
  expect(read(source.key)).toBe('saved')
  expect(drafts.read(source.key)?.files).toEqual([receipt])
  expect(tabs.active.get()).toBe(source)
})

test('removing an attachment or changing the original in another window disables Undo', () => {
  for (const change of ['remove', 'rewrite']) {
    const { tabs, source, kv, drafts, read } = setup()
    tabs.recoverGone(source)
    const next = tabs.active.get()
    expect(next.profile).toBe('work')
    expect(next.route.kind).toBe('new-chat')
    expect(read(source.key)).toBe('')
    expect(next.buffer.state.get().files).toEqual([receipt])
    const notice = tabs.restored.get(next)
    expect(notice).toBeTruthy()
    if (change === 'remove') next.buffer.files(() => [])
    else drafts.write(source.key, text('another window'))
    expect(notice?.undo()).toBe(false)
    expect(read(next.key)).toBe('saved')
    if (change === 'remove') expect(next.buffer.state.get().files).toEqual([])
    else expect(read(source.key)).toBe('another window')
    expect(kv.get(draftStorageKey(next.key))).toBeTruthy()
  }
})

type ReadState =
  | 'missing'
  | 'empty'
  | 'transient'
  | 'interrupted'
  | 'different owner'
  | 'fresh'
  | 'reconnected'
const inspectMissing = async (scenario: ReadState) => {
  const kv = memoryKeyValue()
  const session = newSessionId()
  const who = owner('lab', 'work')
  const scope = refKey({ owner: who, sessionId: session })
  const requests: string[] = []
  if (scenario === 'interrupted') {
    const request = newRequestId()
    kv.set(
      'hermes.desktop.send.v1:' + scope + '/' + request,
      JSON.stringify({
        scope,
        at: 200,
        input: { request, session, text: 'Earlier message', attachments: [] },
        attachments: [],
      }),
    )
  }
  const client = new WireClient({ client: 'desktop' })
  const socket = () => {
    const io = lineTransport(raw => {
      const frame = parseJson(raw)
      const id = field(frame, 'id')
      const method = field(frame, 'method')
      requests.push(String(method))
      const reply = (result: unknown) => io.push(JSON.stringify({ id, result, jsonrpc: '2.0' }) + '\n')
      switch (method) {
        case 'hello':
          return reply({
            protocol: 1,
            server_version: 'test',
            home: '/home',
            profile: scenario === 'different owner' ? 'elsewhere' : 'work',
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
        case 'sessions.get':
        case 'sessions.messages': {
          if (method === 'sessions.messages' && scenario === 'empty')
            return reply({ messages: [], more: false })
          const kind = method === 'sessions.messages' && scenario === 'transient' ? 'internal' : 'not_found'
          return io.push(
            JSON.stringify({
              id,
              jsonrpc: '2.0',
              error: { code: -32602, message: 'unreadable', data: { kind } },
            }) + '\n',
          )
        }
        default:
          throw new Error('Unexpected read ' + String(method))
      }
    })
    return io.transport
  }
  await client.attach(socket())
  const live = openSession(client, session, { kv, owner: who, clock: () => 0, fresh: scenario === 'fresh' })
  await live.ready.catch(() => undefined)
  if (scenario === 'reconnected') await client.attach(socket())
  const verdict = await live.refreshHeader().catch(() => 'failed')
  if (scenario === 'interrupted') expect(live.recovery.get()).toHaveLength(1)
  expect(requests).not.toContain('turn.send')
  if (scenario === 'missing') expect(requests).toContain('sessions.messages')
  live.close()
  return verdict
}

test('only two authoritative missing reads on the same profile socket can move a draft', async () => {
  expect(await inspectMissing('missing')).toBe('gone')
  expect(await inspectMissing('empty')).toBe('failed')
  expect(await inspectMissing('transient')).toBe('failed')
  expect(await inspectMissing('interrupted')).toBeUndefined()
  expect(await inspectMissing('different owner')).toBeUndefined()
  expect(await inspectMissing('fresh')).toBeUndefined()
  expect(await inspectMissing('reconnected')).toBeUndefined()
})
