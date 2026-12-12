import { expect, test } from 'bun:test'
import { memoryKeyValue } from '../../core/kv'
import { createStore } from '../../core/store'
import { createLayout } from '../../panes/layout'
import { windowSize } from '../../panes/navigation'

test('the docked layout can be edited in a narrow window without changing its sheet', async () => {
  const kv = memoryKeyValue()
  const mode = createStore({ simple: false })
  const layout = createLayout(kv, mode)
  layout.viewport.set('compact')
  layout.dockedChats.set(false)
  layout.save('Hidden')
  layout.dockedChats.set(true)
  expect(layout.sheet.get()).toBe(false)
  layout.chats.set(true)
  const hidden = layout.templates.get().find(item => item.name === 'Hidden')
  if (!hidden) throw new Error('missing saved layout')
  layout.apply(hidden.arrangement)
  expect(layout.sheet.get()).toBe(true)
  expect(layout.dockedChats.get()).toBe(false)
  await Promise.resolve()
  expect(createLayout(kv, mode).snapshot().chats).toBe(false)
})

test('compact navigation follows Portal breakpoints without changing the docked layout', async () => {
  expect([320, 639, 640, 1023, 1024].map(windowSize)).toEqual([
    'compact',
    'compact',
    'medium',
    'medium',
    'wide',
  ])
  for (const docked of [false, true]) {
    const kv = memoryKeyValue()
    const look = createStore({ simple: false })
    const layout = createLayout(kv, look)
    layout.viewport.set('wide')
    layout.chats.set(docked)
    const snapshot = layout.snapshot()
    layout.viewport.set('medium')
    expect(layout.chats.get()).toBe(false)
    layout.chats.update(open => !open)
    expect(layout.chats.get()).toBe(true)
    layout.viewport.set('compact')
    expect(layout.chats.get()).toBe(false)
    layout.chats.set(true)
    await Promise.resolve()
    expect(layout.snapshot()).toEqual(snapshot)
    expect(createLayout(kv, look).snapshot()).toEqual(snapshot)
    layout.viewport.set('wide')
    layout.sheet.set(false)
    expect(layout.chats.get()).toBe(docked)
  }
})
