import { expect } from 'bun:test'
import type { McpOAuthListener, McpOAuthRedirect } from '@hermes/desktop-ipc'
import type { Driver } from '../harness.ts'
import type { Rows } from '../rows.ts'

// The provider's redirect is a plain GET from this process, as the person's browser would send it.
export const mcpOAuthRows = (d: () => Driver): Rows => ({
  'mcpOAuth.listen': async () => {
    const { redirectUri } = await d().invoke<McpOAuthListener>('mcpOAuth.listen')
    expect(redirectUri).toMatch(/^http:\/\/127\.0\.0\.1:\d+\/callback$/)
  },
  'mcpOAuth.wait': async () => {
    const { id, redirectUri } = await d().invoke<McpOAuthListener>('mcpOAuth.listen')
    const waited = d().invoke<McpOAuthRedirect>('mcpOAuth.wait', { id, timeoutMs: 20_000 })
    expect((await fetch(`${redirectUri}?code=c0de&state=st&iss=https%3A%2F%2Fid.test`)).status).toBe(200)
    expect(await waited).toEqual({ code: 'c0de', state: 'st', error: null, iss: 'https://id.test' })
  },
  'mcpOAuth.cancel': async () => {
    const { id } = await d().invoke<McpOAuthListener>('mcpOAuth.listen')
    expect(await d().invoke('mcpOAuth.cancel', { id })).toBeNull()
    expect((await d().invoke<McpOAuthRedirect>('mcpOAuth.wait', { id })).error).toBe('listener not found')
  },
})
