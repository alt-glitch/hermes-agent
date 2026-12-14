/**
 * Queue order (`INVENTORY.md` §4.8; main's `useQueue.ts` history: a106b4c "queue-edit picks keep
 * their position", the queue-mode race fixed in `submissionCore.ts` `markSubmitting`, where a second
 * Enter raced a first send and ran out of order).
 *
 * Inputs typed while a turn runs go out in the order typed, and an edit never reorders: whatever
 * the server drains between any two steps, the inputs run in typing order, each exactly once
 * (a deleted one at most once, when it had already started), an applied edit runs with its new
 * text, and an edit that came too late leaves the input as it ran.
 *
 * The server is a stand-in for the backend's FIFO (`turn.send` appends, `turn.unqueue` removes a
 * waiting input, the running turn takes the head). The code under test is the UI's own
 * `Outbox` and `editInPlace`. The broken variant (the edited row taken out and sent back to the
 * end, as main's canonical gateway path does) fails; the log is
 * `_refs/tmp/tui/broken/queue-edit-to-back.log`.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import type { BusyMode, QueuedInput, RequestId } from '@hermes/wire'
import { editInPlace, Outbox, type QueuePort } from '../../src/model/queue'

type Op =
  | { readonly op: 'type' }
  | { readonly op: 'edit'; readonly pick: number }
  | { readonly op: 'delete'; readonly pick: number }
  | { readonly op: 'drain' }
  | { readonly op: 'yield'; readonly ticks: number }

const opArb: fc.Arbitrary<Op> = fc.oneof(
  { weight: 3, arbitrary: fc.constant({ op: 'type' as const }) },
  { weight: 2, arbitrary: fc.record({ op: fc.constant('edit' as const), pick: fc.nat({ max: 6 }) }) },
  { weight: 1, arbitrary: fc.record({ op: fc.constant('delete' as const), pick: fc.nat({ max: 6 }) }) },
  { weight: 1, arbitrary: fc.constant({ op: 'drain' as const }) },
  { weight: 2, arbitrary: fc.record({ op: fc.constant('yield' as const), ticks: fc.nat({ max: 6 }) }) },
)

/** The backend's queue: FIFO, a send appends, an unqueue takes a waiting input out. */
class Server {
  inbox: QueuedInput[] = []
  ran: RequestId[] = []
  texts = new Map<RequestId, string>()

  constructor(private readonly drains: number[]) {}

  /** Before each call the running turn may have finished and the next ones started. */
  private maybeDrain(): void {
    const n = this.drains.shift() ?? 0
    for (let i = 0; i < n; i++) this.drain()
  }

  drain(): void {
    const head = this.inbox.shift()
    if (head !== undefined) this.ran.push(head.request)
  }

  port(): QueuePort {
    return {
      send: async (request: RequestId, text: string, mode: BusyMode) => {
        await Promise.resolve()
        this.maybeDrain()
        this.texts.set(request, text)
        this.inbox.push({ request, text, mode, attachments: [], held: false })
      },
      unqueue: async (request: RequestId) => {
        await Promise.resolve()
        this.maybeDrain()
        const at = this.inbox.findIndex(q => q.request === request)
        if (at < 0) return false
        this.inbox.splice(at, 1)
        return true
      },
    }
  }
}

async function ticks(n: number): Promise<void> {
  for (let i = 0; i < n; i++) await Promise.resolve()
}

describe('queue order', () => {
  test('inputs run in the order typed; an edit keeps its place; nothing runs twice', async () => {
    await fc.assert(
      fc.asyncProperty(
        fc.array(opArb, { maxLength: 30 }),
        fc.array(fc.nat({ max: 2 }), { maxLength: 60 }),
        async (ops, drains) => {
          const server = new Server(drains)
          const port = server.port()
          const outbox = new Outbox()
          let ids = 0
          const fresh = (): RequestId => `r${ids++}` as RequestId
          /** Each request's slot: its position in typing order (an edit's new request keeps it). */
          const slot = new Map<RequestId, number>()
          const expected = new Map<number, string>()
          const deleted = new Set<number>()
          const jobs: Promise<unknown>[] = []
          let typed = 0
          for (const op of ops) {
            if (op.op === 'type') {
              const n = typed++
              const request = fresh()
              slot.set(request, n)
              expected.set(n, `input ${n}`)
              jobs.push(outbox.run(() => port.send(request, `input ${n}`, 'queue')))
            } else if (op.op === 'edit') {
              jobs.push(
                outbox.run(async () => {
                  // The rows as known when the edit's turn comes (the app reads its view there).
                  const view = [...server.inbox]
                  const target = view[op.pick % Math.max(1, view.length)]
                  if (target === undefined) return
                  const n = slot.get(target.request) ?? -1
                  const text = `${expected.get(n) ?? ''} edited`
                  const at = view.indexOf(target)
                  const renamed = new Map(view.slice(at).map(row => [row.request, fresh()]))
                  for (const [old, next] of renamed) slot.set(next, slot.get(old) ?? -1)
                  const result = await editInPlace(
                    port,
                    target,
                    view.slice(at + 1),
                    text,
                    row => renamed.get(row.request) ?? row.request,
                  )
                  if (result.applied) expected.set(n, text)
                }),
              )
            } else if (op.op === 'delete') {
              // Ctrl+X goes straight to the server (it cannot reorder anything).
              const target = server.inbox[op.pick % Math.max(1, server.inbox.length)]
              if (target !== undefined) {
                const n = slot.get(target.request) ?? -1
                jobs.push(port.unqueue(target.request).then(removed => (removed ? deleted.add(n) : deleted)))
              }
            } else if (op.op === 'drain') server.drain()
            else await ticks(op.ticks)
          }
          await Promise.all(jobs)
          while (server.inbox.length > 0) server.drain()

          const order = server.ran.map(r => slot.get(r) ?? -1)
          // Typing order, each input once.
          for (let i = 1; i < order.length; i++) expect(order[i]).toBeGreaterThan(order[i - 1] ?? -1)
          for (let n = 0; n < typed; n++) {
            const runs = order.filter(s => s === n).length
            expect(runs).toBe(deleted.has(n) ? 0 : 1)
          }
          // An applied edit ran with its text.
          for (const request of server.ran) {
            const n = slot.get(request) ?? -1
            expect(server.texts.get(request)).toBe(expected.get(n))
          }
        },
      ),
      { numRuns: 400 },
    )
  })
})
