/**
 * Verbs another lead owes the wire. Their shape is agreed (each owner's plan) but `@hermes/wire`
 * does not list them yet, so the typed client cannot call them. They are sent by name over the
 * same connection: a server that has the verb answers it, one that does not answers
 * `method_not_found` (or `unsupported`), and the screen draws main's disabled state for it. When
 * the verb lands in the contract, its caller moves to `WireClient.call` and this table shrinks.
 *
 * Replies are untyped JSON here; each verb's parser (beside the screen that uses it) is the
 * boundary that makes them a named type.
 */

import type { Transport } from '@hermes/wire'

/** Each owed verb and the lead who owes it (written into the waiting-on line of PROGRESS). */
export const OWED_VERBS = {
  'providers.accounts': 'model lead',
  'providers.disconnect': 'model lead',
  'endpoints.probe': 'model lead',
  'usage.summary': 'rpc lead',
  'logs.read': 'cli lead',
  'gateway.restart': 'gateway lead',
} as const

export type OwedVerb = keyof typeof OWED_VERBS

/** What one call came back with: the reply, or that this backend has no such verb. */
export type OwedReply =
  | { readonly kind: 'answered'; readonly value: unknown }
  | { readonly kind: 'missing' }
  | { readonly kind: 'failed'; readonly message: string }

export type OwedCall = (verb: OwedVerb, params: Readonly<Record<string, unknown>>) => Promise<OwedReply>

/** A request id the typed client never mints (it counts integers), so replies cannot collide. */
const OWED_PREFIX = 'owed-'

interface Waiter {
  readonly resolve: (reply: OwedReply) => void
}

const MISSING_KINDS: ReadonlySet<string> = new Set(['method_not_found', 'unsupported'])

/** One parsed reply to an owed request; null when `text` is not one. */
const readReply = (text: string): { readonly id: string; readonly reply: OwedReply } | null => {
  if (!text.includes(`"${OWED_PREFIX}`)) return null
  let message: unknown
  try {
    message = JSON.parse(text)
  } catch {
    return null
  }
  if (typeof message !== 'object' || message === null || !('id' in message)) return null
  const { id } = message
  if (typeof id !== 'string' || !id.startsWith(OWED_PREFIX)) return null
  if ('error' in message) {
    const error = message.error
    const data = typeof error === 'object' && error !== null && 'data' in error ? error.data : null
    const kind = typeof data === 'object' && data !== null && 'kind' in data ? data.kind : null
    const said =
      typeof error === 'object' && error !== null && 'message' in error && typeof error.message === 'string'
        ? error.message
        : 'failed'
    return {
      id,
      reply:
        typeof kind === 'string' && MISSING_KINDS.has(kind)
          ? { kind: 'missing' }
          : { kind: 'failed', message: said },
    }
  }
  return { id, reply: { kind: 'answered', value: 'result' in message ? message.result : null } }
}

/**
 * Share `inner` between the typed client and owed calls: the client gets a transport that hides
 * the owed replies from it, and `call` sends an owed verb and waits for its reply.
 */
export const shareTransport = (
  inner: Transport,
): { readonly transport: Transport; readonly call: OwedCall } => {
  const waiting = new Map<string, Waiter>()
  let next = 0
  let closed: string | null = null
  const settleAll = (reason: string): void => {
    for (const waiter of waiting.values()) waiter.resolve({ kind: 'failed', message: reason })
    waiting.clear()
  }
  const transport: Transport = {
    send: text => inner.send(text),
    listen: (onMessage, onClose) =>
      inner.listen(
        text => {
          const owed = readReply(text)
          if (owed === null) {
            onMessage(text)
            return
          }
          waiting.get(owed.id)?.resolve(owed.reply)
          waiting.delete(owed.id)
        },
        reason => {
          closed = reason
          settleAll(reason)
          onClose(reason)
        },
      ),
    close: () => {
      closed = 'closed'
      settleAll('closed')
      inner.close()
    },
  }
  const call: OwedCall = (verb, params) => {
    if (closed !== null) return Promise.resolve({ kind: 'failed', message: closed })
    next += 1
    const id = `${OWED_PREFIX}${next}`
    return new Promise(resolve => {
      waiting.set(id, { resolve })
      inner.send(JSON.stringify({ jsonrpc: '2.0', id, method: verb, params }))
    })
  }
  return { transport, call }
}
