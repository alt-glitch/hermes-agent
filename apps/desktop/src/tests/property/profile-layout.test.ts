import { expect, test } from 'bun:test'
import { memoryKeyValue } from '../../core/kv'
import { createStore } from '../../core/store'
import { createLayout } from '../../panes/layout'
import { pair } from '../../panes/split'
import { exportLayout, importLayout } from '../../profiles/portable-layout'

const build = (simple = false) => createLayout(memoryKeyValue(), createStore({ simple }))
const workspace = { type: 'group', id: 'main', panes: ['workspace'], active: 'workspace' }

test('portable layout round-trips a live Portal arrangement without opening tabs', () => {
  const sender = build()
  sender.flipped.set(true)
  sender.chats.set(false)
  sender.side.set('review')
  sender.fileWidth.set(434)
  sender.chatWidth.set(294)
  sender.terminalHeight.set(56)
  sender.splits.set(pair('rows'))
  sender.status.set(false)
  const tree = exportLayout(sender, null)
  const receiver = build()
  importLayout(receiver, tree)
  expect(receiver.snapshot()).toEqual(sender.snapshot())
  const simple = build(true)
  importLayout(simple, tree)
  expect(simple.status.get()).toBe(false)
  expect(simple.side.get()).toBeNull()
})

test('legacy trees restore the flipped rail and active tool, without forwarding live panes or paths', () => {
  const receiver = build()
  const legacy = {
    type: 'split',
    id: 'root',
    orientation: 'row',
    weights: [2, 5, 3],
    children: [
      { type: 'group', id: 'tool', panes: ['files', 'review'], active: 'review' },
      { ...workspace, panes: ['workspace', 'preview-tile:/secret', 'session-tile:private'] },
      { type: 'group', id: 'rail', panes: ['sessions'], active: 'sessions' },
    ],
  }
  importLayout(receiver, legacy)
  expect(receiver.chats.get()).toBe(true)
  expect(receiver.flipped.get()).toBe(true)
  expect(receiver.side.get()).toBe('review')
  expect(JSON.stringify(exportLayout(build(), legacy))).not.toMatch(/secret|private/)
  expect(exportLayout(build(), workspace)).toEqual(workspace)
})

test('invalid profile geometry leaves the existing layout intact', () => {
  const receiver = build()
  receiver.side.set('files')
  const before = receiver.snapshot()
  importLayout(receiver, { ...workspace, portal: { ...before, chatWidth: -1, side: 'logs' } })
  importLayout(receiver, {
    type: 'split',
    id: 'root',
    orientation: 'row',
    weights: [0, 100],
    children: [workspace, workspace],
  })
  expect(receiver.snapshot()).toEqual(before)
})
