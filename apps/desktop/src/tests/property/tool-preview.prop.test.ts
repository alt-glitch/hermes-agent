/**
 * A page sends a long tool output as a preview (a `ToolOutputCut` part beside it); the live turn's
 * `message.committed` and a Show all read (`sessions.message`) send it whole. Delivered in any order,
 * any number of times, the thread shows the row whole from the first whole delivery on and never
 * takes it back to the preview (main keeps the full output it holds through a later page's preview,
 * eb71d3299b), shows the preview with its length until then, and shows the row once.
 */

import { describe, expect, test } from 'bun:test'
import {
  parseId,
  type Message,
  type MessageId,
  type MessagePage,
  type SessionId,
  type ToolCallId,
} from '@hermes/wire'
import fc from 'fast-check'

import { emptyTranscript, receive, receivePage, receiveWhole } from '../../transcript/reduce'
import type { Row, Transcript } from '../../transcript/types'
import { thread } from '../../transcript/view'
import { holds } from './support/holds'

const session = 's1' as SessionId
const epoch = parseId('Epoch', 'e1')
if (epoch === null) throw new Error('epoch')
const call = 'call-1' as ToolCallId
const WHOLE = 'line\n'.repeat(1000)
const PREVIEW = WHOLE.slice(0, 2048)

const user: Message = {
  id: 'u1' as MessageId,
  role: 'user',
  parts: [{ kind: 'text', text: 'count' }],
  created_at: 1,
  display_kind: null,
  widget: null,
}
const assistant: Message = {
  id: 'a1' as MessageId,
  role: 'assistant',
  parts: [{ kind: 'tool_call', call, name: 'terminal', arguments: '{}' }],
  created_at: 2,
  display_kind: null,
  widget: null,
}
const result = (whole: boolean): Message => ({
  id: 't1' as MessageId,
  role: 'tool',
  parts: [
    {
      kind: 'tool_result',
      call,
      name: 'terminal',
      content: whole ? WHOLE : PREVIEW,
      is_error: false,
      end: 'succeeded',
      edits: [],
      ending: null,
    },
    ...(whole ? [] : [{ kind: 'output_cut' as const, call, chars: WHOLE.length, bytes: WHOLE.length }]),
  ],
  created_at: 3,
  display_kind: null,
  widget: null,
})

type Step = 'page' | 'committed' | 'read'

const deliver = (t: Transcript, step: Step, seq: number): Transcript => {
  switch (step) {
    case 'page': {
      const page: MessagePage = { messages: [user, assistant, result(false)], more: false }
      return receivePage(t, { before: null, generation: t.generation }, page)
    }
    case 'committed':
      return receive(t, {
        session,
        epoch,
        seq,
        event: { kind: 'message.committed', message: result(true), turn: null },
      })
    case 'read':
      return receiveWhole(t, result(true))
  }
}

const tools = (rows: readonly Row[]) =>
  rows.flatMap(row => (row.kind === 'assistant' ? row.tools : [])).filter(tool => tool.call === call)

describe('tool output previews', () => {
  test('whole from the first whole delivery on, the preview with its length before, one row', () => {
    holds(
      fc.property(fc.array(fc.constantFrom<Step>('page', 'committed', 'read'), { maxLength: 8 }), steps => {
        let t = emptyTranscript(session)
        let whole = false
        let paged = false
        steps.forEach((step, n) => {
          t = deliver(t, step, n + 1)
          // A read only answers for a row the window holds (Show all is drawn on a held row).
          whole ||= step === 'committed' || (step === 'read' && (paged || whole))
          paged ||= step === 'page'
          if (!paged) return
          const shown = tools(thread(t))
          expect(shown).toHaveLength(1)
          const [tool] = shown
          if (whole) {
            expect(tool?.result).toBe(WHOLE)
            expect(tool?.cut).toBeNull()
          } else {
            expect(tool?.result).toBe(PREVIEW)
            expect(tool?.cut).toEqual({
              chars: WHOLE.length,
              bytes: WHOLE.length,
              message: 't1' as MessageId,
            })
          }
        })
      }),
      300,
    )
  })
})
