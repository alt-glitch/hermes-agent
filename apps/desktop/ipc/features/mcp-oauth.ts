/**
 * The redirect receiver for an MCP server's OAuth sign-in against a remote backend (`main`'s
 * mcp-oauth-callback-ipc.ts and its three `hermes:mcp-oauth:*` channels).
 *
 * A backend reached over SSH or Tailscale cannot receive the provider's browser redirect: a loopback
 * redirect URI names the user's machine, not the backend's. So the page asks the app for a one-shot
 * listener on this machine's loopback, hands its URI to the backend (`mcp.login`'s
 * `client_redirect_uri`), waits here for the redirect, and relays what it carried
 * (`mcp.login.callback`). Only the redirect's query is passed on; the backend checks `state`
 * before it redeems anything.
 */

import * as s from '../schema.ts'
import { invoke, out } from '../define.ts'

/** What the provider's redirect carried; each field null when absent. */
export interface McpOAuthRedirect {
  readonly code: string | null
  readonly state: string | null
  /** The provider's `error`, or the app's own: `cancelled`, `timeout`, `listener not found`. */
  readonly error: string | null
  /** RFC 9207's issuer: an SDK that was told to expect it refuses a response without it (main 1a6503a520). */
  readonly iss: string | null
}

export interface McpOAuthListener {
  readonly id: string
  /** `http://127.0.0.1:<port>/callback`. */
  readonly redirectUri: string
}

const listenerId = s.string({ min: 1, max: 32 })

export const mcpOAuthChannels = {
  /** Binds a one-shot listener on 127.0.0.1 (an ephemeral port); at most 8 at a time. */
  'mcpOAuth.listen': invoke(s.none, out<McpOAuthListener>()),
  /**
   * The redirect, once it arrives (or at once, if it already did); the listener is then gone.
   * `timeoutMs` is held to 1 s..15 min (5 min when left out).
   */
  'mcpOAuth.wait': invoke(
    s.object({ id: listenerId, timeoutMs: s.optional(s.number({ int: true, min: 0, max: 86_400_000 })) }),
    out<McpOAuthRedirect>(),
  ),
  /** Closes a listener without waiting (the person cancelled, or the sign-in failed). */
  'mcpOAuth.cancel': invoke(s.object({ id: listenerId }), out<null>()),
} as const
