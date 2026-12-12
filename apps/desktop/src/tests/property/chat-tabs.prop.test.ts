/** The opener and fresh-chat regressions of 59d844f9f9, d9892996ae and
 * 392c6f7d9e, including ownership when session ids collide. */
import { expect, test } from 'bun:test'
import { newSessionId, parseId, type SessionId } from '@hermes/wire'
import fc from 'fast-check'

import type { Route } from '../../app/routes'
import { createBrowserTabs } from '../../browser/tabs'
import { emptyDraft, insertText, outgoing } from '../../composer/draft'
import { owner } from '../../core/ids'
import { memoryKeyValue } from '../../core/kv'
import { createStore } from '../../core/store'
import { createLayout } from '../../panes/layout'
import { createTerminals } from '../../workspace/terminals'
import { createChatTabs } from '../../panes/tabs'
import { dropSide, edges, leaves, type Split } from '../../panes/split'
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

test('project deletion releases open and closed drafts only under their owner and preserves their folders', () => {
  const kv = memoryKeyValue()
  const { tabs, typed } = setup(kv)
  tabs.startIn('other', undefined, 'shared')
  tabs.startIn('default', '/same', 'shared')
  tabs.active.get().buffer.edit(text('closed'))
  tabs.close()
  tabs.startIn('default', '/same', 'shared')
  const active = tabs.active.get()
  active.buffer.edit(text('unsent'))
  tabs.detachProject('default', 'shared')
  expect(tabs.active.get().project).toBeNull()
  expect(tabs.active.get().folder.get()).toBe('/same')
  expect(tabs.active.get().buffer).toBe(active.buffer)
  const restored = setup(kv)
  expect(restored.tabs.active.get().project).toBeNull()
  expect(restored.typed()).toBe('unsent')
  restored.tabs.slot(0)
  expect(restored.tabs.active.get().project).toBe('shared')
  tabs.reopen()
  expect(tabs.active.get().project).toBeNull()
  expect(typed()).toBe('closed')
  expect(tabs.active.get().folder.get()).toBe('/same')
  const id = newSessionId()
  tabs.promote(active, id)
  expect(tabs.find('default', id)?.buffer).toBe(active.buffer)
  expect(typed()).toBe('closed')
  tabs.promote(active, newSessionId())
  expect(tabs.find('default', id)?.buffer).toBe(active.buffer)
})

test('a retired agent before the selected draft does not shift selection on restart', () => {
  const kv = memoryKeyValue()
  const { tabs } = setup(kv)
  tabs.active.get().buffer.edit(text('first'))
  tabs.startIn('retired', undefined, 'old')
  tabs.active.get().buffer.edit(text('retired'))
  tabs.startIn('other', undefined, 'review')
  tabs.active.get().buffer.edit(text('kept'))
  tabs.startIn('default', '/workspace')
  tabs.slot(2)
  const restored = setup(kv)
  expect(restored.tabs.state.get().active.tabs.map(tab => tab.profile)).toEqual([
    'default',
    'other',
    'default',
  ])
  expect(restored.tabs.active.get().project).toBe('review')
  expect(restored.typed()).toBe('kept')
})

test('broken or duplicate tab records leave valid drafts in their original panes', () => {
  const kv = memoryKeyValue()
  const { tabs, splits } = setup(kv)
  const first = tabs.active.get()
  first.buffer.edit(text('first'))
  tabs.split(tabs.state.get().active, 'rows')
  const selected = tabs.active.get()
  selected.buffer.edit(text('active'))
  tabs.newTab()
  const last = tabs.active.get()
  last.buffer.edit(text('last'))
  const saved = (draft: string) => ({ profile: selected.profile, chat: { draft } })
  kv.set(
    'hermes.desktop.tabs.v1:local/default',
    JSON.stringify({
      focus: 1,
      groups: [
        { selected: 0, tabs: [saved(first.draftId)] },
        {
          selected: 2,
          tabs: [saved(first.draftId), saved('invalid'), saved(selected.draftId), saved(last.draftId)],
        },
      ],
    }),
  )
  const restored = setup(kv, 'local', splits.get())
  expect(restored.tabs.state.get().groups.map(group => group.tabs.length)).toEqual([1, 2])
  expect(restored.typed()).toBe('active')
  restored.tabs.slot(1)
  expect(restored.typed()).toBe('last')
})

test('a gateway draft remembers explicit Home separately from an untouched folder', () => {
  const kv = memoryKeyValue()
  const { tabs } = setup(kv, 'lab')
  tabs.startIn('default', null)
  const restored = setup(kv, 'lab')
  expect(restored.tabs.active.get().folder.get()).toBeNull()
  restored.tabs.newTab()
  expect(restored.tabs.state.get().active.tabs).toHaveLength(2)
  expect(restored.tabs.active.get().folder.get()).toBeUndefined()
})

test('a rename moves unsent drafts, session files and closed tabs on exactly the owning gateway', () => {
  const kv = memoryKeyValue()
  const id = newSessionId()
  const remote = setup(kv, 'lab')
  remote.tabs.startIn('old', undefined, 'unchanged')
  remote.tabs.active.get().buffer.edit(text('remote'))
  const { tabs, typed } = setup(kv)
  tabs.startIn('old', '/workspace', 'planning')
  const first = tabs.active.get()
  first.buffer.edit(text('keep planning'))
  tabs.files.open(first, '/workspace/notes.md')
  tabs.open(session(id, 'old'))
  const current = tabs.active.get()
  current.buffer.edit(text('session draft'))
  tabs.close()
  const renamed = tabs.prepareProfileChange('old', 'other')
  expect(tabs.active.get().profile).toBe('old')
  renamed()
  expect(tabs.active.get().profile).toBe('other')
  expect(tabs.active.get().project).toBe('planning')
  expect(tabs.active.get().folder.get()).toBe('/workspace')
  expect(typed()).toBe('keep planning')
  expect(fileStrip(tabs.files.state.get(), tabs.active.get()).active?.path).toBe('/workspace/notes.md')
  expect(remote.typed()).toBe('remote')
  expect(remote.tabs.active.get().profile).toBe('old')
  tabs.reopen()
  expect(tabs.active.get().route).toEqual(session(id, 'other'))
  expect(typed()).toBe('session draft')
  expect(setup(kv).typed()).toBe('session draft')
  tabs.open(session(id, 'old'))
  expect(typed()).toBe('')
  tabs.open(session(id, 'other'))
  expect(typed()).toBe('session draft')
  const removed = tabs.prepareProfileChange('other')
  removed()
  expect(tabs.state.get().active.tabs.some(tab => tab.profile === 'other')).toBe(false)
  tabs.reopen()
  expect(tabs.active.get().profile).not.toBe('other')
  tabs.open(session(id, 'other'))
  expect(typed()).toBe('')
})

test('a rename cannot silently overwrite another stored draft or a still uploading file', () => {
  const kv = memoryKeyValue()
  const { tabs, typed } = setup(kv)
  const id = newSessionId()
  tabs.open(session(id, 'other'))
  tabs.active.get().buffer.edit(text('prior'))
  tabs.open(session(id, 'old'))
  tabs.active.get().buffer.edit(text('mine'))
  expect(() => tabs.prepareProfileChange('old', 'other')).toThrow('saved draft')
  expect(typed()).toBe('mine')
  tabs.active.get().buffer.uploads.add('keep.txt', () => new Promise(() => {}))
  expect(() => tabs.prepareProfileChange('old', 'new')).toThrow('pending uploads')
  tabs.open(session(id, 'other'))
  expect(typed()).toBe('prior')
})

test('a failed draft copy preserves every original, and a rename commit reads the latest value', () => {
  const storage = memoryKeyValue()
  let copies = 0
  const kv = {
    ...storage,
    set: (key: string, value: string) => {
      if (key.startsWith('hermes.desktop.draft.v1:local/other/') && ++copies === 2)
        throw new Error('quota exceeded')
      storage.set(key, value)
    },
  }
  const { tabs, typed } = setup(kv)
  const first = newSessionId()
  const second = newSessionId()
  tabs.open(session(first, 'old'))
  tabs.active.get().buffer.edit(text('one'))
  tabs.open(session(second, 'old'))
  const tab = tabs.active.get()
  tab.buffer.edit(text('two'))
  const renamed = tabs.prepareProfileChange('old', 'other')
  tab.buffer.edit(text('changed'))
  expect(renamed).toThrow('quota exceeded')
  expect(tabs.active.get()).toBe(tab)
  expect(storage.keys('hermes.desktop.draft.v1:local/old/')).toHaveLength(2)
  renamed()
  expect(typed()).toBe('changed')
  expect(storage.keys('hermes.desktop.draft.v1:local/old/')).toHaveLength(0)
  tabs.open(session(first, 'other'))
  expect(typed()).toBe('one')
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

const withTools = (kv = memoryKeyValue(), connection = 'local') => {
  const { tabs, splits } = setup(kv, connection)
  const look = createStore({ simple: false })
  const layout = createLayout(kv, look)
  const terminals = createTerminals()
  const toggle = tabs.panels.bind(tabs.state, layout, terminals)
  return { tabs, splits, side: layout.side, look, terminals, toggle }
}

test('each chat owns its tools even when first send finishes in the background and session ids collide', () => {
  const kv = memoryKeyValue()
  const { tabs, side } = withTools(kv)
  const draft = tabs.active.get()
  const id = newSessionId()
  side.set('files')
  tabs.open(session(id, 'other'))
  expect(side.get()).toBe('files')
  side.set(null)
  tabs.promote(draft, id)
  expect(side.get()).toBeNull()
  tabs.open(session(id))
  expect(side.get()).toBe('files')
  side.set('review')
  const again = withTools(kv)
  expect(again.side.get()).toBe('review')
  again.tabs.open(session(id, 'other'))
  expect(again.side.get()).toBeNull()
  again.tabs.forget('default', id)
  again.tabs.open(session(id))
  expect(again.side.get()).toBeNull()
  const elsewhere = withTools(kv, 'lab')
  elsewhere.side.set('files')
  elsewhere.tabs.open({ kind: 'session', owner: { connection: 'lab', profile: 'other' }, session: id })
  expect(elsewhere.side.get()).toBe('files')
})

test('switching between visible split chats keeps the shared side panel steady while preserving both choices', () => {
  const { tabs, splits, side } = withTools()
  const a = session(newSessionId())
  const b = session(newSessionId())
  tabs.open(a)
  side.set('review')
  tabs.open(b)
  side.set(null)
  tabs.open(a, 'columns')
  for (let i = 0; i < 6; i++) {
    tabs.open(i % 2 === 0 ? b : a)
    expect(side.get()).toBeNull()
  }
  splits.set(null)
  expect(side.get()).toBe('review')
  tabs.open(b)
  expect(side.get()).toBeNull()
})

test('switching modes or chats does not transfer a guest or start a dormant shell', () => {
  const { tabs, look, side, terminals } = withTools()
  const id = newSessionId()
  const other = session(newSessionId())
  side.set('browser')
  terminals.create('default', '/work')
  const original = terminals.state.get().current
  if (!original) throw new Error('no terminal')
  original.focus = () => {
    throw new Error('focus stolen')
  }
  tabs.promote(tabs.active.get(), id)
  tabs.open(other)
  expect(side.get()).toBeNull()
  expect(terminals.state.get().visible).toBe(true)
  terminals.hide()
  side.set('files')
  look.set({ simple: true })
  tabs.open(session(id))
  side.set('review')
  look.set({ simple: false })
  expect(side.get()).toBe('browser')
  expect(terminals.state.get().visible).toBe(true)
  expect(terminals.state.get().focusOnShow).toBe(false)
  tabs.open(other)
  expect(side.get()).toBe('files')
  expect(terminals.state.get().visible).toBe(false)
  delete original.focus
  tabs.open(session(id))
  expect(terminals.state.get().visible).toBe(false)
  expect(terminals.state.get().tabs).toEqual([original])
})

test('a visited chat keeps the layout it borrowed until the user changes it there', () => {
  holds(
    fc.property(
      fc.array(fc.tuple(fc.nat(5), fc.constantFrom('files', 'review', 'close', 'visit')), {
        minLength: 8,
        maxLength: 45,
      }),
      steps => {
        const { tabs, side } = withTools()
        const chats = Array.from({ length: 6 }, () => session(newSessionId()))
        const wanted = new Map<number, 'files' | 'review' | null>()
        let shown: 'files' | 'review' | null = null
        for (const [i, action] of steps) {
          const chat = chats[i]
          if (!chat) throw new Error('missing chat')
          tabs.open(chat)
          if (!wanted.has(i)) wanted.set(i, shown)
          shown = wanted.get(i) ?? null
          expect(side.get()).toBe(shown)
          if (action === 'visit') continue
          shown = action === 'close' ? null : action
          side.set(shown)
          wanted.set(i, shown)
        }
      },
    ),
    160,
  )
})

test('Show returns to the tool hidden in this chat, even after first send', () => {
  const { tabs, side, toggle } = withTools()
  const id = newSessionId()
  side.set('browser')
  toggle()
  expect(side.get()).toBeNull()
  tabs.promote(tabs.active.get(), id)
  tabs.open(session(newSessionId()))
  toggle()
  expect(side.get()).toBe('files')
  tabs.open(session(id))
  expect(side.get()).toBeNull()
  toggle()
  expect(side.get()).toBe('browser')
  side.set(null)
  toggle()
  expect(side.get()).toBe('files')
})

test('a gateway draft accepts only a folder owned by the selected remote profile', () => {
  const kv = memoryKeyValue()
  const { tabs } = setup(kv, 'lab')
  const draft = tabs.active.get()
  const remote = { owner: owner('lab', 'default'), path: '/remote' }
  tabs.chooseFolder(draft, '/native')
  tabs.chooseFolder(draft, { ...remote, owner: owner('lab', 'other') })
  tabs.chooseFolder(draft, { ...remote, owner: owner('new-lab', 'default') })
  expect(draft.folder.get()).toBeUndefined()
  tabs.chooseFolder(draft, remote)
  expect(draft.folder.get()).toBe('/remote')
  expect(setup(kv, 'lab').tabs.active.get().folder.get()).toBe('/remote')
  expect(setup(kv, 'local').tabs.active.get().folder.get()).toBeUndefined()
  expect(setup(kv, 'new-lab').tabs.active.get().folder.get()).toBeUndefined()
  tabs.startIn('other', remote, 'other-id')
  expect(tabs.active.get()).toBe(draft)
  tabs.startIn('other', { ...remote, owner: owner('lab', 'other') }, 'other-id')
  expect(tabs.active.get().folder.get()).toBe('/remote')
  expect(tabs.active.get().project).toBe('other-id')
})

test('failed chat saves retain the original tab and discard requires the reviewed version', () => {
  const kv = memoryKeyValue()
  const { tabs } = setup({
    ...kv,
    set: (key, value) => {
      if (key.startsWith('hermes.desktop.draft.v1:')) throw new Error('Full')
      kv.set(key, value)
    },
  })
  tabs.open(session(newSessionId()))
  const tab = tabs.active.get()
  tab.buffer.edit(text('initial'))
  const earlier = tabs.unsaved.get()[0]
  if (!earlier) throw new Error('Expected unsaved chat')
  tabs.open(session(newSessionId()), undefined, true)
  expect(tabs.state.get().active.tabs).toContain(tab)
  tabs.close([tab])
  expect(tabs.reviewUnsaved.get()).toBe(true)
  expect(tabs.state.get().active.tabs).toContain(tab)
  tab.buffer.edit(text('later'))
  tab.buffer.discardUnsaved(earlier.shown)
  expect(tab.buffer.state.get().draft).toEqual(text('later'))
  tab.buffer.discardUnsaved(tab.buffer.state.get())
  expect(tabs.unsaved.get()).toEqual([])
  expect(tab.buffer.state.get().draft).toEqual(emptyDraft)
})

test('stacked project drafts keep the chosen owner, and single-pane replacement still protects unsent text', () => {
  const { tabs, typed } = setup()
  const blank = tabs.active.get()
  tabs.startIn('work', undefined, 'notes', 'stack')
  const project = tabs.active.get()
  expect(project.profile).toBe('work')
  expect(project.project).toBe('notes')
  expect(tabs.state.get().active.tabs).toEqual([blank, project])
  project.buffer.edit(text('notes in progress'))
  tabs.startIn('default', undefined, undefined, 'replace')
  expect(tabs.state.get().active.tabs).toHaveLength(3)
  tabs.startIn('other', undefined, 'tasks', 'replace')
  expect(tabs.state.get().active.tabs).toHaveLength(3)
  expect(tabs.active.get().profile).toBe('other')
  tabs.select(project)
  expect(typed()).toBe('notes in progress')
})

test('placing a new chat in any direction preserves agent, siblings and order on restore', () => {
  for (const { side } of edges) {
    const kv = memoryKeyValue()
    const { tabs, splits } = setup(kv, 'lab')
    const original = tabs.state.get().active
    original.selected.buffer.edit(text('Earlier draft'))
    tabs.placeDraft('other', original, side)
    const index = side === 'left' || side === 'top' ? 0 : 1
    const state = tabs.state.get()
    expect(state.groups[index]).toBe(state.active)
    expect(state.groups[1 - index]).toBe(original)
    expect(state.active.selected.profile).toBe('other')
    expect(splits.get()?.axis).toBe(side === 'left' || side === 'right' ? 'columns' : 'rows')
    state.active.selected.buffer.edit(text('New owner'))
    const restored = setup(kv, 'lab', splits.get())
    expect(restored.typed()).toBe('New owner')
    expect(restored.tabs.active.get().profile).toBe('other')
    expect(restored.tabs.state.get().groups[1 - index]?.selected.key).toBe(original.selected.key)
  }
})

test('dropping on a tab strip inserts at the slot and refuses stale groups or retired agents', () => {
  const { tabs } = setup()
  const strip = tabs.state.get().active
  tabs.placeDraft('other', strip, 'center', 0)
  const next = tabs.state.get()
  expect(next.active.tabs[0]?.profile).toBe('other')
  expect(next.active.tabs[1]).toBe(strip.selected)
  tabs.placeDraft('other', strip, 'right')
  tabs.placeDraft('gone', next.active, 'bottom')
  expect(tabs.state.get()).toBe(next)
  tabs.close([next.active.selected])
  expect(tabs.active.get()).toBe(strip.selected)
})

test('the center and dominant split edge scale with the pane dimensions', () => {
  holds(
    fc.property(fc.integer({ min: 100, max: 2000 }), fc.integer({ min: 100, max: 2000 }), (width, height) => {
      const at = (x: number, y: number) =>
        dropSide({ width, height, left: 210, top: 44 }, 210 + x * width, 44 + y * height)
      expect(at(0.5, 0.5)).toBe('center')
      expect(at(0.3, 0.3)).toBe('center')
      expect(at(0.9, 0.75)).toBe('right')
      expect(at(0.1, 0.25)).toBe('left')
      expect(at(0.52, 0.1)).toBe('top')
      expect(at(0.48, 0.9)).toBe('bottom')
    }),
    300,
  )
})
