/**
 * A stand-in for the two OAuth servers the desktop signs in to, in one HTTP server:
 *
 * - a remote Hermes gateway: `/auth/native/authorize|token|refresh`, `/health`, and the WebSocket
 *   rpc's server speaks (subprotocols `hermes.wire.v1` and `hermes.token.<access token>`);
 * - the Hermes Cloud portal: `/oauth/authorize` and `/api/oauth/token` (authorization code,
 *   refresh, RFC 8693 exchange).
 *
 * Authorize pages redirect at once with a code (no login form), so a sign-in window completes
 * unattended. Refresh tokens are single-use like the real servers': a second POST of one is
 * refused with `refresh_token_reused` and counted in `reused`.
 */

import { createHash, randomUUID } from 'node:crypto'

export interface OAuthStandin {
  readonly url: string
  /** Every refresh token POSTed, in order. */
  readonly refreshPosts: string[]
  /** How many refresh POSTs reused a spent token. */
  readonly reused: () => number
  /** Access tokens currently accepted on the WebSocket. */
  readonly live: Set<string>
  stop(): void
}

const json = (body: unknown, status = 200): Response => Response.json(body, { status })

export function startOAuthStandin(
  options: {
    readonly expiresIn?: number
    readonly status?: (request: Request) => Response | Promise<Response>
    readonly agents?: () => Response
    readonly exchange?: (audience: string) => string | null
  } = {},
): OAuthStandin {
  const expiresIn = options.expiresIn ?? 3600
  const codes = new Map<string, { challenge: string; redirectUri: string }>()
  const refreshable = new Set<string>()
  const spent = new Set<string>()
  const live = new Set<string>()
  const refreshPosts: string[] = []
  let reused = 0

  const issue = (): { access_token: string; refresh_token: string } => {
    const pair = { access_token: `at-${randomUUID()}`, refresh_token: `rt-${randomUUID()}` }
    live.add(pair.access_token)
    refreshable.add(pair.refresh_token)
    return pair
  }
  const redirectWithCode = (url: URL): Response => {
    const redirectUri = url.searchParams.get('redirect_uri') ?? ''
    const code = `code-${randomUUID()}`
    codes.set(code, { challenge: url.searchParams.get('code_challenge') ?? '', redirectUri })
    const target = new URL(redirectUri)
    target.searchParams.set('code', code)
    target.searchParams.set('state', url.searchParams.get('state') ?? '')
    return new Response(null, { status: 302, headers: { location: target.href } })
  }
  const redeem = (code: unknown, verifier: unknown): boolean => {
    const entry = typeof code === 'string' ? codes.get(code) : undefined
    if (entry === undefined || typeof verifier !== 'string') return false
    codes.delete(code as string)
    return createHash('sha256').update(verifier).digest('base64url') === entry.challenge
  }
  const rotate = (token: unknown): Response => {
    refreshPosts.push(String(token))
    if (typeof token !== 'string' || spent.has(token)) {
      reused += 1
      return json({ error: 'refresh_token_reused' }, 400)
    }
    if (!refreshable.has(token)) return json({ error: 'invalid_grant' }, 400)
    refreshable.delete(token)
    spent.add(token)
    return json({ ...issue(), expires_in: expiresIn, expires_at: Math.floor(Date.now() / 1000) + expiresIn })
  }

  const server = Bun.serve({
    port: 0,
    hostname: '127.0.0.1',
    async fetch(request, srv) {
      const url = new URL(request.url)
      const offered = new Set(
        (request.headers.get('sec-websocket-protocol') ?? '').split(',').map(p => p.trim()),
      )
      const token = [...offered].find(p => p.startsWith('hermes.token.'))?.slice('hermes.token.'.length) ?? ''
      if (request.headers.get('upgrade') === 'websocket') {
        if (offered.has('hermes.wire.v1') && live.has(token))
          return srv.upgrade(request, { headers: { 'Sec-WebSocket-Protocol': 'hermes.wire.v1' } })
            ? undefined
            : new Response('no', { status: 400 })
        return new Response('missing or wrong token', { status: 401 })
      }
      if (options.status && (url.pathname === '/api/status' || url.pathname === '/api/auth/providers'))
        return options.status(request)
      if (url.pathname === '/health') return new Response('ok')
      if (url.pathname === '/auth/native/authorize' || url.pathname === '/oauth/authorize')
        return redirectWithCode(url)
      if (url.pathname === '/api/agents' && options.agents) {
        const authorization = request.headers.get('Authorization') ?? ''
        return authorization.startsWith('Bearer ') && live.has(authorization.slice(7))
          ? options.agents()
          : json({ error: 'unauthorized' }, 401)
      }
      if (request.method !== 'POST') return new Response('not found', { status: 404 })
      const body = (await request.json()) as Record<string, unknown>
      if (url.pathname === '/auth/native/token') {
        if (!redeem(body['code'], body['code_verifier'])) return json({ error: 'invalid_grant' }, 400)
        return json({
          ...issue(),
          expires_at: Math.floor(Date.now() / 1000) + expiresIn,
          provider: 'standin',
          user_id: 'u1',
        })
      }
      if (url.pathname === '/auth/native/refresh') return rotate(body['refresh_token'])
      if (url.pathname === '/api/oauth/token') {
        const grant = body['grant_type']
        if (grant === 'authorization_code') {
          if (body['client_id'] !== 'hermes-desktop' || !redeem(body['code'], body['code_verifier']))
            return json({ error: 'invalid_grant' }, 400)
          return json({ ...issue(), expires_in: expiresIn })
        }
        if (grant === 'refresh_token') return rotate(body['refresh_token'])
        if (
          grant === 'urn:ietf:params:oauth:grant-type:token-exchange' &&
          live.has(String(body['subject_token']))
        ) {
          const audience = String(body['audience'])
          const bearer = options.exchange ? options.exchange(audience) : `agent-${audience}-${randomUUID()}`
          if (!bearer) return json({ error: 'invalid_target' }, 400)
          live.add(bearer)
          return json({ access_token: bearer, expires_in: expiresIn })
        }
        return json({ error: 'unsupported_grant_type' }, 400)
      }
      return new Response('not found', { status: 404 })
    },
    websocket: {
      message(ws, message) {
        ws.send(message === 'ping' ? 'pong' : `echo:${String(message)}`)
      },
    },
  })
  return {
    url: `http://127.0.0.1:${server.port}`,
    refreshPosts,
    reused: () => reused,
    live,
    stop: () => void server.stop(true),
  }
}
