/**
 * A model of one session on the backend: the frames it emits, the rows it stores, and the
 * snapshot and pages it would answer at any seq. Property tests deliver its output to the
 * transcript store in hostile orders and compare against what the server holds.
 */

import { requestId, rowId, seq, submissionId, toolCallId, turnId } from '../../../core/ids'
import type {
  Frame,
  OpenRequest,
  Page,
  Part,
  RunStatus,
  Snapshot,
  StoredRow,
  StreamEvent,
} from '../../../transcript/types'

export type PartSpec =
  | { readonly kind: 'text' | 'reasoning'; readonly text: string; readonly cuts: readonly number[] }
  | { readonly kind: 'tool'; readonly name: string; readonly result: string; readonly approval: boolean }

export interface TurnSpec {
  readonly prompt: string
  readonly parts: readonly PartSpec[]
  /** Typed in this window (the client shows it before the server does). */
  readonly mine: boolean
}

interface ServerState {
  readonly rows: readonly StoredRow[]
  readonly live: Snapshot['live']
  readonly requests: readonly OpenRequest[]
  readonly status: RunStatus
}

export interface Simulation {
  readonly frames: readonly Frame[]
  /** State after applying frames 1..k (index k). */
  readonly states: readonly ServerState[]
  /** Seq of each turn's `prompt.accepted`. */
  readonly acceptedAt: readonly number[]
  readonly turns: readonly TurnSpec[]
}

const chunks = (text: string, cuts: readonly number[]): { offset: number; text: string }[] => {
  const points = [...new Set(cuts.map(c => Math.min(Math.max(c, 0), text.length)))].toSorted((a, b) => a - b)
  const bounds = [0, ...points.filter(p => p > 0 && p < text.length), text.length]
  const out: { offset: number; text: string }[] = []
  for (let i = 0; i + 1 < bounds.length; i++) {
    const from = bounds[i] ?? 0
    const to = bounds[i + 1] ?? text.length
    if (to > from) out.push({ offset: from, text: text.slice(from, to) })
  }
  return out
}

export const ids = {
  submission: (i: number) => submissionId(`s${i}`),
  turn: (i: number) => turnId(`t${i}`),
  /** Providers reuse call ids across turns and within one (b5f606f161): pairing must be by turn. */
  call: (_turn: number, j: number) => toolCallId(`call_${j % 2}`),
  request: (i: number, j: number) => requestId(`r${i}_${j}`),
}

export const simulate = (turns: readonly TurnSpec[], at = 1_000): Simulation => {
  const frames: Frame[] = []
  const states: ServerState[] = [
    { rows: [], live: null, requests: [], status: { running: false, turnId: null } },
  ]
  const acceptedAt: number[] = []
  let rows: StoredRow[] = []
  let live: {
    turnId: ReturnType<typeof turnId>
    submissionId: ReturnType<typeof submissionId>
    parts: Map<number, Part>
  } | null = null
  let requests: OpenRequest[] = []
  let status: RunStatus = { running: false, turnId: null }
  let nextRow = 1

  const emit = (event: StreamEvent): void => {
    frames.push({ seq: seq(frames.length + 1), event })
    states.push({
      rows,
      live:
        live === null
          ? null
          : {
              turnId: live.turnId,
              submissionId: live.submissionId,
              at,
              parts: [...live.parts].map(([index, part]) => ({ index, part })),
            },
      requests,
      status,
    })
  }

  turns.forEach((turn, i) => {
    const sub = ids.submission(i)
    const tid = ids.turn(i)
    const userRow: StoredRow = {
      rowId: rowId(nextRow++),
      role: 'user',
      turnId: tid,
      submissionId: sub,
      parts: [{ kind: 'text', text: turn.prompt }],
      answers: null,
      createdAt: at,
    }
    emit({ type: 'prompt.accepted', submissionId: sub, text: turn.prompt, attachments: [], at })
    acceptedAt.push(frames.length)
    live = { turnId: tid, submissionId: sub, parts: new Map() }
    emit({ type: 'turn.started', turnId: tid, submissionId: sub, at })
    rows = [...rows, userRow]
    emit({ type: 'rows.appended', rows: [userRow] })
    status = { running: true, turnId: tid }
    emit({ type: 'status', status })

    const committed: StoredRow[] = []
    let pending: Part[] = []
    const flush = (): void => {
      if (pending.length === 0) return
      committed.push({
        rowId: rowId(0),
        role: 'assistant',
        turnId: tid,
        submissionId: null,
        parts: pending,
        answers: null,
        createdAt: at,
      })
      pending = []
    }
    turn.parts.forEach((spec, j) => {
      const current = live
      if (current === null) return
      if (spec.kind !== 'tool') {
        for (const piece of chunks(spec.text, spec.cuts)) {
          const before = current.parts.get(j)
          const text = (before?.kind === spec.kind ? before.text : '') + piece.text
          current.parts.set(j, { kind: spec.kind, text })
          emit({
            type: 'part.text',
            turnId: tid,
            index: j,
            channel: spec.kind,
            offset: piece.offset,
            text: piece.text,
          })
        }
        pending.push({ kind: spec.kind, text: spec.text })
        return
      }
      const callId = ids.call(i, j)
      const started = {
        kind: 'tool',
        callId,
        name: spec.name,
        args: { n: j },
        status: 'running',
        progress: null,
        result: null,
      } as const
      current.parts.set(j, started)
      emit({ type: 'tool.started', turnId: tid, index: j, callId, name: spec.name, args: { n: j } })
      if (spec.approval) {
        const request: OpenRequest = {
          requestId: ids.request(i, j),
          kind: 'approval',
          turnId: tid,
          payload: { command: spec.name },
        }
        requests = [...requests, request]
        emit({ type: 'request.opened', request })
        requests = requests.filter(r => r.requestId !== request.requestId)
        emit({ type: 'request.closed', requestId: request.requestId, outcome: 'answered' })
      }
      current.parts.set(j, { ...started, progress: 'working' })
      emit({ type: 'tool.progress', turnId: tid, index: j, text: 'working' })
      current.parts.set(j, { ...started, status: 'done', progress: 'working', result: spec.result })
      emit({ type: 'tool.finished', turnId: tid, index: j, status: 'done', result: spec.result })
      pending.push(started)
      flush()
      committed.push({
        rowId: rowId(0),
        role: 'tool',
        turnId: tid,
        submissionId: null,
        parts: [{ kind: 'text', text: spec.result }],
        answers: callId,
        createdAt: at,
      })
    })
    flush()
    const numbered = committed.map(row => ({ ...row, rowId: rowId(nextRow++) }))
    rows = [...rows, ...numbered]
    live = null
    emit({ type: 'turn.committed', turnId: tid, rows: numbered })
    status = { running: false, turnId: null }
    emit({ type: 'status', status })
  })
  return { frames, states, acceptedAt, turns }
}

/** The snapshot the server answers at seq k, holding at most `window` newest rows. */
export const snapshotAt = (sim: Simulation, k: number, window: number): Snapshot => {
  const state = sim.states[k]
  if (state === undefined) throw new RangeError(`no state at ${k}`)
  const tail = state.rows.slice(Math.max(0, state.rows.length - window))
  return {
    cursor: k === 0 ? 0 : seq(k),
    epoch: 0,
    tail,
    tailFrom: rowId(tail[0]?.rowId ?? state.rows.length + 1),
    hasOlder: tail.length < state.rows.length,
    live: state.live,
    requests: state.requests,
    status: state.status,
  }
}

/** An older page read at seq k: up to `limit` rows strictly before `before`. */
export const pageAt = (sim: Simulation, k: number, before: number, limit: number): Page => {
  const state = sim.states[k]
  if (state === undefined) throw new RangeError(`no state at ${k}`)
  const older = state.rows.filter(row => row.rowId < before)
  const rows = older.slice(Math.max(0, older.length - limit))
  return { epoch: 0, before: rowId(before), rows, hasOlder: rows.length < older.length }
}
