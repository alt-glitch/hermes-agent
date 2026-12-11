/**
 * T10 send exactly once, T11 draft ownership (notes/bugclasses/desktop-tui-state.md).
 *
 * Several windows share storage. Their users type, send and clear drafts; storage change
 * notifications arrive late or never; windows crash with requests in flight and boot again;
 * the backend's replies are lost even when it acted. The backend dedupes on submission id.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'

import { insertText, outgoing, emptyDraft, type Draft } from '../../src/composer/draft'
import { createDrafts, parseSaved } from '../../src/composer/drafts'
import { createOutbox, type Outbox, type OutboxEntry, type SubmitOutcome } from '../../src/session/outbox'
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
  fc.record({ kind: fc.constant('enter' as const), w: fc.nat(2), key: fc.nat(1), text: fc.constantFrom('hi', 'ship it', 'hi') }),
  fc.record({ kind: fc.constant('reply' as const), pick: fc.nat(), lost: fc.boolean() }),
  fc.record({ kind: fc.constant('crash' as const), w: fc.nat(2) }),
  fc.record({ kind: fc.constant('boot' as const), w: fc.nat(2) })
)

describe('send exactly once', () => {
  test('every Enter ends as one admission or one restored draft, never both, never neither', async () => {
    await holds(
      fc.asyncProperty(fc.array(sendCommand, { maxLength: 30 }), fc.array(fc.boolean(), { minLength: 1, maxLength: 8 }), async (commands, refusals) => {
        const storage = sharedStorage()
        const decided = new Map<string, SubmitOutcome>()
        const admitted = new Map<string, number>()
        const inflight: { w: number; life: number; entry: OutboxEntry; resolve: (o: SubmitOutcome) => void; reject: (e: Error) => void }[] = []
        const life = windows.map(() => 0)
        const alive = windows.map(() => true)
        let minted = 0
        const decide = (entry: OutboxEntry): SubmitOutcome => {
          const known = decided.get(entry.submissionId)
          if (known !== undefined) return known
          const outcome: SubmitOutcome = refusals[decided.size % refusals.length] ? 'refused' : 'admitted'
          decided.set(entry.submissionId, outcome)
          if (outcome === 'admitted') admitted.set(entry.submissionId, (admitted.get(entry.submissionId) ?? 0) + 1)
          return outcome
        }
        const outboxFor = (w: number, deliverNow: boolean): Outbox => {
          const kv = storage.view(windows[w] ?? 'w0')
          const drafts = createDrafts(kv, windows[w] ?? 'w0')
          const born = life[w] ?? 0
          return createOutbox({
            kv,
            restore: entry => void drafts.restore(entry.draftKey, entry.submissionId, entry.draft),
            submit: entry =>
              deliverNow
                ? Promise.resolve(decide(entry))
                : new Promise<SubmitOutcome>((resolve, reject) => inflight.push({ w, life: born, entry, resolve, reject }))
          })
        }
        let outboxes = windows.map((_, w) => outboxFor(w, false))
        for (const c of commands) {
          if (c.kind === 'enter' && alive[c.w]) {
            const draftKey = keys[c.key] ?? 'chat-a'
            const draft = insertText(emptyDraft, 0, c.text)
            createDrafts(storage.view(windows[c.w] ?? 'w0'), windows[c.w] ?? 'w0').discard(draftKey)
            void outboxes[c.w]?.enter({ submissionId: `sub-${minted++}`, draftKey, target: draftKey, draft, enteredAt: minted })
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
          const restoredIn = keys.filter(key => parseSaved(storage.data.get(`hermes.desktop.draft.v1:${key}`) ?? null)?.restored.includes(submission))
          const wasAdmitted = admitted.get(submission) ?? 0
          expect(wasAdmitted <= 1).toBe(true)
          expect(wasAdmitted + restoredIn.length).toBe(1)
        }
      }),
      300
    )
  })
})

type DraftCommand =
  | { readonly kind: 'type'; readonly w: number; readonly key: number; readonly text: string }
  | { readonly kind: 'send'; readonly w: number; readonly key: number }
  | { readonly kind: 'notify'; readonly w: number; readonly drop: boolean }
  | { readonly kind: 'close'; readonly w: number; readonly key: number }

const draftCommand: fc.Arbitrary<DraftCommand> = fc.oneof(
  fc.record({ kind: fc.constant('type' as const), w: fc.nat(2), key: fc.nat(1), text: fc.constantFrom('h', 'ello', ' ') }),
  fc.record({ kind: fc.constant('send' as const), w: fc.nat(2), key: fc.nat(1) }),
  fc.record({ kind: fc.constant('notify' as const), w: fc.nat(2), drop: fc.boolean() }),
  fc.record({ kind: fc.constant('close' as const), w: fc.nat(2), key: fc.nat(1) })
)

describe('draft ownership', () => {
  test('each draft holds the last user action on it; a sent draft never comes back by itself', () => {
    holds(
      fc.property(fc.array(draftCommand, { maxLength: 40 }), commands => {
        const storage = sharedStorage()
        // What each window's composer shows: refreshed from storage only when notified.
        const shown = windows.map(() => new Map<string, Draft | null>())
        const views = windows.map(w => storage.view(w))
        const stores = windows.map((w, i) => createDrafts(views[i] ?? storage.view(w), w))
        windows.forEach((_, i) =>
          views[i]?.subscribe(changed => {
            for (const key of keys) if (changed.endsWith(`:${key}`)) shown[i]?.set(key, stores[i]?.read(key)?.draft ?? null)
          })
        )
        const last = new Map<string, string | null>()
        for (const c of commands) {
          const key = keys[c.key % keys.length] ?? 'chat-a'
          const store = stores[c.w]
          const screen = shown[c.w]
          if (store === undefined || screen === undefined) continue
          if (c.kind === 'type') {
            // The user types into what their window shows, however stale.
            const base = screen.get(key) ?? store.read(key)?.draft ?? emptyDraft
            const next = insertText(base ?? emptyDraft, outgoing(base ?? emptyDraft).text.length, c.text)
            store.write(key, next)
            screen.set(key, next)
            last.set(key, outgoing(next).text)
          } else if (c.kind === 'send') {
            store.discard(key)
            screen.set(key, null)
            last.set(key, null)
          } else if (c.kind === 'notify') {
            storage.deliver(windows[c.w] ?? 'w0', c.drop)
          }
          // 'close' writes nothing: a window only writes when its user acts.
          for (const k of keys) {
            const saved = stores[0]?.read(k)?.draft ?? null
            const text = saved === null ? null : outgoing(saved).text
            expect(text).toEqual(last.has(k) ? (last.get(k) ?? null) : null)
          }
        }
      }),
      500
    )
  })
})
