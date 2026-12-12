import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { createLayout, MAX_WIDTH, MIN_WIDTH, TERMINAL_HEIGHT } from '../../panes/layout'
import { memoryKeyValue } from '../../core/kv'
import { createStore } from '../../core/store'
import { holds } from './support/holds'

test('terminal size belongs to the active layout without starting a terminal on restore', async () => {
  const kv = memoryKeyValue()
  const look = createStore({ shell: 'classic' as 'classic' | 'portal', simple: false })
  const layout = createLayout(kv, look)
  layout.terminalHeight.set(54)
  layout.save('Console')
  look.set({ shell: 'portal', simple: false })
  expect(layout.terminalHeight.get()).toBe(TERMINAL_HEIGHT.initial)
  look.set({ shell: 'classic', simple: true })
  layout.terminalHeight.set(23)
  look.set({ shell: 'classic', simple: false })
  expect(layout.terminalHeight.get()).toBe(54)
  layout.reset()
  expect(layout.terminalHeight.get()).toBe(TERMINAL_HEIGHT.initial)
  await Promise.resolve()
  const restored = createLayout(kv, look)
  const saved = restored.templates.get()[0]
  if (!saved) throw new Error('missing template')
  restored.apply(saved.arrangement)
  expect(restored.terminalHeight.get()).toBe(54)
  look.set({ shell: 'classic', simple: true })
  expect(restored.terminalHeight.get()).toBe(23)
})

test('a temporary pane in Simple never overrides the Advanced layout of either shell', async () => {
  await holds(
    fc.asyncProperty(
      fc.constantFrom('classic' as const, 'portal' as const),
      fc.constantFrom('review' as const, 'browser' as const, 'logs' as const, 'files' as const),
      fc.integer({ min: MIN_WIDTH, max: MAX_WIDTH }),
      fc.integer({ min: MIN_WIDTH, max: MAX_WIDTH }),
      fc.boolean(),
      async (shell, side, advancedWidth, simpleWidth, status) => {
        const kv = memoryKeyValue()
        const look = createStore({ shell, simple: false })
        const layout = createLayout(kv, look)
        layout.fileWidth.set(advancedWidth)
        layout.side.set(side)
        layout.status.set(status)
        // Switch before the layout's microtask has flushed the last resize.
        look.set({ shell, simple: true })
        expect(layout.status.get()).toBe(false)
        expect(layout.side.get()).toBeNull()
        layout.side.set('browser')
        layout.status.set(true)
        layout.fileWidth.set(simpleWidth)
        look.set({ shell: shell === 'classic' ? 'portal' : 'classic', simple: true })
        layout.fileWidth.set(333)
        look.set({ shell, simple: false })
        expect(layout.fileWidth.get()).toBe(advancedWidth)
        expect(layout.side.get()).toBe(side)
        expect(layout.status.get()).toBe(status)
        await Promise.resolve()
        const next = createLayout(kv, createStore({ shell, simple: true }))
        expect(next.fileWidth.get()).toBe(simpleWidth)
        expect(next.status.get()).toBe(false)
        expect(next.side.get()).toBeNull()
      },
    ),
    500,
  )
})
