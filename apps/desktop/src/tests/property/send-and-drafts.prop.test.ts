/**
 * T10 send exactly once, T11 draft ownership (notes/bugclasses/desktop-tui-state.md).
 *
 * Several windows share storage. Their users type, send and clear drafts; storage change
 * notifications arrive late or never; windows crash with requests in flight and boot again;
 * the backend's replies are lost even when it acted. The backend dedupes on submission id.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'

import { emptyDraft, insertText, outgoing } from '../../composer/draft'
import {
  createDrafts,
  createDraftSlot,
  draftStorageKey,
  parseSaved,
  type DraftSlot,
} from '../../composer/drafts'
import { createOutbox, type Outbox, type OutboxEntry, type SubmitOutcome } from '../../session/outbox'
import { holds } from './support/holds'
import { sharedStorage } from './support/shared-storage'

const windows = ['w0', 'w1', 'w2'] as const
const keys = ['chat-a', 'chat-b'] as const

const flush = async (): Promise<void> => {
  for (let i = 0; i < 6; i++) await Promise.resolve()
}

type SendCommand =
  | { readonly kind: 'enter'; readonly w: number; readonly key: number; readonly text: string }
  | { readonly kind: 'reply'; readonly pick: number; readonly lost: boolean }
  | { readonly kind: 'crash'; readonly w: number }
  | { readonly kind: 'boot'; readonly w: number }

const sendCommand: fc.Arbitrary<SendCommand> = fc.oneof(
  fc.record({
    kind: fc.constant('enter' as const),
    w: fc.nat(2),
    key: fc.nat(1),
    text: fc.constantFrom('hi', 'ship it', 'hi'),
  }),
  fc.record({ kind: fc.constant('reply' as const), pick: fc.nat(), lost: fc.boolean() }),
  fc.record({ kind: fc.constant('crash' as const), w: fc.nat(2) }),
  fc.record({ kind: fc.constant('boot' as const), w: fc.nat(2) }),
)

describe('send exactly once', () => {
  test('every Enter ends as one admission or one restored draft, never both, never neither', async () => {
    await holds(
      fc.asyncProperty(
        fc.array(sendCommand, { maxLength: 30 }),
        fc.array(fc.boolean(), { minLength: 1, maxLength: 8 }),
        async (commands, refusals) => {
          const storage = sharedStorage()
          const decided = new Map<string, SubmitOutcome>()
          const admitted = new Map<string, number>()
          const inflight: {
            w: number
            life: number
            entry: OutboxEntry
            resolve: (o: SubmitOutcome) => void
            reject: (e: Error) => void
          }[] = []
          const life = windows.map(() => 0)
          const alive = windows.map(() => true)
          let minted = 0
          const decide = (entry: OutboxEntry): SubmitOutcome => {
            const known = decided.get(entry.submissionId)
            if (known !== undefined) return known
            const outcome: SubmitOutcome = refusals[decided.size % refusals.length] ? 'refused' : 'admitted'
            decided.set(entry.submissionId, outcome)
            if (outcome === 'admitted')
              admitted.set(entry.submissionId, (admitted.get(entry.submissionId) ?? 0) + 1)
            return outcome
          }
          const outboxFor = (w: number, deliverNow: boolean): Outbox => {
            const kv = storage.view(windows[w] ?? 'w0')
            const drafts = createDrafts(kv)
            const born = life[w] ?? 0
            return createOutbox({
              kv,
              restore: entry => void drafts.restore(entry.draftKey, entry.submissionId, entry.draft),
              submit: entry =>
                deliverNow
                  ? Promise.resolve(decide(entry))
                  : new Promise<SubmitOutcome>((resolve, reject) =>
                      inflight.push({ w, life: born, entry, resolve, reject }),
                    ),
            })
          }
          let outboxes = windows.map((_, w) => outboxFor(w, false))
          for (const c of commands) {
            if (c.kind === 'enter' && alive[c.w]) {
              const draftKey = keys[c.key] ?? 'chat-a'
              const draft = insertText(emptyDraft, 0, c.text)
              createDrafts(storage.view(windows[c.w] ?? 'w0')).discard(draftKey)
              void outboxes[c.w]?.enter({
                submissionId: `sub-${minted++}`,
                draftKey,
                target: draftKey,
                draft,
                enteredAt: minted,
              })
            } else if (c.kind === 'reply' && inflight.length > 0) {
              const [request] = inflight.splice(c.pick % inflight.length, 1)
              if (request === undefined) continue
              const outcome = decide(request.entry)
              // A crashed window never hears back, whatever the backend did.
              if (request.life !== life[request.w]) continue
              if (c.lost) request.reject(new Error('connection lost'))
              else request.resolve(outcome)
            } else if (c.kind === 'crash') {
              alive[c.w] = false
              life[c.w] = (life[c.w] ?? 0) + 1
            } else if (c.kind === 'boot' && !alive[c.w]) {
              alive[c.w] = true
              outboxes[c.w] = outboxFor(c.w, false)
              void outboxes[c.w]?.resume()
            }
            await flush()
          }
          // Quiescence: every window boots with a reliable link and drains the journal.
          outboxes = windows.map((_, w) => outboxFor(w, true))
          for (const outbox of outboxes) await outbox.resume()
          await flush()
          expect(outboxes[0]?.pending()).toEqual([])
          for (let id = 0; id < minted; id++) {
            const submission = `sub-${id}`
            // How many times its text was put back into a draft, across every key.
            const restored = keys
              .flatMap(key => parseSaved(storage.data.get(draftStorageKey(key)) ?? null)?.restored ?? [])
              .filter(s => s === submission).length
            const wasAdmitted = admitted.get(submission) ?? 0
            expect(wasAdmitted <= 1).toBe(true)
            expect(wasAdmitted + restored).toBe(1)
          }
        },
      ),
      300,
    )
  })
})

describe('send exactly once, fixed cases', () => {
  test('two windows resume the same journaled entry and both hear it was refused: its text comes back once', async () => {
    const storage = sharedStorage()
    const entry: OutboxEntry = {
      submissionId: 'sub-0',
      draftKey: 'chat-a',
      target: 'chat-a',
      draft: insertText(emptyDraft, 0, 'hi'),
      enteredAt: 1,
    }
    // The window that pressed Enter crashed before any reply.
    void createOutbox({
      kv: storage.view('w0'),
      restore: () => undefined,
      submit: () => new Promise<SubmitOutcome>(() => undefined),
    }).enter(entry)
    const boot = (w: string): Promise<void> => {
      const kv = storage.view(w)
      const drafts = createDrafts(kv)
      return createOutbox({
        kv,
        restore: e => drafts.restore(e.draftKey, e.submissionId, e.draft),
        submit: () => Promise.resolve('refused'),
      }).resume()
    }
    await Promise.all([boot('w1'), boot('w2')])
    const saved = parseSaved(storage.data.get(draftStorageKey('chat-a')) ?? null)
    expect(saved?.draft === null || saved?.draft === undefined ? null : outgoing(saved.draft).text).toBe('hi')
    expect(saved?.restored).toEqual(['sub-0'])
  })
})

type DraftCommand =
  | { readonly kind: 'type'; readonly w: number; readonly text: string }
  | { readonly kind: 'send'; readonly w: number }
  | { readonly kind: 'notify'; readonly w: number; readonly drop: boolean }
  | { readonly kind: 'open'; readonly w: number; readonly key: number }
  | { readonly kind: 'close'; readonly w: number }
  | { readonly kind: 'rehome'; readonly w: number }

const draftKeys = ['new-1', 'new-2', 'chat-a', 'chat-b'] as const

const draftCommand: fc.Arbitrary<DraftCommand> = fc.oneof(
  fc.record({ kind: fc.constant('type' as const), w: fc.nat(2), text: fc.constantFrom('h', 'ello', ' ') }),
  fc.record({ kind: fc.constant('send' as const), w: fc.nat(2) }),
  fc.record({ kind: fc.constant('notify' as const), w: fc.nat(2), drop: fc.boolean() }),
  fc.record({ kind: fc.constant('open' as const), w: fc.nat(2), key: fc.nat(3) }),
  fc.record({ kind: fc.constant('close' as const), w: fc.nat(2) }),
  fc.record({ kind: fc.constant('rehome' as const), w: fc.nat(2) }),
)

describe('draft ownership', () => {
  test('each draft key holds the last user action on it; a sent draft never comes back by itself', () => {
    holds(
      fc.property(fc.array(draftCommand, { maxLength: 40 }), commands => {
        const storage = sharedStorage()
        // Each window shows at most one composer; a closed window's slot is gone.
        const slots: (DraftSlot | null)[] = windows.map(() => null)
        const slotFor = (w: number): DraftSlot | null => slots[w] ?? null
        // The text of the last user action on each key; absent means never touched.
        const last = new Map<string, string | null>()
        const homes = new Map<string, string>([
          ['new-1', 'chat-a'],
          ['new-2', 'chat-b'],
        ])
        for (const c of commands) {
          const slot = slotFor(c.w)
          const window = windows[c.w] ?? 'w0'
          if (c.kind === 'open') {
            slot?.close()
            slots[c.w] = createDraftSlot(createDrafts(storage.view(window)), draftKeys[c.key] ?? 'new-1')
          } else if (c.kind === 'close') {
            slot?.close()
            slots[c.w] = null
          } else if (c.kind === 'notify') {
            storage.deliver(window, c.drop)
          } else if (slot === null) {
            continue
          } else if (c.kind === 'type') {
            // The user types into what their window shows, however stale.
            const next = insertText(slot.shown(), outgoing(slot.shown()).text.length, c.text)
            slot.edit(next)
            last.set(slot.key(), outgoing(next).text)
          } else if (c.kind === 'send') {
            slot.send()
            if (last.has(slot.key())) last.set(slot.key(), null)
          } else if (c.kind === 'rehome') {
            const to = homes.get(slot.key())
            if (to === undefined) continue
            const from = slot.key()
            const moving = last.get(from) ?? null
            if (moving !== null && (last.get(to) ?? null) === null) last.set(to, moving)
            if (moving !== null) last.set(from, null)
            slot.rehome(to)
          }
          for (const key of draftKeys) {
            const saved = parseSaved(storage.data.get(draftStorageKey(key)) ?? null)?.draft ?? null
            expect(saved === null ? null : outgoing(saved).text).toEqual(last.get(key) ?? null)
          }
        }
      }),
      500,
    )
  })

  test('counterexample draft_cx.ts: a frozen window that saved "hello" closes after another window sent it', () => {
    const storage = sharedStorage()
    const a = createDraftSlot(createDrafts(storage.view('w0')), 'chat1')
    const b = createDraftSlot(createDrafts(storage.view('w1')), 'chat1')
    a.edit(insertText(emptyDraft, 0, 'hello'))
    storage.deliver('w1', false)
    expect(outgoing(b.shown()).text).toBe('hello')
    b.send()
    // A is frozen: it never hears of the send, then thaws and closes.
    a.close()
    expect(parseSaved(storage.data.get(draftStorageKey('chat1')) ?? null)?.draft ?? null).toBeNull()
  })
})
