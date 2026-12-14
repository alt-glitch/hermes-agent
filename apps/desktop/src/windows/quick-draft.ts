import type { QuickEntryResult } from '@hermes/desktop-ipc'

interface Draft {
  readonly text: string
  readonly target: string
  readonly sending: boolean
  readonly problem: Extract<QuickEntryResult, { ok: false }> | null
}

export const initialDraft: Draft = { text: '', target: 'current', sending: false, problem: null }

type Change =
  | { readonly type: 'edit'; readonly text: string }
  | { readonly type: 'target'; readonly target: string }
  | { readonly type: 'send' }
  | { readonly type: 'ack'; readonly result: QuickEntryResult }
  | { readonly type: 'late'; readonly correlationId: string; readonly result: QuickEntryResult }
  /** The chord brought the window back. */
  | { readonly type: 'shown' }

export const canSubmit = (draft: Draft) =>
  !draft.sending && draft.text.trim() !== '' && draft.problem?.retryable !== false

export const quickDraft = (draft: Draft, change: Change): Draft => {
  switch (change.type) {
    case 'edit':
      return draft.sending ? draft : { ...draft, text: change.text, problem: null }
    case 'target':
      return draft.sending ? draft : { ...draft, target: change.target, problem: null }
    case 'send':
      return canSubmit(draft) ? { ...draft, sending: true, problem: null } : draft
    case 'ack':
    case 'late':
      // A reply to an earlier prompt cannot erase a newer draft, even if its text matches.
      if (change.type === 'ack' ? !draft.sending : draft.problem?.correlationId !== change.correlationId)
        return draft
      return change.result.ok ? initialDraft : { ...draft, sending: false, problem: change.result }
    case 'shown':
      // A fresh capture, as `main` (store/quick-entry.ts 'shown'), except while a prompt is still being
      // delivered or its outcome is unknown: that text stays, with its correlation, until it settles.
      if (draft.sending || draft.problem?.correlationId !== undefined) return draft
      return initialDraft
  }
}
