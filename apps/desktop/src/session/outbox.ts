/**
 * Sending a prompt exactly once (T10). The submission id is minted at Enter and the entry is
 * journaled in storage before anything else happens, so a closed window, a reload or a
 * second window resumes the same submission; the backend dedupes on the id. A refusal
 * restores the text to the draft, once per submission. An entry leaves the journal only
 * when the backend has answered admitted or refused.
 */

import type { KeyValue } from '../core/kv'
import type { Draft } from '../composer/draft'
import { parseDraft } from '../composer/drafts'

const PREFIX = 'hermes.desktop.outbox.v1:'

export interface OutboxEntry {
  readonly submissionId: string
  /** The draft key the text came from (where a refusal puts it back). */
  readonly draftKey: string
  /** The session key it goes to (`refKey`), or the draft key for a chat not yet created. */
  readonly target: string
  readonly draft: Draft
  readonly enteredAt: number
}

export type SubmitOutcome = 'admitted' | 'refused'

export interface OutboxDeps {
  readonly kv: KeyValue
  /** Idempotent per submission id on the backend. Throws when the outcome is unknown. */
  readonly submit: (entry: OutboxEntry) => Promise<SubmitOutcome>
  readonly restore: (entry: OutboxEntry) => void
}

export interface Outbox {
  /** Journal and send. Returns once the backend answered or the attempt failed. */
  enter(entry: OutboxEntry): Promise<SubmitOutcome | 'unknown'>
  /** Send every journaled entry again (boot, reconnect). */
  resume(): Promise<void>
  pending(): OutboxEntry[]
}

const parseEntry = (raw: string | null): OutboxEntry | null => {
  if (raw === null) return null
  let value: unknown
  try {
    value = JSON.parse(raw)
  } catch {
    return null
  }
  if (typeof value !== 'object' || value === null) return null
  const { submissionId, draftKey, target, draft, enteredAt } = value as Record<string, unknown>
  const parsed = parseDraft((draft as { segments?: unknown } | null)?.segments)
  if (typeof submissionId !== 'string' || typeof draftKey !== 'string' || typeof target !== 'string')
    return null
  if (typeof enteredAt !== 'number' || parsed === null) return null
  return { submissionId, draftKey, target, draft: parsed, enteredAt }
}

export const createOutbox = ({ kv, submit, restore }: OutboxDeps): Outbox => {
  const send = async (entry: OutboxEntry): Promise<SubmitOutcome | 'unknown'> => {
    let outcome: SubmitOutcome
    try {
      outcome = await submit(entry)
    } catch {
      return 'unknown'
    }
    // Another window may have settled it meanwhile; settling twice is harmless either way.
    if (outcome === 'refused') restore(entry)
    kv.remove(PREFIX + entry.submissionId)
    return outcome
  }
  const pending = (): OutboxEntry[] =>
    kv
      .keys(PREFIX)
      .map(key => parseEntry(kv.get(key)))
      .filter((entry): entry is OutboxEntry => entry !== null)
      .toSorted((a, b) => a.enteredAt - b.enteredAt)
  return {
    enter: entry => {
      kv.set(PREFIX + entry.submissionId, JSON.stringify(entry))
      return send(entry)
    },
    resume: async () => {
      // One at a time, oldest first: prompts reach the backend in the order they were entered.
      // oxlint-disable-next-line no-await-in-loop
      for (const entry of pending()) await send(entry)
    },
    pending,
  }
}
