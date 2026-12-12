import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { createLayout, MAX_WIDTH, MIN_WIDTH, TERMINAL_HEIGHT } from '../../panes/layout'
import { memoryKeyValue } from '../../core/kv'
import { createStore } from '../../core/store'
import { holds } from './support/holds'

test('a saved layout is carried over once and never overwrites an existing Portal choice', async () => {
  const kv = memoryKeyValue()
  const legacy = 'hermes.desktop.layout.classic.v1'
  const original = JSON.stringify({
    flipped: true,
    chats: true,
    tabs: true,
    status: false,
    side: 'review',
    chatWidth: 268,
    fileWidth: 471,
    terminalHeight: 54,
  })
  kv.set(legacy, original)
  const look = createStore({ shell: 'portal' as const, simple: false })
  const layout = createLayout(kv, look)
  expect(layout.chatWidth.get()).toBe(268)
  expect(layout.fileWidth.get()).toBe(471)
  expect(layout.flipped.get()).toBe(true)
  expect(layout.side.get()).toBe('review')
  expect(layout.terminalHeight.get()).toBe(54)
  layout.save('Console')
  layout.reset()
  expect(layout.terminalHeight.get()).toBe(TERMINAL_HEIGHT.initial)
  await Promise.resolve()
  const restored = createLayout(kv, look)
  expect(restored.chatWidth.get()).toBe(340)
  expect(restored.side.get()).toBeNull()
  const saved = restored.templates.get()[0]
  if (!saved) throw new Error('missing template')
  restored.apply(saved.arrangement)
  expect(restored.terminalHeight.get()).toBe(54)
  expect(kv.get(legacy)).toBe(original)
})

test('a temporary pane in Simple never overrides the Advanced layout', async () => {
  await holds(
    fc.asyncProperty(
      fc.constantFrom('review' as const, 'browser' as const, 'logs' as const, 'files' as const),
      fc.integer({ min: MIN_WIDTH, max: MAX_WIDTH }),
      fc.integer({ min: MIN_WIDTH, max: MAX_WIDTH }),
      fc.integer({ min: TERMINAL_HEIGHT.min, max: TERMINAL_HEIGHT.max }),
      fc.boolean(),
      async (side, advancedWidth, simpleWidth, simpleHeight, status) => {
        const kv = memoryKeyValue()
        const look = createStore({ shell: 'portal' as const, simple: false })
        const layout = createLayout(kv, look)
        layout.terminalHeight.set(54)
        layout.fileWidth.set(advancedWidth)
        layout.side.set(side)
        layout.status.set(status)
        // Switch before the layout's microtask has flushed the last resize.
        look.set({ ...look.get(), simple: true })
        expect(layout.status.get()).toBe(false)
        expect(layout.side.get()).toBeNull()
        expect(layout.terminalHeight.get()).toBe(TERMINAL_HEIGHT.initial)
        layout.side.set('browser')
        layout.status.set(true)
        layout.fileWidth.set(simpleWidth)
        layout.terminalHeight.set(simpleHeight)
        look.set({ ...look.get(), simple: false })
        expect(layout.fileWidth.get()).toBe(advancedWidth)
        expect(layout.terminalHeight.get()).toBe(54)
        expect(layout.side.get()).toBe(side)
        expect(layout.status.get()).toBe(status)
        await Promise.resolve()
        const next = createLayout(kv, createStore({ ...look.get(), simple: true }))
        expect(next.fileWidth.get()).toBe(simpleWidth)
        expect(next.terminalHeight.get()).toBe(simpleHeight)
        expect(next.status.get()).toBe(false)
        expect(next.side.get()).toBeNull()
      },
    ),
    500,
  )
})
