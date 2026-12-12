/** The opener and fresh-chat regressions of 59d844f9f9, d9892996ae and
 * 392c6f7d9e, including ownership when session ids collide. */
import { expect, test } from 'bun:test'
import { newSessionId, parseId, type SessionId } from '@hermes/wire'
import fc from 'fast-check'

import type { Route } from '../../app/routes'
import { createBrowserTabs } from '../../browser/tabs'
import { emptyDraft, insertText, outgoing } from '../../composer/draft'
import { memoryKeyValue } from '../../core/kv'
import { createStore } from '../../core/store'
import { createChatTabs } from '../../panes/tabs'
import { leaves, type Split } from '../../panes/split'
import { fileStrip } from '../../workspace/file-tabs'
import { holds } from './support/holds'
import { sharedStorage } from './support/shared-storage'

const session = (id: SessionId, profile = 'default') => ({
  kind: 'session' as const,
  owner: { connection: 'local', profile },
  session: id,
})
const text = (value: string) => insertText(emptyDraft, 0, value)
const setup = (kv = memoryKeyValue(), connection = 'local', initial: Split = null, running = false) => {
  const route = createStore<Route>({ kind: 'new-chat' })
  const splits = createStore<Split>(initial)
  const tabs = createChatTabs(
    { kv, route, navigate: route.set },
    {
      home: 'default',
      connection,
      persist: true,
      profiles: new Set(['default', 'other']),
      splits,
      running: () => running,
    },
  )
  return { route, splits, tabs, typed: () => outgoing(tabs.active.get().buffer.state.get().draft).text }
}

test('only a blank draft of the right agent is reused and plus on a typed chat leaves its text intact', () => {
  const { tabs, typed } = setup()
  const original = tabs.active.get()
  tabs.newTab()
  tabs.newTab()
  expect(tabs.active.get()).toBe(original)
  original.buffer.edit(text('kept'))
  tabs.newChat('other')
  expect(tabs.active.get().profile).toBe('other')
  tabs.newTab()
  expect(tabs.active.get().profile).toBe('default')
  expect(typed()).toBe('')
  tabs.slot(0)
  expect(typed()).toBe('kept')
})

test('file previews follow a promoted draft and only share pins within one profile', () => {
  const kv = memoryKeyValue()
  const { tabs } = setup(kv)
  const draft = tabs.active.get()
  const id = newSessionId()
  const here = () => fileStrip(tabs.files.state.get(), tabs.active.get())
  tabs.files.open(draft, '/repo/notes.md')
  tabs.files.open(draft, '/repo/file.ts')
  tabs.files.pin(draft, '/repo/notes.md')
  tabs.newTab()
  expect(tabs.active.get()).not.toBe(draft)
  expect(here().tabs.map(tab => tab.path)).toEqual(['/repo/notes.md'])
  tabs.open(session(id, 'other'))
  tabs.files.open(tabs.active.get(), '/repo/file.ts')
  tabs.promote(draft, id)
  expect(here().tabs.map(tab => tab.path)).toEqual(['/repo/file.ts'])
  tabs.files.moved('default', '/repo', '/renamed')
  expect(here().active?.path).toBe('/repo/file.ts')
  tabs.open(session(id))
  expect(here().active?.path).toBe('/renamed/file.ts')
  const restored = setup(kv).tabs
  restored.open(session(id))
  const current = () => fileStrip(restored.files.state.get(), restored.active.get())
  expect(current().tabs.map(tab => tab.path)).toEqual(['/renamed/notes.md', '/renamed/file.ts'])
  expect(current().active?.path).toBe('/renamed/file.ts')
  restored.forget('default', id)
  restored.open(session(id))
  expect(current().tabs.map(tab => tab.path)).toEqual(['/renamed/notes.md'])
  restored.files.moved('default', '/renamed', null)
  expect(current().tabs).toHaveLength(0)
  restored.open(session(id, 'other'))
  expect(current().active?.path).toBe('/repo/file.ts')
  expect(setup(kv, 'other-host').tabs.files.state.get().tabs).toHaveLength(0)
})

test('file tab close respects the opener until a manual switch and renames match only descendants', () => {
  const { tabs } = setup()
  const { files } = tabs
  const chat = tabs.active.get()
  const here = () => fileStrip(files.state.get(), chat)
  for (const path of ['/repo/first', '/repo/second', '/repository/third', '/repo/first', '/repo/fourth'])
    files.open(chat, path)
  expect(here().tabs).toHaveLength(4)
  files.close(chat, new Set(['/repo/fourth']))
  expect(here().active?.path).toBe('/repo/first')
  files.open(chat, '/repo/fourth')
  files.open(chat, '/repo/second')
  files.open(chat, '/repo/fourth')
  files.close(chat, new Set(['/repo/fourth']))
  expect(here().active?.path).toBe('/repository/third')
  files.moved(chat.profile, '/repo', '/moved')
  expect(here().tabs.map(tab => tab.path)).toEqual(['/moved/first', '/moved/second', '/repository/third'])
  files.close(chat, new Set(['/moved/first', '/moved/second']))
  expect(here().active?.path).toBe('/repository/third')
})

test('close returns to opener, including after promotion; an explicit later selection forgets the opener', () => {
  const { tabs } = setup()
  const first = tabs.active.get()
  first.buffer.edit(text('one'))
  tabs.newTab()
  const second = tabs.active.get()
  second.buffer.edit(text('two'))
  tabs.select(first)
  tabs.newTab()
  const third = tabs.active.get()
  tabs.promote(third, newSessionId())
  tabs.close()
  expect(tabs.active.get()).toBe(first)
  tabs.reopen()
  const restored = tabs.active.get()
  tabs.select(first)
  tabs.select(restored)
  tabs.close()
  expect(tabs.active.get()).toBe(second)
})

test('a promotion after switching panes updates the original owner without stealing focus; refused text and files survive reload', () => {
  const kv = memoryKeyValue()
  const { tabs, splits } = setup(kv)
  const first = tabs.active.get()
  const id = newSessionId()
  const file = parseId('AttachmentId', 'stored-attachment')
  if (!file) throw new Error('invalid attachment fixture')
  tabs.open(session(id, 'other'), 'columns')
  tabs.active.get().buffer.edit(text('theirs'))
  tabs.promote(first, id)
  first.buffer.restore(text('ours'), [{ id: file, name: 'keep.txt', size: 10, mime: 'text/plain' }])
  expect(tabs.active.get().profile).toBe('other')
  const restored = setup(kv, 'local', splits.get())
  expect(restored.typed()).toBe('theirs')
  restored.tabs.open(session(id))
  expect(restored.typed()).toBe('ours')
  expect(restored.tabs.active.get().buffer.state.get().files[0]?.id).toBe(file)
  const remote = setup(kv, 'remote')
  remote.tabs.open(session(id))
  expect(remote.typed()).toBe('')
})

test('closing a running session waits for confirmation without disturbing another selected chat', () => {
  const { tabs } = setup(memoryKeyValue(), 'local', null, true)
  tabs.open(session(newSessionId()))
  const running = tabs.active.get()
  tabs.close()
  expect(tabs.confirming.get()).toEqual([running])
  expect(tabs.active.get()).toBe(running)
  tabs.slot(0)
  const current = tabs.active.get()
  tabs.close(tabs.confirming.get(), true)
  expect(tabs.active.get()).toBe(current)
  expect(tabs.state.get().active.tabs).toHaveLength(1)
})

test('a second window cannot resurrect a draft after the first sends it', () => {
  const storage = sharedStorage()
  const first = setup(storage.view('a'))
  const id = newSessionId()
  first.tabs.open(session(id))
  first.tabs.active.get().buffer.edit(text('send once'))
  const second = setup(storage.view('b'))
  expect(second.typed()).toBe('send once')
  first.tabs.active.get().buffer.clear()
  second.tabs.close()
  second.tabs.reopen()
  while (storage.pendingFor('b')) storage.deliver('b', false)
  expect(second.typed()).toBe('')
})

test('arbitrary moves, splits, closes and restores keep every remaining chat in exactly one pane', () => {
  holds(
    fc.property(fc.array(fc.nat(12), { minLength: 5, maxLength: 45 }), steps => {
      const { tabs, splits } = setup()
      for (const n of steps) {
        const deck = tabs.state.get()
        const tab = deck.active.selected
        if (n === 0) tabs.newTab()
        if (n === 1) tabs.close()
        if (n === 2) tabs.reopen()
        if (n === 3) tabs.cycle(-1)
        if (n === 4) tabs.split(deck.active, 'rows')
        if (n === 5) tabs.split(deck.active, 'columns', tab)
        if (n === 6) tabs.open(session(newSessionId(), 'other'))
        if (n === 7) tabs.close(deck.active.tabs)
        if (n === 8) splits.set(null)
        if (n === 9) tabs.move(tab.key, deck.groups[0] ?? deck.active)
        if (n === 10) tabs.slot(0)
        if (n === 11) tabs.move(tab.key, deck.active, deck.active.tabs[0])
        if (n === 12) tab.buffer.edit(text('hello'))
        const { groups, active } = tabs.state.get()
        expect(groups.includes(active)).toBe(true)
        expect(groups.length).toBe(leaves(splits.get()))
        const keys = groups.flatMap(group => group.tabs.map(item => item.key))
        expect(new Set(keys).size).toBe(keys.length)
        for (const strip of groups) {
          expect(strip.tabs.includes(strip.selected)).toBe(true)
          if (strip.opener) expect(strip.tabs.includes(strip.opener)).toBe(true)
        }
      }
    }),
    300,
  )
})

test('a project with no folder follows its own agent and draft through restart and a second empty tab', () => {
  const kv = memoryKeyValue()
  const { tabs } = setup(kv)
  tabs.startIn('other', undefined, 'folderless')
  tabs.newChat('other')
  expect(tabs.active.get().project).toBeNull()
  const { tabs: reopened } = setup(kv)
  reopened.slot(0)
  expect(reopened.active.get().profile).toBe('other')
  expect(reopened.active.get().project).toBe('folderless')
  expect(reopened.active.get().folder.get()).toBeUndefined()
  const remote = setup(kv, 'remote')
  remote.tabs.startIn('default', undefined, 'remote-only')
  expect(remote.tabs.active.get().project).toBe('remote-only')
  expect(remote.tabs.active.get().folder.get()).toBeUndefined()
})

test('project tabs preserve draft folders through restart, delayed pickers and explicit Home', () => {
  const kv = memoryKeyValue()
  const { tabs } = setup(kv)
  const original = tabs.active.get()
  tabs.chooseFolder(original, '/repo')
  original.buffer.edit(text('in the main checkout'))
  tabs.startIn('default', '/repo/.worktrees/review')
  tabs.chooseFolder(original, '/wrong')
  expect(tabs.active.get().folder.get()).toBe('/repo/.worktrees/review')
  tabs.startIn('default', null)
  const reopened = setup(kv)
  expect(reopened.tabs.active.get().folder.get()).toBeNull()
  reopened.tabs.slot(1)
  expect(reopened.tabs.active.get().folder.get()).toBe('/repo/.worktrees/review')
  reopened.tabs.slot(0)
  expect(reopened.tabs.active.get().folder.get()).toBe('/repo')
  expect(reopened.typed()).toBe('in the main checkout')
  const remote = setup(kv, 'remote')
  remote.tabs.startIn('default', '/repo')
  expect(remote.tabs.active.get().folder.get()).toBeUndefined()
})

test('reapplying a grid does not accumulate temporary blank chat tabs', () => {
  const { tabs, splits } = setup()
  const first = tabs.active.get()
  first.buffer.edit(text('never dropped'))
  for (let i = 0; i < 5; i++) {
    tabs.split(tabs.state.get().active, 'rows')
    tabs.select(first)
    splits.set(null)
  }
  expect(tabs.state.get().active.tabs).toEqual([first])
})

test('native preview close removes only the selected page of its chat, including after first send', () => {
  holds(
    fc.property(fc.array(fc.nat(), { minLength: 1, maxLength: 20 }), choices => {
      const { tabs, typed } = setup()
      const browser = createBrowserTabs()
      const first = tabs.active.get()
      first.buffer.edit(text('preserved'))
      browser.preview(first, 'http://localhost/original')
      const original = browser.forChat(first, false)?.state.get()
      tabs.newTab()
      const next = tabs.active.get()
      for (const index of choices.keys()) browser.preview(next, 'http://localhost/' + index)
      const deck = browser.forChat(next, false)
      if (!deck) throw new Error('no preview')
      tabs.promote(next, newSessionId())
      const active = tabs.active.get()
      expect(browser.forChat(active, false)).toBe(deck)
      let hidden = false
      for (const n of choices) {
        const { pages } = deck.state.get()
        const target = pages[n % pages.length]
        if (!target) throw new Error('missing page')
        deck.select(target)
        browser.closeActive(active, () => {
          hidden = true
        })
        const state = deck.state.get()
        expect(hidden).toBe(pages.length === 1)
        expect(state.pages).not.toContain(target)
        expect(state.pages).toContain(state.active)
        if (pages.length === 1) expect(state.active.location.get().url).toBe('')
        else expect(state.pages).toEqual(pages.filter(page => page !== target))
      }
      expect(browser.forChat(first, false)?.state.get()).toBe(original)
      expect(tabs.active.get()).toBe(active)
      tabs.select(first)
      expect(typed()).toBe('preserved')
    }),
    200,
  )
})
