/** A remote dial follows the same contract as local gateway attach. New servers advertise
 * ticket minting in /health. Older gateways accept a token in the WebSocket handshake. */
import { DEFAULT_PROFILE, s, type BackendFailure, type ProfileId } from '@hermes/desktop-ipc'
import type { Endpoint } from '../backend.ts'
import type { BackendTarget } from './target.ts'
import { wsUrlOf } from './target.ts'

type Remote = Extract<BackendTarget, { kind: 'remote' | 'cloud' }>
const ticket = s.looseObject({ ticket: s.string({ min: 1, max: 8192, pattern: /^[\w-]+$/ }) })
const TIMEOUT = 5_000

export async function remoteEndpoint(
  target: Remote,
  profile: ProfileId,
  tokenFor: () => Promise<string | BackendFailure>,
): Promise<Endpoint | BackendFailure> {
  const base = target.url.replace(/\/+$/, '')
  const unavailable: BackendFailure = {
    kind: target.kind === 'cloud' ? 'cloud-down' : 'unreachable',
    message: `No Hermes backend answers at ${base}.`,
    retryable: true,
  }
  const request = {
    headers: target.headers,
    redirect: 'manual',
    signal: AbortSignal.timeout(TIMEOUT),
  } as const
  const health = await fetch(`${base}/health`, request).catch(() => null)
  await health?.body?.cancel()
  if (!health?.ok) return unavailable
  const bearer = await tokenFor()
  if (typeof bearer !== 'string') return bearer
  const query = profile === DEFAULT_PROFILE ? '' : `?profile=${encodeURIComponent(profile)}`
  const endpoint = { headers: target.headers, wsUrl: wsUrlOf(base) + query, httpOrigin: base }
  if (health.headers.get('Hermes-Tickets') !== '1')
    return { ...endpoint, token: bearer, singleUse: Object.keys(target.headers).length > 0 }
  const response = await fetch(`${base}/api/ticket${query}`, {
    redirect: 'manual',
    headers: { ...target.headers, Authorization: `Bearer ${bearer}` },
    signal: AbortSignal.timeout(TIMEOUT),
  }).catch(() => null)
  if (response === null) return unavailable
  if (!response.ok) {
    await response.body?.cancel()
    if (response.status === 401 || response.status === 403)
      return {
        kind: target.auth === 'token' ? 'unauthorized' : 'reauth',
        message: 'The gateway refused the credential. Check your session token or sign in again.',
        retryable: false,
      }
    if (response.status === 404)
      return {
        kind: 'unreachable',
        message: `The gateway does not serve profile ${profile}.`,
        retryable: true,
      }
    return unavailable
  }
  const parsed = ticket.parse(await response.json().catch(() => null))
  return parsed.ok
    ? { ...endpoint, token: parsed.value.ticket, singleUse: true }
    : { kind: 'incompatible', message: 'The gateway did not issue a valid ticket.', retryable: false }
}

/** Test the upgrade too. An access proxy can forward HTTP and still refuse WebSockets. */
export async function testUpgrade(endpoint: Endpoint): Promise<BackendFailure | null> {
  const refused: BackendFailure = {
    kind: 'unauthorized',
    message: 'The gateway did not accept a WebSocket connection. Check the URL and credentials.',
    retryable: false,
  }
  return new Promise<BackendFailure | null>(resolve => {
    const protocols = ['hermes.wire.v1', `hermes.token.${endpoint.token}`]
    // Electron main uses Node's WebSocketInit overload, including the HTTP header bag.
    const init = { protocols, headers: endpoint.headers ?? {} }
    const socket = Object.keys(init.headers).length
      ? new WebSocket(endpoint.wsUrl, init)
      : new WebSocket(endpoint.wsUrl, protocols)
    const finish = (failure: BackendFailure | null) => {
      clearTimeout(timer)
      resolve(failure)
      socket.close()
    }
    const timer = setTimeout(
      () => finish({ kind: 'timeout', message: 'Timed out opening the gateway socket.', retryable: true }),
      TIMEOUT,
    )
    socket.addEventListener('open', () => finish(socket.protocol === 'hermes.wire.v1' ? null : refused), {
      once: true,
    })
    socket.addEventListener('error', () => finish(refused), { once: true })
  }).catch(() => refused)
}
