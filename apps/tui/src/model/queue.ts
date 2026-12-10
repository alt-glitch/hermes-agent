/**
 * Inputs typed while a turn runs (`INVENTORY.md` §4.8). The server holds the queue (`turn.send`
 * with a busy mode admits the input at once, durably; `queue.changed` says what waits); this
 * client adds the inputs it could not confirm (`[unconfirmed · Alt+K retry]`), which come first,
 * as in main. A row is named by its request id, never by its position or text, so a drain between
 * two keys cannot make an edit or a delete land on the wrong row.
 *
 * Order is the invariant: inputs run in the order typed. Sends go out one at a time through an
 * `Outbox`; an edit takes the rows from the edited one to the end out of the server's queue (last
 * first) and sends them back in order, so the edited row keeps its place whatever drains meanwhile.
 */

import type { BusyMode, QueuedInput, RequestId } from '@hermes/wire'

/** An input this client sent and the server has not confirmed. */
export interface Unconfirmed {
  readonly request: RequestId
  readonly text: string
}

/** One row of the strip. */
export interface QueueRow {
  readonly request: RequestId
  readonly text: string
  readonly server: boolean
}

export const UNCONFIRMED_PREFIX = '[unconfirmed · Alt+K retry] '

export class InputQueue {
  server: readonly QueuedInput[] = []
  unconfirmed: Unconfirmed[] = []
  /** The row being edited in the composer. */
  editing: RequestId | null = null

  rows(): QueueRow[] {
    return [
      ...this.unconfirmed.map(u => ({ request: u.request, text: u.text, server: false })),
      ...this.server.map(q => ({ request: q.request, text: q.text, server: true })),
    ]
  }

  /** What the strip shows for each row. */
  shown(): string[] {
    return this.rows().map(r => (r.server ? r.text : `${UNCONFIRMED_PREFIX}${r.text}`))
  }

  editIndex(): number | null {
    if (this.editing === null) return null
    const at = this.rows().findIndex(r => r.request === this.editing)
    return at < 0 ? null : at
  }

  /**
   * Up (`+1`) and Down (`-1`) walk the rows from the current one, wrapping; the first Up selects
   * the first row, the first Down the last (main's `cycleQueue`). Null when there is no row.
   */
  cycle(direction: 1 | -1): QueueRow | null {
    const rows = this.rows()
    if (rows.length === 0) return null
    const current = this.editIndex()
    const index =
      current === null
        ? direction > 0
          ? 0
          : rows.length - 1
        : (current + direction + rows.length) % rows.length
    const row = rows[index] ?? null
    this.editing = row?.request ?? null
    return row
  }

  unconfirm(input: Unconfirmed): void {
    if (!this.unconfirmed.some(u => u.request === input.request)) this.unconfirmed.push(input)
  }

  confirm(request: RequestId): void {
    this.unconfirmed = this.unconfirmed.filter(u => u.request !== request)
  }
}

/** Main shows three rows of the strip, scrolled to keep the edited one in view. */
export const QUEUE_WINDOW = 3

export function queueWindow(
  length: number,
  editing: number | null,
): { start: number; end: number; lead: boolean; tail: boolean } {
  const start = editing === null ? 0 : Math.max(0, Math.min(editing - 1, Math.max(0, length - QUEUE_WINDOW)))
  const end = Math.min(length, start + QUEUE_WINDOW)
  return { start, end, lead: start > 0, tail: end < length }
}

/** Runs async jobs one after another in the order they were given, whatever each one's outcome. */
export class Outbox {
  private tail: Promise<unknown> = Promise.resolve()

  run<T>(job: () => Promise<T>): Promise<T> {
    const next = this.tail.then(job, job)
    this.tail = next.catch(() => undefined)
    return next
  }
}

/** The two verbs of the server's queue an edit needs. */
export interface QueuePort {
  send(request: RequestId, text: string, mode: BusyMode): Promise<void>
  /** True when the input was still waiting and is now gone; false when it already started. */
  unqueue(request: RequestId): Promise<boolean>
}

export interface Edited {
  /** False when the edited input had already started: the edit was not applied anywhere. */
  readonly applied: boolean
  /** Rows (the target among them when not applied) that had started and were left as they ran. */
  readonly started: readonly QueuedInput[]
}

/**
 * Replace queued input `target` by `text`, keeping its place. `after` are the inputs queued
 * behind it, in order. Each input sent again goes under `renamed(row)`: a request id names one
 * admission, so re-admitted text needs a new one (the caller journals them first).
 */
export async function editInPlace(
  port: QueuePort,
  target: QueuedInput,
  after: readonly QueuedInput[],
  text: string,
  renamed: (row: QueuedInput) => RequestId,
): Promise<Edited> {
  // Last first: once a row is out, nothing behind it can start before it is back.
  const removed: QueuedInput[] = []
  for (const row of after.toReversed()) {
    // oxlint-disable-next-line no-await-in-loop -- each removal must land before the next
    if (!(await port.unqueue(row.request))) break
    removed.unshift(row)
  }
  // A row that could not be removed has started, so every row before it (the target too) has.
  const applied = removed.length === after.length && (await port.unqueue(target.request))
  if (applied) await port.send(renamed(target), text, target.mode)
  for (const row of removed) {
    // oxlint-disable-next-line no-await-in-loop -- the order of these sends is the queue's order
    await port.send(renamed(row), row.text, row.mode)
  }
  const started = after.slice(0, after.length - removed.length)
  return { applied, started: applied ? started : [target, ...started] }
}
