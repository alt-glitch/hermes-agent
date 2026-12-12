/** A remote dial follows the same contract as local gateway attach. New servers advertise
 * ticket minting in /health. Older gateways accept a token in the WebSocket handshake. */
import { setTimeout as delay } from 'node:timers/promises'
import { DEFAULT_PROFILE, s, type BackendFailure, type ProfileId } from '@hermes/desktop-ipc'
import type { Endpoint } from '../backend.ts'
import type { BackendTarget } from './target.ts'
import { usesCloudPortal, wsUrlOf } from './target.ts'

type Remote = Extract<BackendTarget, { kind: 'remote' | 'cloud' }>
const ticket = s.looseObject({ ticket: s.string({ min: 1, max: 8192, pattern: /^[\w-]+$/ }) })
const TIMEOUT = 5_000
const CLOUD_WAKE_TIMEOUT = 120_000

/** A sleeping machine may need several requests before its proxy can reach the gateway.
 * Only 503 and a timed-out wake are retried. A refusal or a switch ends the attempt. */
async function probe(
  url: string,
  headers: Readonly<Record<string, string>>,
  until: number,
  stop: AbortSignal,
  wait = 500,
): Promise<Response | null> {
  if (stop.aborted) return null
  const timeout = AbortSignal.timeout(TIMEOUT)
  const response = await fetch(url, {
    headers,
    redirect: 'manual',
    signal: AbortSignal.any([timeout, stop]),
  }).catch(() => null)
  const transient = response?.status === 503 || (!response && timeout.aborted)
  if (!transient || stop.aborted || Date.now() + wait >= until) return response
  await response?.body?.cancel().catch(() => undefined)
  await delay(wait, undefined, { signal: stop }).catch(() => undefined)
  return probe(url, headers, until, stop, Math.min(5000, wait * 2))
}

export async function remoteEndpoint(
  target: Remote,
  profile: ProfileId,
  tokenFor: () => Promise<string | BackendFailure>,
  stop = new AbortController().signal,
): Promise<Endpoint | BackendFailure> {
  const base = target.url.replace(/\/+$/, '')
  const cloud = usesCloudPortal(target)
  const unavailable: BackendFailure = {
    kind: cloud ? 'cloud-down' : 'unreachable',
    message: `No Hermes backend answers at ${base}.`,
    retryable: true,
  }
  if (stop.aborted) return unavailable
  // Verify a Cloud audience before even sending the probe. A signed-out or stopped machine
  // should not be woken by a stale URL saved in the registry.
  const issued = cloud ? await tokenFor() : null
  if (issued !== null && typeof issued !== 'string') return issued
  const until = cloud ? Date.now() + CLOUD_WAKE_TIMEOUT : 0
  const health = await probe(base + '/health', target.headers, until, stop)
  await health?.body?.cancel()
  if (!health?.ok || stop.aborted) return unavailable
  const bearer = issued ?? (await tokenFor())
  if (typeof bearer !== 'string') return bearer
  if (stop.aborted) return unavailable
  const query = profile === DEFAULT_PROFILE ? '' : `?profile=${encodeURIComponent(profile)}`
  const endpoint = { headers: target.headers, wsUrl: wsUrlOf(base) + query, httpOrigin: base }
  if (health.headers.get('Hermes-Tickets') !== '1')
    return { ...endpoint, token: bearer, singleUse: Object.keys(target.headers).length > 0 }
  const response = await probe(
    base + '/api/ticket' + query,
    { ...target.headers, Authorization: 'Bearer ' + bearer },
    until,
    stop,
  )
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
