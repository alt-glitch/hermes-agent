import type { Receipt, TurnId } from '@hermes/wire'

import type { LiveSession } from '../session/live'
import type { Transcript } from '../transcript/types'
import { messageOf } from '../transcript/order'

export interface Reply {
  readonly text: string
  readonly message: string
}

/** Only committed, visible prose in the turn that answered this take. No stale previous
 * reply if a turn was interrupted, produced only work, or failed during streaming. */
export const answerOf = (transcript: Transcript, turn: TurnId): Reply | null => {
  if (!transcript.ended.has(turn)) return null
  for (const { row } of transcript.extras.values())
    if (row.kind === 'turn-end' && row.turn === turn) return null
  for (const id of [...transcript.turnOf.keys()].toReversed()) {
    if (transcript.turnOf.get(id) !== turn) continue
    const message = transcript.stored.get(id)
    if (message?.role !== 'assistant' || message.display_kind === 'hidden') continue
    const text = message.parts
      .flatMap(part => (part.kind === 'text' ? [part.text] : []))
      .join('')
      .trim()
    return text ? { text, message: id } : null
  }
  return null
}

export const waitForReply = async (
  live: LiveSession,
  receipt: Receipt,
  signal: AbortSignal,
  observe?: (transcript: Transcript, turn: TurnId) => void,
): Promise<Reply | null> =>
  new Promise(resolve => {
    const generation = live.transcript.get().generation
    const finish = (reply: Reply | null) => {
      unsubscribe()
      signal.removeEventListener('abort', cancel)
      resolve(reply)
    }
    const cancel = () => finish(null)
    const check = () => {
      const t = live.transcript.get()
      const turn = receipt.turn ?? t.turnOf.get(messageOf(receipt.request))
      if (signal.aborted || generation !== t.generation) cancel()
      else if (turn && t.ended.has(turn)) finish(answerOf(t, turn))
      else if (turn) observe?.(t, turn)
      else if (!t.queue.some(q => q.request === receipt.request) && !t.pending.has(receipt.request)) cancel()
    }
    const unsubscribe = live.transcript.subscribe(check)
    signal.addEventListener('abort', cancel, { once: true })
    check()
  })
