/**
 * OAuth for native apps (RFC 8252 with PKCE S256) against the two servers a user signs in to:
 *
 * - a remote Hermes gateway, which brokers its identity provider at `/auth/native/authorize`,
 *   `/auth/native/token` and `/auth/native/refresh` (snake_case token responses with
 *   `expires_at`);
 * - Hermes Cloud (the Nous Portal), where the desktop is the public client `hermes-desktop` with
 *   scope `agents:read agents:connect` at `/oauth/authorize` and `/api/oauth/token`; a cloud
 *   machine's bearer comes from an RFC 8693 token exchange for audience `agent:<id>`.
 *
 * The authorization step runs in a window main controls (`oauth-window.ts`), which captures the
 * redirect to the loopback URL before any request leaves; `signIn` takes that step as a function.
 */

import { createHash, randomBytes, randomInt } from 'node:crypto'
import { s } from '@hermes/desktop-ipc'
import type { JsonRecord } from '@hermes/desktop-ipc'
import type { TokenSet } from './legacy.ts'
import { errorMessage } from '../errors.ts'

/** The token endpoint must answer inside the lock's stale limit (10 s), or the lock is broken. */
const TOKEN_TIMEOUT_MS = 7000
const SKEW_SECONDS = 60
const FALLBACK_TTL_SECONDS = 300
export const PORTAL_CLIENT_ID = 'hermes-desktop'
export const PORTAL_SCOPE = 'agents:read agents:connect'
export const PORTAL_PROVIDER = 'hermes-desktop'
export const AGENT_PROVIDER = 'hermes-cloud-agent'
const RESERVED_PROVIDERS = new Set([PORTAL_PROVIDER, AGENT_PROVIDER])

export interface AuthorizeRequest {
  readonly url: string
  /** Where the server redirects with `code` and `state`; nothing listens there. */
  readonly redirectUri: string
  /** The browser session the window uses, so one server's cookies never meet another's. */
  readonly partition: string
  readonly title: string
  readonly headers?: Readonly<Record<string, string>>
}

/** Runs the authorization step; resolves with the redirect URL it captured, or null if the user closed it. */
export type Authorize = (request: AuthorizeRequest) => Promise<string | null>

export interface Flow {
  readonly authorizeUrl: (p: { challenge: string; state: string; redirectUri: string }) => string
  readonly redeem: (p: { code: string; verifier: string; redirectUri: string }) => Promise<TokenSet>
  readonly rotate: (set: TokenSet) => Promise<TokenSet>
}

export class HttpError extends Error {
  readonly status: number
  constructor(url: string, status: number, body: string) {
    super(`${new URL(url).pathname} answered ${status}${body === '' ? '' : `: ${body.slice(0, 200)}`}`)
    this.status = status
  }
}

export type SignInOutcome =
  | { readonly ok: true; readonly set: TokenSet }
  | { readonly ok: false; readonly cancelled: boolean; readonly message: string }

const b64url = (raw: Buffer): string => raw.toString('base64url')

export async function postJson(
  url: string,
  body: unknown,
  headers: Readonly<Record<string, string>> = {},
): Promise<JsonRecord> {
  const response = await fetch(url, {
    method: 'POST',
    headers: { ...headers, 'content-type': 'application/json', accept: 'application/json' },
    body: JSON.stringify(body),
    redirect: 'error',
    signal: AbortSignal.timeout(TOKEN_TIMEOUT_MS),
  })
  const text = await response.text()
  if (!response.ok) throw new HttpError(url, response.status, text)
  const parsed = s.parseJsonText(s.unknown, text)
  if (!parsed.ok || typeof parsed.value !== 'object' || parsed.value === null)
    throw new HttpError(url, response.status, 'not an object')
  // An array answer reads as an object with no fields, as it always did (every field is then missing).
  return s.isRecord(parsed.value) ? parsed.value : {}
}

/** True when the set should be renewed before use; an unknown expiry is checked by renewing. */
export const stale = (set: TokenSet, nowSeconds = Date.now() / 1000): boolean =>
  set.expiresAt <= 0 || nowSeconds >= set.expiresAt - SKEW_SECONDS

const text = (value: unknown): string => (typeof value === 'string' ? value : '')

function jwtExpiry(token: string): number | null {
  const [, payload] = token.split('.')
  const claims = s.parseJsonText(
    s.record(s.unknown),
    Buffer.from(payload ?? '', 'base64url').toString('utf8'),
  )
  const exp = Number(claims.ok ? claims.value['exp'] : undefined)
  return Number.isFinite(exp) && exp > 0 ? exp : null
}

/** A gateway's `/auth/native/token|refresh` answer. A desktop-only provider marker is dropped. */
export function gatewaySet(body: JsonRecord): TokenSet {
  const accessToken = text(body['access_token'])
  if (accessToken === '') throw new Error('The gateway answered without an access token.')
  const expiresAt = Number(body['expires_at'])
  const provider = text(body['provider'])
  return {
    accessToken,
    refreshToken: text(body['refresh_token']),
    expiresAt: Number.isFinite(expiresAt) ? expiresAt : 0,
    provider: RESERVED_PROVIDERS.has(provider) ? '' : provider,
    userId: text(body['user_id']),
  }
}

function portalExpiry(body: JsonRecord, accessToken: string, now: number): number {
  const expiresIn = Number(body['expires_in'])
  if (Number.isFinite(expiresIn) && expiresIn > 0) return now + Math.floor(expiresIn)
  return jwtExpiry(accessToken) ?? now + FALLBACK_TTL_SECONDS
}

/** The portal's session answer: both tokens are required. */
export function portalSet(body: JsonRecord, now = Math.floor(Date.now() / 1000)): TokenSet {
  const accessToken = text(body['access_token'])
  const refreshToken = text(body['refresh_token'])
  if (accessToken === '' || refreshToken === '') throw new Error('Hermes Cloud answered without both tokens.')
  return {
    accessToken,
    refreshToken,
    expiresAt: portalExpiry(body, accessToken, now),
    provider: PORTAL_PROVIDER,
    userId: '',
  }
}

const trim = (url: string): string => url.replace(/\/+$/, '')

export function gatewayFlow(
  baseUrl: string,
  post = postJson,
  headers: Readonly<Record<string, string>> = {},
): Flow {
  const base = trim(baseUrl)
  return {
    authorizeUrl: ({ challenge, state, redirectUri }) =>
      `${base}/auth/native/authorize?${new URLSearchParams({
        code_challenge: challenge,
        code_challenge_method: 'S256',
        redirect_uri: redirectUri,
        state,
      }).toString()}`,
    redeem: async ({ code, verifier }) =>
      gatewaySet(await post(`${base}/auth/native/token`, { code, code_verifier: verifier }, headers)),
    rotate: async set =>
      gatewaySet(
        await post(
          `${base}/auth/native/refresh`,
          {
            refresh_token: set.refreshToken,
            provider: set.provider,
          },
          headers,
        ),
      ),
  }
}

export function portalFlow(portalUrl: string, post = postJson): Flow {
  const portal = trim(portalUrl)
  const token = `${portal}/api/oauth/token`
  return {
    authorizeUrl: ({ challenge, state, redirectUri }) =>
      `${portal}/oauth/authorize?${[
        ['response_type', 'code'],
        ['client_id', PORTAL_CLIENT_ID],
        ['redirect_uri', redirectUri],
        ['state', state],
        ['code_challenge', challenge],
        ['code_challenge_method', 'S256'],
        ['scope', PORTAL_SCOPE],
      ]
        .map(([k = '', v = '']) => `${k}=${encodeURIComponent(v)}`)
        .join('&')}`,
    redeem: async ({ code, verifier, redirectUri }) =>
      portalSet(
        await post(token, {
          grant_type: 'authorization_code',
          client_id: PORTAL_CLIENT_ID,
          code,
          code_verifier: verifier,
          redirect_uri: redirectUri,
        }),
      ),
    rotate: async set =>
      portalSet(
        await post(token, {
          grant_type: 'refresh_token',
          client_id: PORTAL_CLIENT_ID,
          refresh_token: set.refreshToken,
        }),
      ),
  }
}

/** The portal session's access token exchanged for one cloud machine's bearer (no refresh token). */
export async function exchangeForAgent(
  portalUrl: string,
  subjectToken: string,
  agentId: string,
  post = postJson,
): Promise<TokenSet> {
  const body = await post(`${trim(portalUrl)}/api/oauth/token`, {
    grant_type: 'urn:ietf:params:oauth:grant-type:token-exchange',
    client_id: PORTAL_CLIENT_ID,
    subject_token: subjectToken,
    subject_token_type: 'urn:ietf:params:oauth:token-type:access_token',
    audience: `agent:${agentId}`,
  })
  const accessToken = text(body['access_token'])
  if (accessToken === '') throw new Error('Hermes Cloud answered the exchange without an access token.')
  const now = Math.floor(Date.now() / 1000)
  return {
    accessToken,
    refreshToken: '',
    expiresAt: portalExpiry(body, accessToken, now),
    provider: AGENT_PROVIDER,
    userId: agentId,
  }
}

/** One full sign-in: PKCE pair, the authorization window, the state check, the code redeemed. */
export async function signIn(
  flow: Flow,
  authorize: Authorize,
  window: { readonly partition: string; readonly title: string },
): Promise<SignInOutcome> {
  const verifier = b64url(randomBytes(32))
  const challenge = b64url(createHash('sha256').update(verifier, 'ascii').digest())
  const state = b64url(randomBytes(24))
  // RFC 8252 §7.3: any loopback port is accepted; nothing listens, the window captures it.
  const redirectUri = `http://127.0.0.1:${randomInt(49_152, 65_535)}/callback`
  const landed = await authorize({
    url: flow.authorizeUrl({ challenge, state, redirectUri }),
    redirectUri,
    ...window,
  })
  if (landed === null) return { ok: false, cancelled: true, message: 'The sign-in window was closed.' }
  const params = new URL(landed).searchParams
  // A redirect with a foreign state is not ours to act on, whether it carries a code or an error.
  if (params.get('state') !== state)
    return { ok: false, cancelled: false, message: 'The sign-in answered with the wrong state; try again.' }
  const error = params.get('error')
  if (error === 'access_denied') return { ok: false, cancelled: true, message: 'Sign-in was cancelled.' }
  const code = params.get('code') ?? ''
  if (error !== null || code === '') {
    const detail = params.get('error_description')
    return {
      ok: false,
      cancelled: false,
      message: `Sign-in failed: ${error ?? 'no code'}${detail === null ? '' : ` (${detail})`}`,
    }
  }
  try {
    return { ok: true, set: await flow.redeem({ code, verifier, redirectUri }) }
  } catch (cause) {
    return { ok: false, cancelled: false, message: `Sign-in failed: ${errorMessage(cause)}` }
  }
}
