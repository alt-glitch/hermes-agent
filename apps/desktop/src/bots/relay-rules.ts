/**
 * The decisions of Bot Mode's relay between machines (main's plugins/hermes-bots/relay.ts), apart from its
 * timers and sockets: which connections relay, what each gateway is told about the others' agents, and what
 * the relay does with each answer to a delivery. `relay.ts` runs them.
 */

import { RpcError, type Profile, type RelayAgent, type RelayReceipt, type RelayReply } from '@hermes/wire'

/** One saved connection the relay reaches, with the name people know it by (main's `connectionLabels`). */
export interface RelayConnection {
  readonly id: string
  readonly label: string
}

/** One profile on one connection: the relay keeps a roster and an outbox per profile home. */
export interface RelayRoute {
  readonly connection: string
  readonly profile: string
}

export const routeKey = ({ connection, profile }: RelayRoute): string => `${connection}\0${profile}`

/** What the relay needs of a saved connection: `connections.list`'s rows. */
interface Saved {
  readonly id: string
  readonly kind: 'local' | 'remote' | 'cloud' | 'ssh'
  readonly label: string
}

/**
 * The connections that relay: the active one, then every other saved machine. This computer's own gateway
 * relays only while it is the active connection, so relaying never starts it (main #93594 / 9cbc6a5ac0: the
 * non-primary local source of a remote-primary Desktop is not a relay route).
 */
export const relayConnections = (saved: readonly Saved[], active: string): RelayConnection[] => {
  const label = (row: Saved | undefined, id: string) => row?.label.trim() || id
  return [
    {
      id: active,
      label: label(
        saved.find(row => row.id === active),
        active,
      ),
    },
    ...saved
      .filter(row => row.kind !== 'local' && row.id !== active)
      .map(row => ({ id: row.id, label: label(row, row.id) })),
  ]
}

/** Distinct machines among the routes: two profiles of one connection are not peers (main 0731a22eb9). */
export const peerCount = (routes: readonly RelayRoute[]): number =>
  new Set(routes.map(route => route.connection)).size

/**
 * One connection's agents as the other gateways see them (main's `relayAgentsOn`): the default profile
 * answers to @hermes unless a real `hermes` profile holds that name (5d399eb67a); the title is its Bot Mode
 * title, else its display name.
 */
export const agentRows = (connection: RelayConnection, profiles: readonly Profile[]): RelayAgent[] => {
  const hermesTaken = profiles.some(profile => profile.name === 'hermes')
  return profiles
    .filter(profile => profile.name !== '')
    .map(profile => ({
      profile: profile.name,
      handle: profile.name === 'default' && !hermesTaken ? 'hermes' : profile.name,
      connection_id: connection.id,
      connection_label: connection.label,
      title: profile.display_name ?? '',
      description: profile.description ?? '',
    }))
}

/** What one gateway is told: the agents on every OTHER connection, never its own (main `syncRelayRosters`). */
export const othersOf = (byConnection: ReadonlyMap<string, readonly RelayAgent[]>, connection: string) =>
  [...byConnection].flatMap(([id, rows]) => (id === connection ? [] : rows))

/**
 * What the relay does with one envelope after a delivery attempt: post an answer to the sender's waiter, or
 * keep the envelope and carry it again (`retain`, with why: main shows it as the target row's badge).
 */
export type Settlement = { readonly post: RelayReply } | { readonly retain: string | null }

/**
 * A `bot_relay.deliver` answer (main `settleRelayDelivery`, e1734e7de6, fe0588bedc): only a `settled` or
 * `failed` receipt for THIS envelope that names its admission, or says nothing was admitted, is an answer;
 * anything else stays with the relay for recovery.
 */
export const settleReceipt = (id: string, receipt: RelayReceipt): Settlement => {
  const refused = receipt.refused === true && receipt.status === 'failed'
  if (receipt.delivery_id !== id || !(receipt.admission_id || refused))
    return { retain: 'Delivery identity unavailable; retained for recovery' }
  switch (receipt.status) {
    case 'settled':
      return { post: { id, reply: receipt.reply ?? '' } }
    case 'failed':
      return {
        post: {
          id,
          error: receipt.error || receipt.reply || 'delivery failed',
          ...(receipt.reason ? { reason: receipt.reason } : {}),
        },
      }
    case 'ambiguous':
      return { retain: 'unknown_execution' }
    case 'queued':
    case 'claimed':
      return { retain: null }
    default: {
      const exhaustive: never = receipt.status
      return exhaustive
    }
  }
}

const messageOf = (error: unknown): string => (error instanceof Error ? error.message : String(error))

/**
 * A `bot_relay.deliver` that threw: a refusal with a reason code is the sender's answer; one with none (a
 * dropped socket) or `runtime_unavailable` (the agent cannot take it now) is carried again later.
 */
export const settleFailure = (id: string, error: unknown): Settlement => {
  const data = error instanceof RpcError ? error.data : null
  const raw = typeof data === 'object' && data !== null && 'reason' in data ? data.reason : ''
  const reason = typeof raw === 'string' ? raw.trim() : ''
  if (!reason || reason === 'runtime_unavailable') return { retain: reason || messageOf(error) }
  return { post: { id, error: messageOf(error) || 'delivery failed', reason } }
}

/** The target's machine is not among the connections: the waiter must never dangle (main `deliverRelayEnvelope`). */
export const targetGone = (id: string, connection: string): Settlement => ({
  post: { id, error: `connection '${connection}' is not connected to this Desktop right now` },
})

/** main's RELAY_DELIVER_TIMEOUT_MS (relay-budget.ts): the gateway's own ceiling for one delivery plus a margin. */
export const DELIVER_TIMEOUT_MS = 120_000 + 600_000 * 2 + 180_000
