/**
 * One-shot loopback listeners for MCP OAuth against a remote backend (`ipc/features/mcp-oauth.ts`),
 * as `main`'s mcp-oauth-callback-ipc.ts: each binds 127.0.0.1 on an ephemeral port, answers every
 * hit with a short "return to Hermes" page, and settles on the first request whose query carries
 * `code` or `error` (a favicon fetch does not). The listener closes when it settles, when its wait
 * runs out, when it is cancelled, and at quit; it never exchanges a token itself.
 */

import { createServer } from 'node:http'
import type { McpOAuthListener, McpOAuthRedirect } from '@hermes/desktop-ipc'
import type { FeatureHandlers } from './handlers.ts'

export const MAX_PENDING_LISTENERS = 8
export const DEFAULT_WAIT_MS = 5 * 60 * 1000
const MIN_WAIT_MS = 1000
const MAX_WAIT_MS = 15 * 60 * 1000

const DONE_PAGE =
  '<!doctype html><meta charset="utf-8"><title>Authorization received</title>' +
  '<body style="font:15px system-ui;margin:3rem;text-align:center">' +
  '<h2>&#10003; Authorization received</h2>' +
  '<p>You can close this window and return to Hermes.</p>' +
  '<script>setTimeout(()=>window.close(),800)</script>'

const failed = (error: string): McpOAuthRedirect => ({ code: null, state: null, error, iss: null })

/** The redirect in a request target, or null for a hit that is not one (favicon, a bare reload). */
export const redirectOf = (target: string): McpOAuthRedirect | null => {
  let query: URLSearchParams
  try {
    query = new URL(target, 'http://127.0.0.1').searchParams
  } catch {
    return failed('unparseable callback URL')
  }
  if (!query.has('code') && !query.has('error')) return null
  return {
    code: query.get('code'),
    state: query.get('state'),
    error: query.get('error'),
    iss: query.get('iss'),
  }
}

/** The wait a page asked for, held to 1 s..15 min; 5 min when it named none (or 0). */
export const waitBound = (timeoutMs: number | undefined): number =>
  Math.min(Math.max(timeoutMs || DEFAULT_WAIT_MS, MIN_WAIT_MS), MAX_WAIT_MS)

class Listener {
  readonly server = createServer((request, response) => {
    response.writeHead(200, { 'content-type': 'text/html; charset=utf-8' })
    response.end(DONE_PAGE)
    const redirect = redirectOf(request.url ?? '/')
    if (redirect !== null) this.settle(redirect)
  })
  result: McpOAuthRedirect | null = null
  readonly #waiters: ((result: McpOAuthRedirect) => void)[] = []

  /** Binds 127.0.0.1 on a port the OS picks; resolves with that port. */
  async bind(): Promise<number> {
    await new Promise<void>((resolve, reject) => {
      this.server.once('error', reject)
      this.server.listen(0, '127.0.0.1', () => resolve())
    })
    const address = this.server.address()
    if (address === null || typeof address === 'string') throw new Error('The OAuth listener has no port')
    return address.port
  }

  settle(result: McpOAuthRedirect): void {
    if (this.result !== null) return
    this.result = result
    this.server.close()
    for (const waiter of this.#waiters.splice(0)) waiter(result)
  }

  next(): Promise<McpOAuthRedirect> {
    return this.result !== null
      ? Promise.resolve(this.result)
      : new Promise(resolve => this.#waiters.push(resolve))
  }
}

export class McpOAuthCallbacks {
  readonly #listeners = new Map<string, Listener>()
  #next = 1

  async listen(): Promise<McpOAuthListener> {
    if (this.#listeners.size >= MAX_PENDING_LISTENERS)
      throw new Error('Too many MCP OAuth listeners are already pending')
    const id = String(this.#next++)
    const listener = new Listener()
    const port = await listener.bind()
    this.#listeners.set(id, listener)
    return { id, redirectUri: `http://127.0.0.1:${port}/callback` }
  }

  async wait(id: string, timeoutMs: number | undefined): Promise<McpOAuthRedirect> {
    const listener = this.#listeners.get(id)
    if (listener === undefined) return failed('listener not found')
    const timer = setTimeout(
      () => listener.settle(failed('timeout waiting for OAuth callback')),
      waitBound(timeoutMs),
    )
    try {
      return await listener.next()
    } finally {
      clearTimeout(timer)
      this.#listeners.delete(id)
    }
  }

  cancel(id: string): void {
    this.#listeners.get(id)?.settle(failed('cancelled'))
    this.#listeners.delete(id)
  }

  /** At quit: every listener closes, and a page still waiting hears `cancelled`. */
  close(): void {
    for (const id of this.#listeners.keys()) this.cancel(id)
  }

  handlers(): Pick<FeatureHandlers, 'mcpOAuth.listen' | 'mcpOAuth.wait' | 'mcpOAuth.cancel'> {
    return {
      'mcpOAuth.listen': () => this.listen(),
      'mcpOAuth.wait': ({ id, timeoutMs }) => this.wait(id, timeoutMs),
      'mcpOAuth.cancel': ({ id }) => {
        this.cancel(id)
        return null
      },
    }
  }
}
