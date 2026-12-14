/** The "Waiting on teammates" strip's rules, apart from React (main: plugins/hermes-bots/teammate-waits.tsx). */
import { RpcError, type Profile, type SessionId, type TeammateDelivery } from '@hermes/wire'

import type { KeyValue } from '../core/kv'
import type { Messages } from '../i18n/types'

export const DISMISSED_KEY = 'hermes.plugin.hermes-bots.teammate-waits-dismissed'
export type Reasons = Messages['plugins']['hermesBots']['waiting']['reasons']

export const readDismissed = (kv: KeyValue): Record<string, true> => {
  try {
    const saved: unknown = JSON.parse(kv.get(DISMISSED_KEY) || '{}')
    return saved && typeof saved === 'object' ? (saved as Record<string, true>) : {}
  } catch {
    return {}
  }
}

/** Rows the strip shows: dismissed failures drop; only failures can be dismissed. */
export const visibleDeliveries = (
  rows: readonly TeammateDelivery[],
  dismissed: Readonly<Record<string, true>>,
): TeammateDelivery[] => rows.filter(row => row.state !== 'failed' || !dismissed[row.delivery_id])

/** Plain words for a failed row's reason. A code this build has no words for (or `unknown`) shows the teammate's
 * own error line instead, never the raw code. */
export const failureReason = (
  reason: string | null,
  error: string | null,
  reasons: Readonly<Record<keyof Reasons, string>>,
): string => {
  if (reason && reason !== 'unknown' && Object.hasOwn(reasons, reason))
    return reasons[reason as keyof Reasons]
  return error?.trim() || reasons.unknown
}

/** main's `coarseElapsed`, first letter of the unit: `42s`, `3m`, `2h`, `1d`. */
export const compactAge = (since: number, now: number): string => {
  const seconds = Math.max(0, Math.floor(now / 1000 - since))
  if (seconds >= 86_400) return `${Math.floor(seconds / 86_400)}d`
  if (seconds >= 3_600) return `${Math.floor(seconds / 3_600)}h`
  if (seconds >= 60) return `${Math.floor(seconds / 60)}m`
  return `${seconds}s`
}

export const REASON_CODES: readonly (keyof Reasons)[] = [
  'provider_auth_or_access',
  'provider_quota_limit',
  'provider_rate_limit',
  'provider_server_error',
  'missing_config',
  'model_unavailable',
  'context_overflow',
  'runtime_offline',
  'queued_expired',
  'delivery_timeout',
  'agent_blocked',
  'cancelled',
  'unknown',
]

/** The strip belongs only to the composer of the profile's own Bot Chat (the root the server names; clients address
 * a compressed conversation by its root). */
export const isOwnBotChat = (botChat: SessionId | null | undefined, session: SessionId): boolean =>
  botChat !== null && botChat !== undefined && botChat === session

/** What a failed poll means: a backend without the method has no strip; anything else (a timeout, a dropped
 * socket, a storage error) is NOT an empty answer, so the last rows stay, marked stale. */
export const pollFailure = (error: unknown): 'no-strip' | 'stale' =>
  error instanceof RpcError && error.kind === 'method_not_found' ? 'no-strip' : 'stale'

/** The teammate Open fronts: its own profile, or null while the roster has not caught up with it. Never the
 * sender itself, whose chat is the one already open. */
export const teammateFor = <P extends Pick<Profile, 'name'>>(
  profiles: readonly P[] | undefined,
  sender: string,
  row: Pick<TeammateDelivery, 'target'>,
): P | null => (row.target === sender ? null : (profiles?.find(p => p.name === row.target) ?? null))
