/**
 * The MCP OAuth redirect receiver (main/mcp-oauth.ts) at its real boundary: a listener on
 * 127.0.0.1 hit with fetch, as a browser following the provider's redirect would. Cases are
 * main's mcp-oauth-callback-ipc.test.ts, plus what the rewrite adds (quit closes every listener).
 */

import { afterEach, expect, test } from 'bun:test'

import { MAX_PENDING_LISTENERS, McpOAuthCallbacks, waitBound } from '../../main/mcp-oauth.ts'

let callbacks = new McpOAuthCallbacks()
afterEach(() => {
  callbacks.close()
  callbacks = new McpOAuthCallbacks()
})

test('listen binds a loopback listener; wait resolves with the redirect; the port then closes', async () => {
  const { id, redirectUri } = await callbacks.listen()
  expect(redirectUri).toMatch(/^http:\/\/127\.0\.0\.1:\d+\/callback$/)
  const waited = callbacks.wait(id, 5000)
  const page = await fetch(`${redirectUri}?code=abc123&state=st-1`)
  expect(page.status).toBe(200)
  expect(await page.text()).toContain('return to Hermes')
  expect(await waited).toEqual({ code: 'abc123', state: 'st-1', error: null, iss: null })
  await expect(fetch(`${redirectUri}?code=again&state=st-1`)).rejects.toThrow()
})

test('the RFC 9207 issuer is relayed (main 1a6503a520)', async () => {
  const { id, redirectUri } = await callbacks.listen()
  const waited = callbacks.wait(id, 5000)
  const iss = 'https://auth.example.test/'
  await fetch(`${redirectUri}?code=c&state=s&iss=${encodeURIComponent(iss)}`)
  expect((await waited).iss).toBe(iss)
})

test('a hit without code or error (favicon) does not settle the listener', async () => {
  const { id, redirectUri } = await callbacks.listen()
  const waited = callbacks.wait(id, 5000)
  const origin = new URL(redirectUri).origin
  expect((await fetch(`${origin}/favicon.ico`)).status).toBe(200)
  expect((await fetch(`${redirectUri}?state=only`)).status).toBe(200)
  await fetch(`${redirectUri}?code=late&state=s`)
  expect((await waited).code).toBe('late')
})

test("the provider's error is relayed", async () => {
  const { id, redirectUri } = await callbacks.listen()
  const waited = callbacks.wait(id, 5000)
  await fetch(`${redirectUri}?error=access_denied&state=s`)
  expect(await waited).toEqual({ code: null, state: 's', error: 'access_denied', iss: null })
})

test('a redirect that came before the wait is still delivered, once', async () => {
  const { id, redirectUri } = await callbacks.listen()
  await fetch(`${redirectUri}?code=early&state=s`)
  expect((await callbacks.wait(id, 5000)).code).toBe('early')
  expect((await callbacks.wait(id, 5000)).error).toBe('listener not found')
})

test('cancel closes the listener; a later wait hears it is gone', async () => {
  const { id, redirectUri } = await callbacks.listen()
  callbacks.cancel(id)
  expect((await callbacks.wait(id, 5000)).error).toBe('listener not found')
  await expect(fetch(`${redirectUri}?code=x`)).rejects.toThrow()
})

test('a wait with no redirect times out and closes the port', async () => {
  const { id, redirectUri } = await callbacks.listen()
  expect(await callbacks.wait(id, 1000)).toEqual({
    code: null,
    state: null,
    error: 'timeout waiting for OAuth callback',
    iss: null,
  })
  await expect(fetch(`${redirectUri}?code=x`)).rejects.toThrow()
})

test('the wait a page asks for is held to 1 s..15 min, 5 min when it names none', () => {
  expect(waitBound(undefined)).toBe(5 * 60 * 1000)
  expect(waitBound(0)).toBe(5 * 60 * 1000)
  expect(waitBound(10)).toBe(1000)
  expect(waitBound(60_000)).toBe(60_000)
  expect(waitBound(86_400_000)).toBe(15 * 60 * 1000)
})

test('at most eight listeners are pending; settling one frees a place', async () => {
  const listeners = await Promise.all(Array.from({ length: MAX_PENDING_LISTENERS }, () => callbacks.listen()))
  await expect(callbacks.listen()).rejects.toThrow('Too many MCP OAuth listeners')
  const first = listeners[0]
  if (first === undefined) throw new Error('no listener')
  callbacks.cancel(first.id)
  expect((await callbacks.listen()).redirectUri).toMatch(/^http:\/\/127\.0\.0\.1:\d+\/callback$/)
})

test('at quit every listener closes and a page still waiting hears cancelled', async () => {
  const { id, redirectUri } = await callbacks.listen()
  const waited = callbacks.wait(id, 60_000)
  callbacks.close()
  expect((await waited).error).toBe('cancelled')
  await expect(fetch(`${redirectUri}?code=x`)).rejects.toThrow()
})
