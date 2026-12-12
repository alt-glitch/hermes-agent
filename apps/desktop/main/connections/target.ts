/**
 * Which backend this launch's windows use, decided in one place. In order:
 *
 *   1. `HERMES_DESKTOP_REMOTE_URL` (and `_TOKEN`): that gateway, whatever the list says;
 *   2. `--local`: this device, for this launch;
 *   3. the saved list's primary connection.
 *
 * The result is one `BackendTarget` value; nothing else reads the list or the flags to route.
 */

import { extraHeaders, type ExtraHeaders } from './headers.ts'
import type { Entry, SshTarget } from './registry.ts'
import type { ConnectionId, Registry } from './registry.ts'
import { findEntry, LOCAL_ID } from './registry.ts'
import { textOf } from '../json-file.ts'

export type Override =
  | { readonly kind: 'env'; readonly url: string; readonly token: string }
  | { readonly kind: 'local' }
  | null

export type BackendTarget =
  | { readonly kind: 'local' }
  | {
      readonly kind: 'remote' | 'cloud'
      /** null for the environment's gateway, which is not a saved connection. */
      readonly id: ConnectionId | null
      readonly url: string
      readonly auth: 'token' | 'oauth'
      /** The token of a token-auth gateway ('' when none could be read). */
      readonly token: string
      /** A cloud machine's id at Hermes Cloud, for its bearer exchange. */
      readonly agentId: string | null
      readonly accountId?: string
      readonly headers: ExtraHeaders
    }
  | { readonly kind: 'ssh'; readonly id: ConnectionId; readonly ssh: SshTarget }

export function usesCloudPortal(target: BackendTarget): boolean {
  return (
    (target.kind === 'cloud' || (target.kind === 'remote' && !!target.accountId && !!target.agentId)) &&
    target.auth === 'oauth'
  )
}

export function resolveTarget(override: Override, registry: Registry): BackendTarget {
  if (override?.kind === 'env')
    return {
      kind: 'remote',
      id: null,
      url: override.url,
      auth: 'token',
      token: override.token,
      agentId: null,
      headers: {},
    }
  if (override?.kind === 'local') return { kind: 'local' }
  return targetOf(
    findEntry(registry, registry.primary) ?? { kind: 'local', id: LOCAL_ID, label: '', rest: {} },
  )
}

export function targetOf(entry: Entry): BackendTarget {
  switch (entry.kind) {
    case 'local':
      return { kind: 'local' }
    case 'ssh':
      return { kind: 'ssh', id: entry.id, ssh: entry.ssh }
    case 'remote':
    case 'cloud': {
      const token = entry.token?.['encoding'] === 'plain' ? textOf(entry.token['value']) : ''
      const agentId = entry.rest['cloudMachineId']
      const accountId = entry.rest['cloudAccountId']
      return {
        kind: entry.kind,
        id: entry.id,
        url: entry.url,
        ...(typeof accountId === 'string' && accountId ? { accountId } : {}),
        auth: entry.authMode,
        token,
        headers: extraHeaders(entry.rest['headers']),
        agentId: typeof agentId === 'string' && agentId !== '' ? agentId : null,
      }
    }
  }
}

/** The gateway's WebSocket: the base URL with a ws(s) scheme and `/api/ws` under its path. */
export function wsUrlOf(base: string): string {
  const url = new URL(base)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  url.pathname = `${url.pathname.replace(/\/+$/, '')}/api/ws`
  url.search = ''
  url.hash = ''
  return url.href
}
