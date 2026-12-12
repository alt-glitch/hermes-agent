import { expect, test } from 'bun:test'
import {
  field,
  isId,
  parseJson,
  type Cursor,
  type Session,
  type SessionPage,
  type Transport,
} from '@hermes/wire'
import fc from 'fast-check'

import { messagingSource, platformDirectory } from '../../messaging/sources'
import { owner, sessionRef } from '../../core/ids'
import { changeColor, override } from '../../sessions/appearance'
import { createBackends } from '../../app/backends'
import { projectLists } from '../../workspace/projects'
import { sessionLists, sessionPages } from '../../sessions/pages'
import { createLogList } from '../../session-import/logs'
import { createTranslator } from '../../i18n/load'
import { historyRows, profileScope, rowKey } from '../../sessions/every-profile'
import { figures } from '../../sessions/card'
import { divisions } from '../../sessions/grouped'
import { branchGroups, branchLabel, collapsedBranches } from '../../sessions/branches'
import {
  applyView,
  DEFAULT_VIEW,
  onChatList,
  readView,
  showsState,
  statusRank,
  viewSettings,
} from '../../sessions/view'
import { holds } from './support/holds'
import { sessionAt } from './support/server-model'

const chat = (n: number): Session => {
  const id = String(n)
  if (!isId('SessionId', id)) throw new Error('bad session id')
  return { ...sessionAt(n, 1), id }
}

const cursor = (value: number): Cursor => {
  const id = 'page-' + String(value)
  if (!isId('Cursor', id)) throw new Error('bad cursor')
  return id
}

test('a pinned row can recur on each page but appears only once and refresh keeps the opened depth', async () => {
  await holds(
    fc.asyncProperty(
      fc.array(fc.array(fc.nat(12), { minLength: 1, maxLength: 8 }), { minLength: 1, maxLength: 6 }),
      async sections => {
        let refresh = false
        let reads = 0
        const pages = sessionPages('work', async before => {
          const i = before === null ? 0 : Number(before.slice(5))
          ++reads
          return {
            sessions: [
              { ...chat(99), pinned: true },
              ...(sections[i] ?? []).filter(n => !refresh || n !== 1).map(chat),
            ],
            next: i + 1 < sections.length ? cursor(i + 1) : null,
          }
        })
        await pages.load('work')
        for (let i = 1; i < sections.length; ++i) {
          // A cursor becomes available once its previous page is complete.
          // oxlint-disable-next-line no-await-in-loop
          await Promise.all([pages.more(), pages.more()])
        }
        const expected = [...new Set([99, ...sections.flat()])]
        expect(pages.state.get().value?.sessions.map(row => Number(row.id))).toEqual(expected)
        refresh = true
        await pages.load('work')
        expect(pages.state.get().value?.sessions.map(row => Number(row.id))).toEqual(
          expected.filter(n => n !== 1),
        )
        expect(reads).toBe(sections.length * 2)
      },
    ),
    50,
  )
})

test('a stale continuation or a transient failure cannot replace a newer list, retry uses the failed cursor', async () => {
  const pending = Promise.withResolvers<SessionPage>()
  const attempts: (Cursor | null)[] = []
  const pages = sessionPages('work', async before => {
    attempts.push(before)
    if (attempts.length === 2) return pending.promise
    if (attempts.length === 4 || attempts.length === 6) throw new Error('disconnected')
    return { sessions: [chat(attempts.length)], next: cursor(attempts.length) }
  })
  await pages.load('work')
  const old = pages.more()
  await pages.load('work')
  pending.resolve({ sessions: [chat(2)], next: null })
  await old
  await pages.more()
  expect(pages.state.get().status).toBe('failed')
  expect(pages.state.get().value?.sessions).toEqual([chat(3)])
  await pages.retry()
  expect(pages.state.get().value?.sessions).toEqual([chat(3), chat(5)])
  await pages.load('work')
  expect(pages.state.get().status).toBe('failed')
  await pages.retry()
  expect(pages.state.get().value?.sessions).toEqual([chat(7), chat(8)])
  expect(attempts).toEqual([null, cursor(1), null, cursor(3), cursor(3), null, null, cursor(7)])
})

test('an unread or draft filter can match alongside the chat live state', () => {
  const view = { ...DEFAULT_VIEW, status: ['draft', 'unread', 'working'] as const }
  expect(showsState(view, 'idle', false, false)).toBe(false)
  expect(showsState(view, 'idle', true, false)).toBe(true)
  expect(showsState(view, 'idle', false, true)).toBe(true)
  expect(showsState(view, 'working', false, false)).toBe(true)
})

const ref = (connection: string, profile: string) => sessionRef(owner(connection, profile), 'one')

test('the same id on two profiles and two gateways keeps separate colors even when clearing a legacy entry', () => {
  const a = ref('local', 'default')
  const b = ref('local', 'work')
  const c = ref('remote', 'default')
  const legacy = { 'hermes.desktop.sessionColors': '{"one":"red"}' }
  expect(override(legacy, a)).toBe('red')
  expect(override(legacy, b)).toBeUndefined()
  expect(override(legacy, c)).toBeUndefined()
  const saved = changeColor(changeColor(changeColor(legacy, b, 'blue'), c, 'green'), a, null)
  expect(override(saved, a)).toBeUndefined()
  expect(override(saved, b)).toBe('blue')
  expect(override(saved, c)).toBe('green')
})

test('grouping, sorting, card style and filters round-trip through an existing home and ignore stale options', () => {
  const view = readView({
    'hermes.desktop.sidebarStatusFilter': '["working","other","unread"]',
    'hermes.desktop.sidebarProfileFilter': '["work",3]',
    'hermes.desktop.sidebarGrouping.allProfiles': 'profile',
    'hermes.desktop.sidebarCardRows': 'true',
    'hermes.desktop.sidebarSortKey': 'tokens',
    'hermes.desktop.sidebarShowArchived': 'true',
    'hermes.desktop.sidebarHideMessaging': 'true',
  })
  expect(view).toEqual({
    ...DEFAULT_VIEW,
    status: ['working', 'unread'],
    profiles: ['work'],
    grouping: 'profile',
    cards: true,
    ordering: 'tokens',
    archived: true,
    hideMessaging: true,
  })
  expect(readView(viewSettings(view))).toEqual(view)
  expect(readView(viewSettings({ ...view, grouping: 'project' })).grouping).toBe('project')
  expect(readView({ 'hermes.desktop.sidebarProfileFilter': 'broken' })).toEqual(DEFAULT_VIEW)
  expect(profileScope(['a', 'b'], null, ['deleted'])).toEqual(['a', 'b'])
  expect(profileScope(['a', 'b'], null, ['b'])).toEqual(['b'])
  expect(profileScope(['a', 'b'], 'a', ['b'])).toEqual(['a'])
})

test('the messaging filter recognizes known and reported adapters, leaving local and unregistered sources alone', () => {
  const { labels, enabled } = platformDirectory([
    { name: 'local', enabled: true },
    { name: 'plugin:notes', enabled: true },
    { name: 'wire-chat', label: 'Wire Chat', enabled: false },
  ])
  expect(enabled).toBe(false)
  expect(messagingSource(' Telegram ', labels)?.label).toBe('Telegram')
  expect(messagingSource('wire-chat', labels)?.label).toBe('Wire Chat')
  expect(messagingSource('wire-chat')).toBeNull()
  const names = [
    'telegram',
    'webhook',
    'api_server',
    'wire-chat',
    'local',
    'plugin:notes',
    'unknown',
    'codex',
  ]
  const rows = names.map((source, index) => ({ ...chat(index), source }))
  const hidden = { ...DEFAULT_VIEW, hideMessaging: true }
  const expected = new Set(names.slice(4))
  expect(new Set(applyView(hidden, rows, labels).map(row => row.source))).toEqual(expected)
  const history = historyRows(
    'machine',
    rows.map(session => ({ profile: 'home', session })),
    hidden,
    labels,
  )
  expect(new Set(history.map(row => row.session.source))).toEqual(expected)
})

test('Portal keeps the archive distinct and reserves unpinned routine runs for Routines and search', () => {
  const active = chat(1)
  const archived = { ...chat(2), archived: true }
  const run = { ...chat(3), source: 'cron' }
  const oldRun = { ...chat(4), source: 'cron', archived: true }
  const rows = [active, archived, run, oldRun]
  const archive = { ...DEFAULT_VIEW, archived: true }
  expect(applyView(DEFAULT_VIEW, rows)).toEqual([active])
  expect(new Set(applyView(archive, rows))).toEqual(new Set([archived, oldRun]))
  expect(onChatList(DEFAULT_VIEW, { ...run, source: ' Cron ' })).toBe(false)
})

test('same-id rows stay separate across profiles and a fresh active copy wins against a stale archive', () => {
  const older = { profile: 'default', session: chat(1) }
  const active = { profile: 'work', session: { ...chat(1), last_active_at: 4 } }
  const stale = { profile: 'work', session: { ...chat(1), archived: true } }
  const rows = historyRows('local', [older, active, stale], { ...DEFAULT_VIEW, archived: true })
  expect(rows).toEqual([active, older])
  const t = createTranslator('en', [], 'classic')
  const moving = new Set([rowKey('local', older)])
  const grouped = divisions(
    rows,
    { ...DEFAULT_VIEW, grouping: 'status' },
    t,
    'local',
    1,
    moving,
    new Map(),
    false,
  )
  expect(grouped.map(entry => (entry.kind === 'row' ? entry.item.profile : entry.key))).toEqual([
    'working',
    'default',
    'done',
    'work',
  ])
  const sorted = divisions(
    rows,
    { ...DEFAULT_VIEW, ordering: 'status' },
    t,
    'local',
    1,
    moving,
    new Map(),
    false,
  )
  expect(sorted.map(entry => (entry.kind === 'row' ? entry.item.profile : entry.key))).toEqual([
    'default',
    'work',
  ])
  const owners = divisions(
    rows,
    { ...DEFAULT_VIEW, grouping: 'profile' },
    t,
    'local',
    1,
    moving,
    new Map(),
    false,
  )
  expect(owners.map(entry => (entry.kind === 'row' ? entry.item.profile : entry.label))).toEqual([
    'work',
    'work',
    'default',
    'default',
  ])
})

const fork = (id: number, parent?: number, profile = 'work') => ({
  profile,
  session: { ...chat(id), parent: parent === undefined ? null : chat(parent).id },
})

test('a search can add parent context without leaking siblings or a different profile with the same id', () => {
  const parent = fork(1),
    intermediate = fork(2, 1),
    result = fork(3, 2)
  const context = [parent, intermediate, fork(4, 1), fork(1, undefined, 'elsewhere')]
  const groups = branchGroups([result], context)
  expect([...groups]).toEqual([[result, { item: parent, branches: [result] }]])
  expect([...branchGroups([result, intermediate, parent]).values()]).toEqual([
    { item: parent, branches: [result, intermediate] },
  ])
})

test('paging, missing ancestors, broken cycles and identical profiles never drop or duplicate sidebar rows', () => {
  holds(
    fc.property(fc.array(fc.nat(60), { maxLength: 60 }), links => {
      const rows = links.flatMap((parent, i) => [fork(i, parent), fork(i, parent, 'copy')])
      const grouped = [...branchGroups(rows).values()]
      const all = grouped.flatMap(group => [group.item, ...group.branches])
      expect(all.length).toBe(rows.length)
      expect(new Set(all)).toEqual(new Set(rows))
      for (const { item, branches } of grouped)
        for (const child of branches) expect(child.profile).toBe(item.profile)
    }),
    250,
  )
})

test('user-selected figures keep sub-cent and absent costs out of the row', () => {
  const sample = chat(1)
  const row = { ...sample, usage: { ...sample.usage, cost_usd: 0.004, input_tokens: 16, output_tokens: 4 } }
  expect(figures(row, ['tokens', 'cost'])).toBe('20')
  expect(figures({ ...row, usage: { ...row.usage, cost_usd: 1.234 } }, ['cost'])).toBe('$1.23')
  expect(figures({ ...row, usage: { ...row.usage, cost_usd: null } }, ['cost'])).toBe('')
  expect(readView({ 'hermes.desktop.sidebarRowMeta': '[]' }).details).toEqual([])
  const existing = readView({ 'hermes.desktop.sidebarRowMeta': '["profile","cost","tokens","invalid"]' })
  expect(readView(viewSettings(existing))).toEqual(existing)
  expect(existing.details).toEqual(['profile', 'tokens', 'cost'])
})

test('listing another agent’s current chats, archives and folders never dials the agent', async () => {
  const dials: (string | null)[] = []
  const reads: unknown[] = []
  let answer: (text: string) => void
  const transport: Transport = {
    listen: listener => {
      answer = listener
    },
    close: () => {},
    send: text => {
      const frame = parseJson(text)
      const method = field(frame, 'method')
      const params = field(frame, 'params')
      if (method !== 'hello') reads.push([method, field(params, 'profile')])
      const result =
        method === 'hello'
          ? { profile: 'default', home: '/test', pid: 1, protocol: 1, epoch: 'test', server_version: 'dev' }
          : method === 'projects.list'
            ? { projects: [], active_id: null }
            : { sessions: [], next: null }
      answer(JSON.stringify({ jsonrpc: '2.0', id: field(frame, 'id'), result }))
    },
  }
  const backends = await createBackends(async profile => {
    dials.push(profile)
    return { profile: 'default', transport }
  }, '0')
  const current = sessionLists(backends, false)('scout')
  const archive = sessionLists(backends, true)('scout')
  const projects = projectLists(backends)('scout')
  await archive.load('scout')
  await projects.reload()
  expect(dials).toEqual([null])
  expect(reads).toEqual([
    ['sessions.list', 'scout'],
    ['sessions.list', 'scout'],
    ['projects.list', 'scout'],
  ])
  for (const list of [current, archive, projects]) expect(list.state.get().status).toBe('ready')
})

test('only the selected overflow branch joins the two most recent branches', () => {
  const branches = [2, 3, 4, 5, 6].map(id => fork(id, 1))
  expect(collapsedBranches(branches, null)).toEqual(branches.slice(0, 2))
  expect(collapsedBranches(branches, chat(3).id)).toEqual(branches.slice(0, 2))
  expect(collapsedBranches(branches, chat(5).id)).toEqual([fork(2, 1), fork(3, 1), fork(5, 1)])
})

test('a saved question distinguishes a fork until a user or model supplies a distinct name', () => {
  const parent = { ...chat(1), title: 'Plan', preview: 'Shared question' }
  const branch = {
    ...fork(2, 1).session,
    title: 'Plan #2',
    title_source: 'derived',
    preview: parent.preview,
    first_branch_message: 'Choose a different route',
  }
  expect(branchLabel(branch, parent)).toBe(branch.first_branch_message)
  expect(branchLabel({ ...branch, title_source: 'user' }, parent)).toBeNull()
  expect(branchLabel({ ...branch, title_source: 'llm', title: 'Alternative' }, parent)).toBeNull()
  expect(branchLabel({ ...branch, title_source: null }, parent)).toBe(branch.first_branch_message)
  expect(branchLabel({ ...branch, first_branch_message: null }, parent)).toBeNull()
  const legacy = {
    ...branch,
    title: '草稿：1',
    title_source: null,
    first_branch_message: null,
    preview: 'Explore',
  }
  expect(branchLabel(legacy, parent)).toBe('Explore')
  expect(branchLabel(legacy)).toBeNull()
  expect(branchLabel({ ...legacy, parent: null }, parent)).toBeNull()
})

test('each chat matches exactly one sidebar status, in the same priority as the Status sort', () => {
  const priority = ['needs-input', 'working', 'unread', 'draft', 'idle'] as const
  // Columns are (unread, draft), unread only, draft only, neither.
  const cases = [
    ['needs-input', [0, 0, 0, 0]],
    ['working', [1, 1, 1, 1]],
    ['running', [1, 1, 1, 1]],
    ['idle', [2, 2, 3, 4]],
  ] as const
  for (const [live, ranks] of cases) {
    ranks.forEach((expected, column) => {
      const unread = column < 2
      const draft = column % 2 === 0
      const matches = priority.filter(state =>
        showsState({ ...DEFAULT_VIEW, status: [state] }, live, unread, draft),
      )
      expect(matches).toEqual([priority[expected]])
      expect(statusRank(live, unread, draft)).toBe(expected)
    })
  }
})

test('chat and project paging rejects a cursor cycle without appending or corrupting retry depth', async () => {
  let reads = 0
  let broken = true
  const pages = sessionPages('work', async before => {
    reads++
    if (!before) return { sessions: [chat(1)], next: cursor(1) }
    if (before === cursor(1)) return { sessions: [chat(2)], next: cursor(2) }
    return { sessions: [chat(broken ? 4 : 3)], next: broken ? cursor(1) : null }
  })
  await pages.load('work')
  await pages.more()
  const partial = pages.state.get().value
  await pages.more()
  expect(pages.state.get().status).toBe('failed')
  expect(pages.state.get().value).toBe(partial)
  broken = false
  await pages.retry()
  const complete = pages.state.get().value
  expect(complete?.sessions).toEqual([chat(1), chat(2), chat(3)])
  broken = true
  await pages.load('work')
  expect(pages.state.get().status).toBe('failed')
  expect(pages.state.get().value).toBe(complete)
  broken = false
  await pages.retry()
  expect(pages.state.get().status).toBe('ready')
  expect(reads).toBe(10)
})

test('session import skips unreadable pages without duplicating their count after a stuck cursor or retry', async () => {
  let stuck = true
  let reads = 0
  const logs = createLogList(async after => {
    reads++
    return { sessions: [], unreadable: after ? 3 : 2, host: 'test', next: after && !stuck ? null : cursor(1) }
  })
  await logs.load()
  await logs.load()
  expect(logs.state.get()).toMatchObject({ status: 'failed', next: cursor(1), unreadable: 2 })
  stuck = false
  await logs.load()
  expect(logs.state.get()).toMatchObject({ status: 'ready', next: null, unreadable: 5 })
  await logs.load()
  expect(reads).toBe(3)
  await logs.load(true)
  expect(logs.state.get()).toMatchObject({ status: 'ready', next: null, unreadable: 5 })
  expect(reads).toBe(5)
})

test('Retry on a failed session import refresh replaces the entire window without recounting old pages', async () => {
  const calls: (Cursor | null)[] = []
  const logs = createLogList(async after => {
    calls.push(after)
    if (calls.length === 4) throw new Error('Disconnected')
    return {
      sessions: [],
      unreadable: calls.length < 5 ? 1 : 2,
      host: 'test',
      next: after ? null : cursor(1),
    }
  })
  await logs.load()
  await logs.load()
  await logs.load(true)
  expect(logs.state.get()).toMatchObject({ status: 'failed', next: null, unreadable: 2 })
  await logs.load()
  expect(logs.state.get()).toMatchObject({ status: 'ready', next: null, unreadable: 4 })
  expect(calls).toEqual([null, cursor(1), null, cursor(1), null, cursor(1)])
})
