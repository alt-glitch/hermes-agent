import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { memoryKeyValue } from '../../core/kv'
import { createTerminals } from '../../workspace/terminals'
import { holds } from './support/holds'

test('relaunch restores only local user tab metadata for existing profiles, with a fresh hidden shell', () => {
  const kv = memoryKeyValue()
  const profiles = new Set(['alpha', 'beta'])
  const options = { kv, home: 'alpha', profiles }
  const original = createTerminals(options)
  original.create('beta', '/other')
  original.create('alpha', '/project')
  const current = original.state.get().current
  if (!current) throw new Error('missing tab')
  current.read = () => ({ text: 'private output' })
  current.details.update(info => ({ ...info, cwd: '/project/subfolder', shell: 'zsh', name: 'Build logs' }))
  const [key] = kv.keys('hermes.desktop.terminals.')
  if (!key) throw new Error('missing snapshot')
  expect(kv.get(key)).not.toContain('private output')
  expect(createTerminals({ ...options, home: 'beta' }).state.get().tabs).toHaveLength(0)
  const both = createTerminals(options)
  expect(both.state.get().tabs).toHaveLength(2)
  expect(both.state.get().current?.profile).toBe('alpha')
  profiles.delete('beta')
  const restored = createTerminals(options)
  const { tabs, current: selected, visible } = restored.state.get()
  expect(tabs).toHaveLength(1)
  expect(visible).toBe(false)
  if (!selected) throw new Error('missing selection')
  expect(selected.details.get()).toEqual({ cwd: '/project/subfolder', shell: 'zsh', name: 'Build logs' })
  expect(selected.read).toBeUndefined()
  restored.close(selected)
  selected.details.update(info => ({ ...info, cwd: '/stale-probe' }))
  expect(kv.get(key)).toBeNull()
  kv.set(key, '{"selected":')
  expect(createTerminals(options).state.get().tabs).toHaveLength(0)
})

test('terminal close operations and stale callbacks are confined to the original profile', () => {
  holds(
    fc.property(
      fc.array(fc.constantFrom('alpha', 'beta', 'gamma'), { minLength: 1, maxLength: 20 }),
      fc.nat(),
      fc.nat(),
      fc.constantFrom('one' as const, 'others' as const, 'all' as const),
      fc.boolean(),
      (profiles, target, active, scope, hide) => {
        const deck = createTerminals()
        for (const profile of profiles) deck.create(profile, '/tmp')
        const old = deck.state.get().tabs
        const item = old[target % old.length]
        const selected = old[active % old.length]
        if (!selected || !item) throw new Error('empty deck')
        deck.select(selected)
        if (hide) deck.hide()
        deck.close(item, scope)
        const { tabs, current, visible } = deck.state.get()
        for (const tab of old) {
          if (tab.profile !== item.profile) expect(tabs).toContain(tab)
          else if (scope === 'all') expect(tabs).not.toContain(tab)
          else expect(tabs.includes(tab)).toBe(scope === 'one' ? tab !== item : tab === item)
        }
        if (tabs.includes(selected)) expect(current).toBe(selected)
        else if (tabs.some(tab => tab.profile === selected.profile))
          expect(current?.profile).toBe(selected.profile)
        else expect(current).toBeNull()
        expect(visible).toBe(!hide && current !== null)
        const stale = old.find(tab => !tabs.includes(tab))
        if (stale) {
          const state = deck.state.get()
          deck.select(stale)
          deck.close(stale, 'all')
          expect(deck.state.get()).toBe(state)
        }
      },
    ),
    500,
  )
})

test('closing the new terminal returns to its opener until another tab was selected', () => {
  const deck = createTerminals()
  deck.create('me', '/first')
  const first = deck.state.get().current
  if (!first) throw new Error('missing first tab')
  deck.create('me', '/other')
  deck.select(first)
  deck.create('me', '/last')
  const last = deck.state.get().current
  if (!last) throw new Error('missing last tab')
  deck.close(last)
  expect(deck.state.get().current).toBe(first)
  const other = deck.state.get().tabs[1]
  if (!other) throw new Error('missing neighbor')
  deck.create('me', '/again')
  const again = deck.state.get().current
  if (!again) throw new Error('missing new tab')
  deck.select(other)
  deck.select(again)
  deck.close(again)
  expect(deck.state.get().current).toBe(other)
})

test('folder changes only select an existing mounted shell with a matching profile and live cwd', () => {
  const deck = createTerminals()
  deck.create('other', '/repo/src')
  deck.create('me', '/repo')
  deck.create('me', '/repo/src')
  deck.create('me', 'C:\\Users\\Dev\\Repo')
  const [foreign, moved, dormant, last] = deck.state.get().tabs
  if (!foreign || !moved || !dormant || !last) throw new Error('missing tabs')
  let focus = 0
  for (const tab of [foreign, moved, last]) tab.focus = () => focus++
  moved.details.update(value => ({ ...value, cwd: '/repo/src' }))
  deck.hide()
  const before = deck.state.get()
  deck.follow('me', '/repo')
  deck.follow('me', '/repo/src/tools')
  deck.follow('me', '/Repo/src')
  deck.follow('me', '')
  expect(deck.state.get()).toBe(before)
  deck.follow('me', '/repo/src/')
  expect(deck.state.get().current).toBe(moved)
  expect(deck.state.get().visible).toBe(false)
  expect(deck.state.get().focusOnShow).toBe(false)
  expect(deck.state.get().tabs).toBe(before.tabs)
  deck.follow('me', 'c:/users/dev/repo/')
  expect(deck.state.get().current).toBe(last)
  delete moved.focus
  deck.follow('me', '/repo/src')
  expect(deck.state.get().current).toBe(last)
  deck.follow('other', '/repo/src')
  expect(deck.state.get().current).toBe(foreign)
  dormant.focus = moved.focus = () => focus++
  deck.select(dormant)
  const manual = deck.state.get()
  deck.follow('me', '/repo/src')
  expect(deck.state.get()).toBe(manual)
  expect(focus).toBe(0)
})
