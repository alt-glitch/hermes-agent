import { expect, test } from 'bun:test'
import { parseId } from '@hermes/wire'
import { project } from '../../conversation/project'
import type { AssistantRow, Row, ToolState, ToolView } from '../../transcript/types'

const edit = (key: string, path: string, host_path = true, status: ToolState = 'done'): ToolView => {
  const call = parseId('ToolCallId', 'repeated')
  if (!call) throw new Error('tool call id')
  return {
    key,
    call,
    name: 'patch',
    arguments: '{}',
    result: '',
    cut: null,
    status,
    end: null,
    progress: '',
    edits: [{ path, host_path, added: 1, removed: 2 }],
  }
}
const summary = (rows: readonly Row[], running = false) =>
  project(rows, {
    turn: null,
    request: null,
    running,
    phase: null,
    stopping: false,
    startedAt: null,
  }).flatMap(block => (block.kind === 'response' && block.edits ? [block.edits] : []))

test('only the latest settled response has a summary, grouped by filesystem and path across notices', () => {
  const id = parseId('MessageId', 'prompt')
  if (!id) throw new Error('message id')
  const work: AssistantRow = {
    kind: 'assistant',
    key: 'work',
    reasoning: '',
    text: '',
    state: 'stored',
    at: null,
    tools: [edit('1', 'x'), edit('2', 'y'), edit('3', 'x', false), edit('4', 'bad', true, 'error')],
  }
  const reply: Row[] = [
    work,
    { kind: 'notice', key: 'notice', level: 'info', origin: 'server', text: 'Saved', command: null },
    {
      ...work,
      key: 'answer',
      text: 'Updated',
      tools: [edit('5', 'x'), edit('6', 'cancel', true, 'cancelled')],
    },
  ]
  expect(summary(reply)).toEqual([
    [
      { path: 'x', host_path: true, added: 2, removed: 4 },
      { path: 'y', host_path: true, added: 1, removed: 2 },
      { path: 'x', host_path: false, added: 1, removed: 2 },
    ],
  ])
  expect(summary(reply, true)).toEqual([])
  expect(summary([...reply, { kind: 'gap', key: 'gap', before: id }])).toEqual([])
  const next: Row[] = [
    ...reply,
    { kind: 'user', id, key: id, at: null, pending: true, text: 'More?', attachments: [] },
  ]
  expect(summary(next)).toEqual([])
  expect(summary([...next, { ...work, key: 'next', tools: [] }])).toEqual([])
})
