import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { createTerminals } from '../../workspace/terminals'
import { holds } from './support/holds'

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

test('closing the new terminal returns to the tab that opened it', () => {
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
})
