/** A missing profile inventory is different from an authoritative deletion. */
import { expect, test } from 'bun:test'
import { newSessionId } from '@hermes/wire'
import type { Route } from '../../app/routes'
import { emptyDraft, insertText, outgoing } from '../../composer/draft'
import { owner } from '../../core/ids'
import { memoryKeyValue } from '../../core/kv'
import { createStore } from '../../core/store'
import type { Split } from '../../panes/split'
import { createChatTabs, type ChatTab } from '../../panes/tabs'
import { createTerminals } from '../../workspace/terminals'

const boot = (
  kv: ReturnType<typeof memoryKeyValue>,
  profiles: Set<string>,
  awaitingRoster = false,
  connection = 'local',
  initial: Split = null,
  start: Route = { kind: 'new-chat' },
) => {
  const route = createStore<Route>(start)
  const splits = createStore<Split>(initial)
  const tabs = createChatTabs(
    { route, kv, navigate: route.set },
    {
      home: 'default',
      connection,
      profiles,
      persist: true,
      awaitingRoster,
      splits,
      running: () => false,
    },
  )
  return { tabs, splits, route }
}
const full = () => new Set(['default', 'other'])
const draft = (tab: ChatTab) => outgoing(tab.buffer.state.get().draft).text
const type = (tab: ChatTab, text: string) => tab.buffer.edit(insertText(emptyDraft, 0, text))
const all = (tabs: ReturnType<typeof createChatTabs>) => tabs.state.get().groups.flatMap(strip => strip.tabs)

test('deferred agent restores the selected split and file preview after another unavailable restart', () => {
  const kv = memoryKeyValue()
  const first = boot(kv, full())
  const prior = first.tabs.active.get()
  type(prior, 'home')
  first.tabs.placeDraft('other', first.tabs.state.get().active, 'left')
  const chosen = first.tabs.active.get()
  type(chosen, 'agent')
  first.tabs.files.open(chosen, '/work/a.md')
  const split = first.splits.get()
  const known = new Set(['default'])
  const second = boot(kv, known, true, 'local', split)
  expect(all(second.tabs).map(tab => tab.profile)).toEqual(['default', 'default'])
  expect(second.tabs.files.state.get().tabs).toHaveLength(0)
  const home = all(second.tabs)[1]
  if (!home) throw new Error('Missing original home tab')
  second.tabs.files.open(home, '/home/b.md')
  const { tabs } = boot(kv, known, true, 'local', split)
  known.add('other')
  tabs.restoreProfiles()
  expect(all(tabs).map(draft)).toEqual(['agent', 'home'])
  expect(tabs.active.get().key).toBe(chosen.key)
  expect(
    tabs.files.state
      .get()
      .tabs.map(file => file.path)
      .toSorted(),
  ).toEqual(['/home/b.md', '/work/a.md'])
  tabs.restoreProfiles()
  expect(all(tabs).map(draft)).toEqual(['agent', 'home'])
})

test('typing during a roster outage never switches away or loses the other machine’s same-name draft', () => {
  const kv = memoryKeyValue()
  for (const connection of ['lab', 'local']) {
    const { tabs } = boot(kv, full(), false, connection)
    tabs.startIn('other', { owner: owner(connection, 'other'), path: '/notes' }, 'project')
    type(tabs.active.get(), connection)
  }
  const known = new Set(['default'])
  const { tabs } = boot(kv, known, true, 'lab')
  const here = tabs.active.get()
  type(here, 'new')
  known.add('other')
  tabs.restoreProfiles()
  expect(tabs.active.get()).toBe(here)
  expect(all(tabs).map(draft)).toEqual(['lab', 'new'])
  const next = boot(kv, full(), false, 'lab').tabs
  expect(all(next).map(draft)).toEqual(['lab', 'new'])
  expect(all(next)[0]?.folder.get()).toBe('/notes')
  expect(all(next)[0]?.project).toBe('project')
  expect(draft(next.active.get())).toBe('new')
  expect(draft(boot(kv, full()).tabs.active.get())).toBe('local')
})

test('do not open a saved agent deep link until confirmed, never resurrect it after deletion', () => {
  const kv = memoryKeyValue()
  const start = {
    kind: 'session',
    session: newSessionId(),
    owner: { profile: 'other', connection: 'local' },
  } as const
  boot(kv, full()).tabs.open(start)
  const known = new Set(['default'])
  const { tabs } = boot(kv, known, true, 'local', null, start)
  expect(all(tabs).map(tab => tab.profile)).toEqual(['default'])
  tabs.restoreProfiles()
  known.add('other')
  tabs.restoreProfiles()
  expect(boot(kv, full()).tabs.find('other', start.session)).toBeUndefined()
})

test('unknown shells stay inert while local terminal edits persist, deleted shells never return', () => {
  const kv = memoryKeyValue()
  const config = { kv, home: 'default', profiles: full() }
  const first = createTerminals(config)
  first.create('other', '/original')
  first.create('removed', '/old')
  const known = new Set(['default'])
  const cold = createTerminals({ ...config, profiles: known, awaitingRoster: true })
  expect(cold.state.get().tabs).toHaveLength(0)
  cold.create('default', '/new')
  const again = createTerminals({ ...config, profiles: known, awaitingRoster: true })
  known.add('other')
  again.restoreProfiles()
  expect(again.state.get().visible).toBe(false)
  expect(again.state.get().current?.profile).toBe('default')
  const next = createTerminals({ ...config, profiles: new Set([...full(), 'removed']) })
  expect(
    next.state
      .get()
      .tabs.map(tab => tab.details.get().cwd)
      .toSorted(),
  ).toEqual(['/new', '/original'])
})

test('retry selects the remembered second tab when the entire pane was unavailable', () => {
  const kv = memoryKeyValue()
  const { tabs } = boot(kv, full())
  tabs.newChat('other')
  type(tabs.active.get(), 'first')
  tabs.startIn('other', null)
  type(tabs.active.get(), 'second')
  const known = new Set(['default'])
  const next = boot(kv, known, true).tabs
  known.add('other')
  next.restoreProfiles()
  expect(all(next).map(draft)).toEqual(['first', 'second'])
  expect(draft(next.active.get())).toBe('second')
})

test('a file command opened during retry takes precedence over the same saved preview', () => {
  const kv = memoryKeyValue()
  const first = boot(kv, full()).tabs
  first.newChat('other')
  const tab = first.active.get()
  first.files.open(tab, '/a')
  const known = new Set(['default'])
  const next = boot(kv, known, true).tabs
  next.files.open(tab, '/a')
  next.files.open(tab, '/b')
  const again = boot(kv, full()).tabs
  expect(again.files.state.get().tabs.map(item => item.path)).toEqual(['/a', '/b'])
  known.add('other')
  next.restoreProfiles()
  expect(next.files.state.get().tabs.map(item => item.path)).toEqual(['/a', '/b'])
  expect(next.files.state.get().selections.map(item => item.path)).toEqual(['/b'])
})
