import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { canSubmit, initialDraft, quickDraft } from '../../windows/quick-draft'

test('Quick Entry: confirmed sends clear once, refusals keep a retryable draft and unknown results cannot duplicate', () => {
  fc.assert(
    fc.property(fc.string(), fc.string(), fc.string(), (text, target, correlationId) => {
      const draft = { ...initialDraft, text: 'send ' + text, target }
      const pending = quickDraft(draft, { type: 'send' })
      expect(canSubmit(draft)).toBe(true)
      expect(canSubmit(pending)).toBe(false)
      expect(quickDraft(pending, { type: 'edit', text: 'new' })).toBe(pending)
      expect(quickDraft(pending, { type: 'target', target: 'current' })).toBe(pending)
      expect(quickDraft(pending, { type: 'ack', result: { ok: true } })).toEqual(initialDraft)
      const refused = { ok: false, code: 'failed', message: 'No', retryable: true } as const
      const retry = quickDraft(pending, { type: 'ack', result: refused })
      expect(canSubmit(retry)).toBe(true)
      expect(quickDraft(retry, { type: 'send' })).toEqual(pending)
      const unknown = quickDraft(pending, {
        type: 'ack',
        result: { ...refused, retryable: false, code: 'timeout', correlationId },
      })
      expect(canSubmit(unknown)).toBe(false)
      expect(quickDraft(unknown, { type: 'send' })).toBe(unknown)
      const success = { type: 'late', correlationId, result: { ok: true } } as const
      expect(quickDraft(unknown, success)).toBe(initialDraft)
      expect(quickDraft(unknown, { ...success, result: refused })).toEqual(retry)
      expect(quickDraft(unknown, { ...success, correlationId: correlationId + '2' })).toBe(unknown)
      const edited = quickDraft(unknown, { type: 'edit', text: text + ' revised' })
      expect(quickDraft(edited, success)).toBe(edited)
      expect(quickDraft(quickDraft(edited, { type: 'send' }), success).sending).toBe(true)
    }),
    { numRuns: 500 },
  )
})

test('Quick Entry: brought back by the chord, a settled draft starts fresh; an undelivered one stays', () => {
  fc.assert(
    fc.property(fc.string(), fc.string(), fc.string(), (text, target, correlationId) => {
      const draft = { ...initialDraft, text: 'send ' + text, target }
      // Typed and left, or refused with a known outcome: a fresh capture aimed at the current chat.
      expect(quickDraft(draft, { type: 'shown' })).toEqual(initialDraft)
      const pending = quickDraft(draft, { type: 'send' })
      const refused = { ok: false, code: 'failed', message: 'No', retryable: true } as const
      expect(quickDraft(quickDraft(pending, { type: 'ack', result: refused }), { type: 'shown' })).toEqual(
        initialDraft,
      )
      // Still being delivered, or delivered with no answer yet: the text and its correlation stay.
      expect(quickDraft(pending, { type: 'shown' })).toBe(pending)
      const unknown = quickDraft(pending, {
        type: 'ack',
        result: { ...refused, retryable: false, code: 'timeout', correlationId },
      })
      expect(quickDraft(unknown, { type: 'shown' })).toBe(unknown)
    }),
    { numRuns: 300 },
  )
})
