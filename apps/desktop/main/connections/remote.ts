/** A remote dial follows the same contract as local gateway attach. New servers advertise
 * ticket minting in /health. Older gateways accept a token in the WebSocket handshake. */
import { setTimeout as delay } from 'node:timers/promises'
import { DEFAULT_PROFILE, s, type BackendFailure, type ProfileId } from '@hermes/desktop-ipc'
import type { GatewayAuthentication } from '@hermes/desktop-ipc'
import { normalizeUrl } from './registry.ts'
import type { Endpoint } from '../backend.ts'
import type { BackendTarget } from './target.ts'
import { usesCloudPortal, wsUrlOf } from './target.ts'

type Remote = Extract<BackendTarget, { kind: 'remote' | 'cloud' }>
const ticket = s.looseObject({ ticket: s.string({ min: 1, max: 8192, pattern: /^[\w-]+$/ }) })
const TIMEOUT = 5_000
const CLOUD_WAKE_TIMEOUT = 120_000

// Discovery is public. Never attach saved headers, tokens, browser cookies
// or follow a redirect to an address other than the one the user entered.
const publicGet = (url: string, signal: AbortSignal) =>
  fetch(url, { credentials: 'omit', redirect: 'error', signal })

async function publicJson(url: string, signal: AbortSignal): Promise<unknown> {
  try {
    const response = await publicGet(url, signal)
    if (!response.ok || !response.body) {
      await response.body?.cancel()
      return null
    }
    let length = 0
    const chunks: Uint8Array[] = []
    for await (const chunk of response.body) {
      if (!(chunk instanceof Uint8Array)) return null
      length += chunk.byteLength
      if (length > 64 * 1024) return null
      chunks.push(chunk)
    }
    const parsed = s.parseJsonText(s.unknown, Buffer.concat(chunks, length).toString('utf8'))
    return parsed.ok ? parsed.value : null
  } catch {
    return null
  }
}

const label = s.string({ max: 96, pattern: /^[^\p{Cc}\p{Cf}]*$/u })
const statusShape = s.looseObject({ auth_required: s.boolean })
const versionShape = s.looseObject({ version: label })
const providersShape = s.looseObject({
  providers: s.array(
    s.looseObject({
      name: label,
      display_name: s.optional(label),
      supports_password: s.optional(s.boolean),
    }),
    { max: 16 },
  ),
})

export async function gatewayAuthentication(raw: string): Promise<GatewayAuthentication | null> {
  try {
    const baseUrl = normalizeUrl(raw)
    const signal = AbortSignal.timeout(8000)
    const body = await publicJson(baseUrl + '/api/status', signal)
    const status = statusShape.parse(body)
    if (!status.ok) {
      // The bundled gateway advertises tickets on /health. Old gateways
      // lacking both signals still accept an explicit sign-in or token.
      const health = await publicGet(baseUrl + '/health', signal)
      await health.body?.cancel()
      if (!health.ok) return null
      return {
        baseUrl,
        authMode: health.headers.get('Hermes-Tickets') === '1' ? 'token' : 'manual',
        provider: null,
        version: null,
      }
    }
    const version = versionShape.parse(body)
    const common = { baseUrl, version: version.ok ? version.value.version.trim() || null : null }
    if (!status.value.auth_required) return { ...common, authMode: 'token', provider: null }
    const metadata = providersShape.parse(await publicJson(baseUrl + '/api/auth/providers', signal))
    const providers = metadata.ok ? metadata.value.providers : []
    const names = providers
      .map(row => row.display_name?.trim() || row.name.trim())
      .filter(Boolean)
      .join(' / ')
    const provider =
      providers.every(row => row.supports_password) || names.length > 180 ? null : names || null
    return { ...common, authMode: 'oauth', provider }
  } catch {
    return null
  }
}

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
