/**
 * Saved connections on real files, real HTTP and real processes.
 *
 * - The files existing users have keep loading: `main`'s user-data `connection.json` (v1, and a v2
 *   registry inside it), `connections.json`, `native-oauth-tokens.json`, and a machine-root
 *   `gateway-connections.json` the Web app or the Python twin wrote first. The samples are built
 *   as data from the shapes `main`'s code writes (connection-registry.ts, connection-config.ts,
 *   gateway-connections-store.ts and its tests). Imports happen once and never write user data.
 * - OAuth against the stand-in servers: a sign-in through the authorization redirect, a refresh
 *   that two store instances race for POSTs the refresh token once, and a refresh interrupted
 *   after its POST asks for a new sign-in instead of sending the spent token again
 *   (formal/oauth_refresh AtMostOnePost, NoSpentPairServed).
 * - SSH with the stand-in client: the host's `gateway attach --start` runs, the forward answers, a changed host key
 *   is reported as such, and draining the child registry leaves no ssh process.
 */

import { afterAll, describe, expect, test } from 'bun:test'
import {
  existsSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  rmSync,
  statSync,
  symlinkSync,
  writeFileSync,
} from 'node:fs'
import { join } from 'node:path'
import { DEFAULT_PROFILE, type ProfileId } from '@hermes/desktop-ipc'
import { isFailure } from '../../main/backend.ts'
import { ChildRegistry, nodeSpawner } from '../../main/children.ts'
import type { Doc } from '../../main/shared-file.ts'
import type { Authorize } from '../../main/connections/oauth.ts'
import { exchangeForAgent, gatewayFlow, portalFlow, signIn, stale } from '../../main/connections/oauth.ts'
import { remoteEndpoint } from '../../main/connections/remote.ts'
import { CloudAccess } from '../../main/connections/cloud.ts'
import { removeEntry, saveEntry } from '../../main/connections/registry.ts'
import { sshDefaults, sshHosts } from '../../main/connections/ssh-config.ts'
import { SshTunnels } from '../../main/connections/ssh.ts'
import { ConnectionStore } from '../../main/connections/store.ts'
import { SignInAgain, TokenStore } from '../../main/connections/tokens.ts'
import type { Logger } from '../../main/log.ts'
import { startOAuthStandin } from '../e2e/fixture/oauth-standin.ts'
import { Terminals } from '../../main/workspace/terminal.ts'
import { terminalEnv } from '../../main/workspace/shell.ts'
import type { FromHost, ToHost } from '../../main/workspace/pty-protocol.ts'

const TMP = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'
const FIXTURE = join(import.meta.dir, '..', 'e2e', 'fixture')
const dirs: string[] = []
afterAll(() => {
  for (const dir of dirs) rmSync(dir, { recursive: true, force: true })
})
const silent: Logger = { debug() {}, info() {}, warn() {}, error() {}, flush() {} }

function scratch(): { dir: string; root: string; userData: string } {
  mkdirSync(TMP, { recursive: true })
  const dir = mkdtempSync(join(TMP, 'conn-int-'))
  dirs.push(dir)
  const root = join(dir, 'home')
  const userData = join(dir, 'user-data')
  mkdirSync(root)
  mkdirSync(userData)
  return { dir, root, userData }
}

// The keychain stand-in: `main`'s safeStorage envelopes, sealed as `enc:<plain>`; `locked` never opens.
const sealed = (plain: string): Doc => ({
  encoding: 'safeStorage',
  value: Buffer.from(`enc:${plain}`).toString('base64'),
})
const locked: Doc = { encoding: 'safeStorage', value: Buffer.from('locked:x').toString('base64') }
const decrypt = (secret: Doc): string => {
  const text = Buffer.from(String(secret['value'] ?? ''), 'base64').toString('utf8')
  return text.startsWith('enc:') ? text.slice(4) : ''
}
const plain = (value: string): Doc => ({ encoding: 'plain', value })
const tokenSet = (access: string) => ({
  accessToken: access,
  refreshToken: `rt-${access}`,
  expiresAt: 99,
  provider: 'p',
  userId: 'u',
})

const writeJson = (path: string, doc: unknown): void => writeFileSync(path, JSON.stringify(doc))
const readJson = (path: string): Record<string, unknown> =>
  JSON.parse(readFileSync(path, 'utf8')) as Record<string, unknown>
const storeFor = (root: string, userData: string): ConnectionStore =>
  new ConnectionStore({ root, userData, decrypt, log: () => undefined })

describe('existing users’ files', () => {
  test('retry cannot restore over another sign-in or move a secret onto an edited gateway', async () => {
    const { root, userData } = scratch()
    const url = 'https://old.example'
    const portal = 'https://portal.example'
    const connections = join(root, 'gateway-connections.json')
    const tokens = join(root, 'gateway-connection-tokens.json')
    const entry = { id: 'saved', kind: 'remote', label: 'Saved', authMode: 'oauth', url }
    const original = sealed(JSON.stringify(tokenSet('old')))
    writeJson(join(userData, 'connections.json'), { version: 2, primary: 'local', connections: [entry] })
    writeJson(join(userData, 'native-oauth-tokens.json'), { [url]: original })
    const first = new ConnectionStore({ root, userData, decrypt: () => '', log: () => {} })
    const imported = await first.read()
    expect(first.canRecover(imported, portal)).toBe(true)
    let peer: () => void
    const next = new ConnectionStore({
      root,
      userData,
      log: () => {},
      decrypt: secret => {
        peer()
        return decrypt(secret)
      },
    })
    const before = readFileSync(tokens)
    const saved = readJson(connections)
    peer = () => writeJson(connections, { ...saved, connections: [{ ...entry, url: 'https://new.example' }] })
    await expect(next.recover(portal)).rejects.toThrow('connection list changed')
    expect(readFileSync(tokens)).toEqual(before)
    expect(next.canRecover(await next.read(), portal)).toBe(false)
    writeJson(connections, saved)
    const replacement = { ...tokenSet('new'), baseUrl: url }
    peer = () => writeJson(tokens, { ...readJson(tokens), tokens: { saved: replacement } })
    expect((await next.recover(portal)).recovered.size).toBe(0)
    expect(readJson(tokens)['tokens']).toEqual({ saved: replacement })
    expect(readJson(tokens)['undecrypted']).toEqual({ [url]: original })
    expect(next.canRecover(await next.read(), portal)).toBe(false)
  })

  test('locked imports survive a failed retry and restart, then reopen without rereading legacy files', async () => {
    const { root, userData } = scratch()
    const url = 'https://locked.example'
    const portal = 'https://portal.example'
    const logs: string[] = []
    const registry = join(root, 'gateway-connections.json')
    const tokens = join(root, 'gateway-connection-tokens.json')
    const old = join(userData, 'native-oauth-tokens.json')
    const legacy = join(userData, 'connections.json')
    writeJson(legacy, {
      version: 2,
      primary: 'local',
      connections: [
        {
          kind: 'remote',
          id: 'saved',
          label: 'Saved',
          authMode: 'oauth',
          url,
          headers: { 'X-Auth': sealed('private-header') },
        },
      ],
    })
    writeJson(old, {
      [url]: sealed(JSON.stringify(tokenSet('private-access'))),
      [portal]: sealed(JSON.stringify(tokenSet('private-portal'))),
    })
    let calls = 0
    let unlocked = false
    const start = () =>
      new ConnectionStore({
        root,
        userData,
        decrypt: secret => {
          calls++
          if (!unlocked) throw new Error('private-keychain-diagnostic')
          return decrypt(secret)
        },
        log: line => logs.push(line),
      })
    const first = start()
    const imported = await first.read()
    const entry = imported.connections.find(c => c.id === 'saved')
    if (!entry) throw new Error('The saved gateway was not imported.')
    const key = { id: entry.id, url }
    expect(first.tokens.get(key)).toBeNull()
    expect(first.canRecover(imported, portal)).toBe(true)
    const persisted = () => [readFileSync(tokens), readFileSync(registry)]
    const lockedFiles = persisted()
    const retry = await first.recover(portal)
    expect(retry.recovered.size).toBe(0)
    expect(persisted()).toEqual(lockedFiles)
    expect(first.notices()).toContainEqual({
      connectionId: 'saved',
      field: 'headers.X-Auth',
      reason: 'undecryptable',
    })
    writeJson(old, {})
    writeJson(legacy, {})
    unlocked = true
    calls = 0
    const next = start()
    expect(next.canRecover(await next.read(), portal)).toBe(true)
    await next.update(current => ({ ...current, lastUsed: entry.id }))
    expect(calls).toBe(0)
    const result = await next.recover(portal)
    expect(result.recovered).toEqual(new Set([entry.id, null]))
    expect(next.canRecover(result.registry, portal)).toBe(false)
    expect(next.notices()).toEqual([])
    expect(calls).toBe(3)
    const restarted = start()
    const reopened = (await restarted.read()).connections.find(c => c.id === entry.id)
    expect(reopened?.rest['headers']).toEqual({ 'X-Auth': plain('private-header') })
    expect(restarted.tokens.get(key)).toEqual(tokenSet('private-access'))
    expect(restarted.tokens.get({ id: null, url: portal })).toEqual(tokenSet('private-portal'))
    expect(calls).toBe(3)
    expect(logs.join('')).not.toContain('private-')
  })

  test('a v1 connection.json (global remote, per-profile SSH) imports with its token opened', async () => {
    const { root, userData } = scratch()
    writeJson(join(userData, 'connection.json'), {
      mode: 'remote',
      remote: {
        url: 'https://gw.example:8443',
        authMode: 'token',
        token: sealed('v1-token'),
        headers: { 'X-A': sealed('ha') },
      },
      profiles: {
        coder: { mode: 'ssh', host: 'alice@box.lan:2222', remoteProfile: 'coder' },
        sandbox: { mode: 'remote', url: 'http://127.0.0.1:9', launcher: { plugin: 'sbx' } },
      },
    })
    const registry = await storeFor(root, userData).read()
    const doc = readJson(join(root, 'gateway-connections.json'))
    expect(doc['primary']).toBe('gw-example-8443')
    expect(doc['connections']).toEqual([
      { id: 'local', kind: 'local', label: 'This device' },
      {
        id: 'gw-example-8443',
        kind: 'remote',
        label: 'gw.example:8443',
        url: 'https://gw.example:8443',
        authMode: 'token',
        token: plain('v1-token'),
        headers: { 'X-A': plain('ha') },
      },
      {
        id: 'box-lan',
        kind: 'ssh',
        label: 'box.lan',
        host: 'box.lan',
        user: 'alice',
        port: 2222,
        remoteProfile: 'coder',
      },
    ])
    expect(registry.connections).toHaveLength(3)
    expect(statSync(join(root, 'gateway-connections.json')).mode & 0o777).toBe(0o600)
    expect(readdirSync(userData)).toEqual(['connection.json'])
  })

  test('a v2 user keeps every connection, field, secret, quarantined entry and sign-in', async () => {
    const { root, userData } = scratch()
    const legacy = {
      version: 2,
      primary: 'homelab',
      launchMode: 'last-used',
      lastUsed: 'box',
      connections: [
        { id: 'local', kind: 'local', label: 'Studio Mac' },
        {
          id: 'homelab',
          kind: 'remote',
          label: 'Homelab',
          url: 'http://10.0.0.5:9119',
          authMode: 'token',
          token: sealed('tok-1'),
          headers: { 'CF-Access-Client-Id': sealed('cid'), 'CF-Access-Client-Secret': locked },
        },
        { id: 'gw', kind: 'remote', label: 'OAuth gw', url: 'https://gw.example', authMode: 'oauth' },
        {
          id: 'cloud',
          kind: 'cloud',
          label: 'Cloud',
          url: 'https://c.example',
          authMode: 'oauth',
          org: 'acme',
          name: 'inst',
        },
        {
          id: 'stuck',
          kind: 'remote',
          label: 'Stuck',
          url: 'http://stuck:1',
          authMode: 'token',
          token: locked,
        },
        {
          id: 'box',
          kind: 'ssh',
          label: 'Box',
          host: 'box.lan',
          user: 'alice',
          port: 2222,
          keyPath: '~/.ssh/id',
          remoteHermesPath: '/opt/h',
          remoteProfile: 'coder',
          token: sealed('ssh-tok'),
        },
      ],
      quarantined: [
        { reason: 'entry-missing-url', entry: { kind: 'remote', label: 'Broken', token: sealed('q-tok') } },
      ],
    }
    writeJson(join(userData, 'connections.json'), legacy)
    writeJson(join(userData, 'native-oauth-tokens.json'), {
      'https://gw.example': sealed(JSON.stringify(tokenSet('gw-at'))),
      'https://c.example': plain(JSON.stringify(tokenSet('cloud-at'))),
      'https://pending.example': sealed(JSON.stringify(tokenSet('pending-at'))),
      'https://dead.example': locked,
    })
    const before = readFileSync(join(userData, 'connections.json'), 'utf8')
    const store = storeFor(root, userData)
    await store.read()
    const doc = readJson(join(root, 'gateway-connections.json'))
    // The old envelopes opened where they could be, everything else exactly as it was.
    const opened = JSON.parse(JSON.stringify(legacy), (_key, value: unknown) =>
      typeof value === 'object' &&
      value !== null &&
      (value as Doc)['encoding'] === 'safeStorage' &&
      decrypt(value as Doc) !== ''
        ? plain(decrypt(value as Doc))
        : value,
    ) as Record<string, unknown>
    for (const key of ['primary', 'launchMode', 'lastUsed', 'connections', 'quarantined']) {
      expect(doc[key]).toEqual(opened[key])
    }
    expect(doc['importNotices']).toEqual([
      { connectionId: 'homelab', field: 'headers.CF-Access-Client-Secret', reason: 'undecryptable' },
      { connectionId: 'stuck', field: 'token', reason: 'undecryptable' },
    ])
    const tokens = readJson(join(root, 'gateway-connection-tokens.json'))
    expect(tokens['tokens']).toEqual({
      gw: { ...tokenSet('gw-at'), baseUrl: 'https://gw.example' },
      cloud: { ...tokenSet('cloud-at'), baseUrl: 'https://c.example' },
    })
    expect(tokens['unbound']).toEqual({ 'https://pending.example': tokenSet('pending-at') })
    expect(tokens['undecrypted']).toEqual({ 'https://dead.example': locked })
    expect(store.tokens.get({ id: 'gw' as never, url: 'https://gw.example/' })).toEqual(tokenSet('gw-at'))
    expect(readFileSync(join(userData, 'connections.json'), 'utf8')).toBe(before)
  })

  test('a v2 registry kept inside connection.json loads as one', async () => {
    const { root, userData } = scratch()
    writeJson(join(userData, 'connection.json'), {
      version: 2,
      primary: 'box',
      connections: [{ id: 'box', kind: 'ssh', label: 'Box', host: 'box.lan' }],
    })
    const registry = await storeFor(root, userData).read()
    expect(registry.primary).toBe('box' as never)
    expect(registry.connections.map(c => `${c.id}:${c.kind}`)).toEqual(['local:local', 'box:ssh'])
  })

  test('a list the Web app made first is merged into, never overwritten, and never re-imported', async () => {
    const { root, userData } = scratch()
    writeJson(join(root, 'gateway-connections.json'), {
      version: 2,
      revision: 3,
      primary: 'local',
      launchMode: 'primary',
      lastUsed: 'local',
      connections: [
        { id: 'local', kind: 'local', label: 'This device' },
        {
          id: 'web',
          kind: 'remote',
          label: 'Web added',
          url: 'http://web:1',
          authMode: 'token',
          token: plain('w'),
        },
        { id: 'homelab', kind: 'remote', label: 'Same URL', url: 'http://10.0.0.5:9119/', authMode: 'token' },
      ],
    })
    writeJson(join(userData, 'connections.json'), {
      version: 2,
      primary: 'homelab',
      launchMode: 'last-used',
      lastUsed: 'web',
      connections: [
        { id: 'local', kind: 'local', label: 'Studio' },
        {
          id: 'homelab',
          kind: 'remote',
          label: 'Homelab',
          url: 'http://10.0.0.5:9119',
          authMode: 'token',
          token: sealed('t'),
        },
        {
          id: 'web',
          kind: 'remote',
          label: 'Web added',
          url: 'http://other:1',
          authMode: 'token',
          token: sealed('o'),
        },
        { id: 'box', kind: 'ssh', label: 'Box', host: 'box.lan' },
      ],
    })
    const store = storeFor(root, userData)
    const merged = await store.read()
    expect(
      merged.connections.map(c => [
        c.id,
        c.label,
        c.kind === 'ssh' ? c.ssh.host : c.kind === 'local' ? null : c.url,
        c.kind === 'remote' ? c.token?.['value'] : null,
      ]),
    ).toEqual([
      ['local', 'Studio', null, null],
      ['web', 'Web added', 'http://web:1', 'w'],
      ['homelab', 'Same URL', 'http://10.0.0.5:9119/', 't'],
      ['web-added-2', 'Web added 2', 'http://other:1', 'o'],
      ['box', 'Box', 'box.lan', null],
    ])
    expect([merged.primary, merged.rest['launchMode'], merged.lastUsed]).toEqual([
      'homelab',
      'last-used',
      'web-added-2',
    ] as never)
    expect(readJson(join(root, 'gateway-connections.json'))['revision']).toBe(4)
    // Removed from the shared list: the next launch must not bring it back from user data.
    await store.update(registry => removeEntry(registry, 'box'))
    const relaunched = await storeFor(root, userData).read()
    expect(relaunched.connections.some(c => c.id === ('box' as string))).toBe(false)
  })

  test('fields another writer added survive a save; a corrupt list is kept aside', async () => {
    const { root, userData } = scratch()
    const file = join(root, 'gateway-connections.json')
    writeJson(file, {
      version: 2,
      revision: 7,
      primary: 'local',
      importedFrom: { [userData]: { at: 1 } },
      disconnectedCloudMachines: [{ accountId: 'a', machineId: 'm' }],
      connections: [
        { id: 'local', kind: 'local', label: 'This device' },
        {
          id: 'c',
          kind: 'cloud',
          label: 'C',
          url: 'https://c.example',
          cloudAccountId: 'a',
          cloudMachineId: 'm',
          autoDiscovered: true,
        },
      ],
    })
    const store = storeFor(root, userData)
    await store.update(r => saveEntry(r, { id: 'c', kind: 'cloud', label: 'Renamed' }).registry)
    const doc = readJson(file)
    expect(doc['revision']).toBe(8)
    expect(doc['disconnectedCloudMachines']).toEqual([{ accountId: 'a', machineId: 'm' }])
    expect((doc['connections'] as Doc[])[1]).toEqual({
      id: 'c',
      kind: 'cloud',
      label: 'Renamed',
      url: 'https://c.example',
      authMode: 'oauth',
      cloudAccountId: 'a',
      cloudMachineId: 'm',
      autoDiscovered: true,
    })

    writeFileSync(file, '{"version": 2, "connections": [')
    const fresh = storeFor(root, userData)
    await fresh.update(r => saveEntry(r, { kind: 'ssh', label: 'Box', host: 'box.lan' }).registry)
    const aside = readdirSync(root).filter(name => name.startsWith('gateway-connections.json.corrupt-'))
    expect(aside).toHaveLength(1)
    expect(readFileSync(join(root, aside[0] ?? ''), 'utf8')).toBe('{"version": 2, "connections": [')
  })
})

/** The authorization step without a browser: follow the server's redirects to the loopback URL. */
const followRedirects: Authorize = async ({ url, redirectUri }) => {
  let next = url
  for (let hops = 0; hops < 5; hops += 1) {
    if (next.startsWith(redirectUri)) return next
    // oxlint-disable-next-line no-await-in-loop -- one hop at a time
    const response = await fetch(next, { redirect: 'manual' })
    const location = response.headers.get('location')
    if (location === null) return null
    next = new URL(location, next).href
  }
  return null
}

describe('OAuth against the stand-in servers', () => {
  test('only a verified Cloud dial waits out a cold start, and cancellation cuts off retries', async () => {
    const started = Promise.withResolvers<void>()
    const calls: string[] = []
    const host = Bun.serve({
      port: 0,
      hostname: '127.0.0.1',
      fetch(req) {
        const path = new URL(req.url).pathname
        calls.push(path)
        if (path === '/cancel/health') started.resolve()
        if (path === '/health' && calls.length > 1)
          return new Response('ready', { headers: { 'Hermes-Tickets': '1' } })
        if (path === '/api/ticket' && req.headers.get('Authorization') === 'Bearer verified')
          return Response.json({ ticket: 'single-use' })
        return new Response('waking', { status: 503 })
      },
    })
    try {
      const target = {
        url: 'http://127.0.0.1:' + host.port,
        kind: 'cloud',
        id: null,
        auth: 'oauth',
        token: '',
        agentId: 'owl',
        headers: {},
      } as const
      let exchanges = 0
      const verified = async () => {
        exchanges++
        return 'verified'
      }
      await remoteEndpoint(target, DEFAULT_PROFILE, async () => ({
        kind: 'reauth',
        message: 'Sign in',
        retryable: false,
      }))
      expect(calls).toHaveLength(0)
      const active = await remoteEndpoint(target, DEFAULT_PROFILE, verified)
      expect(active).toMatchObject({ token: 'single-use' })
      expect(calls).toEqual(['/health', '/health', '/api/ticket'])
      expect(exchanges).toBe(1)
      const denied = await remoteEndpoint(
        { ...target, kind: 'remote', url: target.url + '/remote' },
        DEFAULT_PROFILE,
        verified,
      )
      expect(denied).toMatchObject({ kind: 'unreachable' })
      const stop = new AbortController()
      const pending = remoteEndpoint(
        { ...target, url: target.url + '/cancel' },
        DEFAULT_PROFILE,
        verified,
        stop.signal,
      )
      await started.promise
      stop.abort()
      expect(await pending).toMatchObject({ kind: 'cloud-down' })
      expect(calls.slice(3)).toEqual(['/remote/health', '/cancel/health'])
    } finally {
      await host.stop(true)
    }
  })

  test('Cloud discovery retries one rejected login, verifies audience and invalidates in-flight listings at sign-out', async () => {
    const audiences: string[] = []
    const address = 'https://gateway.example/Research'
    let attempts = 0
    const server = startOAuthStandin({
      agents: () =>
        ++attempts === 1
          ? new Response('', { status: 401 })
          : Response.json({
              userId: 'u1',
              org: { id: 'lab' },
              agents: [{ id: 'owl', dashboardUrl: address, status: 'RUNNING' }],
            }),
      exchange: audience => {
        audiences.push(audience)
        return 'machine-only'
      },
    })
    try {
      const { root } = scratch()
      const key = { id: null, url: server.url }
      const tokens = new TokenStore(join(root, 'gateway-connection-tokens.json'))
      const signed = await signIn(portalFlow(server.url), followRedirects, { partition: 'p', title: 't' })
      if (!signed.ok) throw new Error(signed.message)
      await tokens.put(key, signed.set)
      const cloud = new CloudAccess(server.url, tokens)
      const read = await cloud.discover()
      expect(read().accountId).toBe('u1:lab')
      expect(server.refreshPosts).toHaveLength(1)
      expect(attempts).toBe(2)
      await expect(cloud.bearer(address.toLowerCase(), 'owl')).rejects.toThrow()
      await expect(cloud.bearer(address, 'wrong')).rejects.toThrow()
      expect(audiences).toEqual([])
      const issued = await Promise.all([cloud.bearer(address, 'owl'), cloud.bearer(address, 'owl')])
      expect(issued).toEqual(['machine-only', 'machine-only'])
      expect(audiences).toEqual(['agent:owl'])
      expect(readFileSync(tokens.file, 'utf8')).not.toContain('machine-only')
      await tokens.drop(key)
      expect(() => read()).toThrow()
      await expect(cloud.bearer(address, 'owl')).rejects.toBeInstanceOf(SignInAgain)
    } finally {
      server.stop()
    }
  })

  test('a gateway sign-in stores a bound set; racing refreshes POST the refresh token once', async () => {
    const server = startOAuthStandin({ expiresIn: 1 })
    try {
      const { root } = scratch()
      const outcome = await signIn(gatewayFlow(server.url), followRedirects, { partition: 'p', title: 't' })
      if (!outcome.ok) throw new Error(outcome.message)
      const key = { id: 'gw' as never, url: server.url }
      const file = join(root, 'gateway-connection-tokens.json')
      await new TokenStore(file).put(key, outcome.set)
      // Two app windows' worth of stores, both seeing the set expired, refresh at once.
      const rotate = (set: Parameters<ReturnType<typeof gatewayFlow>['rotate']>[0]) =>
        gatewayFlow(server.url).rotate(set)
      const [a, b] = await Promise.all([
        new TokenStore(file).fresh(key, set => set.refreshToken === outcome.set.refreshToken, rotate),
        new TokenStore(file).fresh(key, set => set.refreshToken === outcome.set.refreshToken, rotate),
      ])
      expect(server.refreshPosts).toEqual([outcome.set.refreshToken])
      expect(server.reused()).toBe(0)
      expect(a.accessToken).toBe(b.accessToken)
      expect(server.live.has(a.accessToken)).toBe(true)
      const stored = readJson(file)['tokens'] as Record<string, Doc>
      expect(stored['gw']?.['refreshing']).toBeUndefined()
      expect(stored['gw']?.['baseUrl']).toBe(server.url)
    } finally {
      server.stop()
    }
  })

  test('a refresh that died after its POST asks for a new sign-in and never re-sends the token', async () => {
    const server = startOAuthStandin()
    try {
      const { root } = scratch()
      const file = join(root, 'gateway-connection-tokens.json')
      const outcome = await signIn(gatewayFlow(server.url), followRedirects, { partition: 'p', title: 't' })
      if (!outcome.ok) throw new Error(outcome.message)
      const key = { id: 'gw' as never, url: server.url }
      await new TokenStore(file).put(key, outcome.set)
      // The process that POSTed died before its commit: its intent record is all that is left.
      let posted = false
      await expect(
        new TokenStore(file).fresh(
          key,
          () => true,
          async () => {
            posted = true
            await gatewayFlow(server.url).rotate(outcome.set)
            throw new Error('killed before the commit')
          },
        ),
      ).rejects.toBeInstanceOf(SignInAgain)
      expect(posted).toBe(true)
      expect(server.refreshPosts).toHaveLength(1)
      await expect(
        new TokenStore(file).fresh(
          key,
          () => true,
          set => gatewayFlow(server.url).rotate(set),
        ),
      ).rejects.toBeInstanceOf(SignInAgain)
      expect(server.refreshPosts).toHaveLength(1)
      expect(server.reused()).toBe(0)
      expect(new TokenStore(file).get(key)).toBeNull()
    } finally {
      server.stop()
    }
  })

  test('Hermes Cloud: portal sign-in, then a machine bearer by token exchange', async () => {
    const server = startOAuthStandin()
    try {
      const outcome = await signIn(portalFlow(server.url), followRedirects, { partition: 'p', title: 't' })
      if (!outcome.ok) throw new Error(outcome.message)
      expect(outcome.set.provider).toBe('hermes-desktop')
      expect(stale(outcome.set)).toBe(false)
      const bearer = await exchangeForAgent(server.url, outcome.set.accessToken, 'machine-1')
      expect(bearer.accessToken.startsWith('agent-agent:machine-1-')).toBe(true)
      expect(bearer.refreshToken).toBe('')
      const denied = await signIn(
        portalFlow(server.url),
        async ({ redirectUri }) => `${redirectUri}?error=access_denied&state=forged`,
        { partition: 'p', title: 't' },
      )
      expect(denied).toEqual({
        ok: false,
        cancelled: false,
        message: 'The sign-in answered with the wrong state; try again.',
      })
    } finally {
      server.stop()
    }
  })
})

const tunnels = (children: ChildRegistry, env: NodeJS.ProcessEnv) =>
  new SshTunnels({
    children,
    log: silent,
    env,
    options: { command: join(FIXTURE, 'ssh'), connectTimeoutS: 5, forwardTimeoutS: 10 },
  })

describe('SSH with the stand-in client', () => {
  const target = {
    host: 'box.test',
    user: 'alice',
    port: 2222,
    keyPath: null,
    remoteHermesPath: null,
    remoteProfile: null,
  }

  test('attach on the host, a forward that answers, and nothing left after the drain', async () => {
    const { dir } = scratch()
    const standin = join(dir, 'standin')
    const env = { ...process.env, PATH: `${FIXTURE}:${process.env['PATH'] ?? ''}`, STANDIN_DIR: standin }
    const children = new ChildRegistry(nodeSpawner)
    try {
      const endpoint = await tunnels(children, env).open('box' as never, target, 'default' as ProfileId)
      if (isFailure(endpoint)) throw new Error(endpoint.message)
      const remote = JSON.parse(readFileSync(join(standin, 'remote', 'backend-default.json'), 'utf8')) as {
        port: number
        token: string
        pid: number
      }
      expect(endpoint.token).toBe(remote.token)
      expect(new URL(endpoint.httpOrigin).port).not.toBe(String(remote.port))
      const health = await fetch(`${endpoint.httpOrigin}/health`)
      expect(health.status).toBe(200)
      const runs = readdirSync(standin)
        .filter(name => name.startsWith('ssh-'))
        .map(
          name => JSON.parse(readFileSync(join(standin, name), 'utf8')) as { mode: string; args: string[] },
        )
      const ensure = runs.find(r => r.mode === 'exec')
      expect(ensure?.args).toEqual(
        expect.arrayContaining([
          'BatchMode=yes',
          'StrictHostKeyChecking=accept-new',
          '-p',
          '2222',
          '-l',
          'alice',
          'box.test',
          '--',
          'hermes',
          'gateway',
          'attach',
          '--start',
          '--json',
        ]),
      )
      expect(children.size).toBe(1)
      const forward = children.list()[0]?.process.pid ?? -1
      await children.drain()
      expect(existsSync(`/proc/${forward}`)).toBe(false)
      process.kill(remote.pid, 'SIGKILL')
    } finally {
      await children.drain()
    }
  }, 30_000)

  // main 74411 / remote-lifecycle.ts locateHermes: `ssh host cmd` runs with a non-login PATH that
  // misses the installer's per-user location; a blank Hermes path still finds it there.
  test('a host whose Hermes is only in ~/.local/bin attaches; a host without one names the install', async () => {
    const { dir } = scratch()
    const standin = join(dir, 'standin')
    const home = join(dir, 'host-home')
    const bin = join(dir, 'bin')
    mkdirSync(bin, { recursive: true })
    // The host's PATH has bun (the stand-ins run on it) and nothing named hermes.
    symlinkSync(process.execPath, join(bin, 'bun'))
    const env = { PATH: `${bin}:/usr/bin:/bin`, STANDIN_DIR: standin, HOME: home }
    const children = new ChildRegistry(nodeSpawner)
    try {
      const missing = await tunnels(children, env).ensure(target, DEFAULT_PROFILE)
      expect(missing).toEqual({
        kind: 'host-not-installed',
        message:
          'Hermes is not installed on alice@box.test. Install it there (curl -fsSL https://hermes-agent.nousresearch.com/install.sh | sh) or set the Hermes path.',
        retryable: true,
      })
      const wrong = await tunnels(children, env).ensure(
        { ...target, remoteHermesPath: '/opt/none/hermes' },
        DEFAULT_PROFILE,
      )
      expect(wrong).toMatchObject({ kind: 'host-not-installed' })
      expect(isFailure(wrong) && wrong.message).toContain('"/opt/none/hermes"')
      mkdirSync(join(home, '.local', 'bin'), { recursive: true })
      writeFileSync(
        join(home, '.local', 'bin', 'hermes'),
        `#!/bin/sh\nexec '${join(FIXTURE, 'hermes')}' "$@"\n`,
        {
          mode: 0o755,
        },
      )
      const found = await tunnels(children, env).ensure(target, DEFAULT_PROFILE)
      if (isFailure(found)) throw new Error(found.message)
      const remote = JSON.parse(readFileSync(join(standin, 'remote', 'backend-default.json'), 'utf8')) as {
        token: string
        pid: number
      }
      expect(found.token).toBe(remote.token)
      process.kill(remote.pid, 'SIGKILL')
    } finally {
      await children.drain()
    }
  }, 30_000)

  test('device shells opened from a URL gateway do not inherit Desktop routing or bearer secrets', () => {
    const env = terminalEnv(
      {
        PATH: '/bin',
        HERMES_DESKTOP_REMOTE_URL: 'https://example.invalid/agent',
        HERMES_DESKTOP_REMOTE_TOKEN: 'synthetic',
      },
      'linux',
      '1',
    )
    expect(env['PATH']).toBe('/bin')
    expect(env['HERMES_DESKTOP_REMOTE_URL']).toBeUndefined()
    expect(env['HERMES_DESKTOP_REMOTE_TOKEN']).toBeUndefined()
  })

  test('only an attached SSH profile can open a shell, a lost forward retires even unattached PTYs', async () => {
    const { dir } = scratch()
    const standin = join(dir, 'standin')
    const children = new ChildRegistry(nodeSpawner)
    const ssh = tunnels(children, {
      PATH: `${FIXTURE}:${process.env['PATH'] ?? ''}`,
      STANDIN_DIR: standin,
      HOME: dir,
      OPENAI_API_KEY: 'never-in-pty',
      HERMES_DESKTOP_REMOTE_TOKEN: 'never-in-pty',
    })
    const id = 'box' as never
    const messages: ToHost[] = []
    const exits: string[] = []
    let receive: (message: FromHost) => void = silent.flush
    const sessions = new Terminals({
      children,
      log: silent,
      home: dir,
      launch: () => {
        const child = children.list()[0]
        if (!child) throw new Error('expected a running forward')
        return {
          child,
          port: {
            onMessage: fn => {
              receive = fn
            },
            post: msg => {
              messages.push(msg)
              if (msg.type === 'kill') receive({ type: 'killed', id: msg.id })
            },
          },
        }
      },
      shell: () => {
        throw new Error('must not fall back to local')
      },
      env: () => {
        throw new Error('must not use local environment')
      },
      output: () => {
        throw new Error('stale output')
      },
      exited: (_, exit) => exits.push(exit.signal ?? ''),
    })
    const cwd = "/project user's notes; echo $(pwd)"
    const request = { cols: 80, rows: 24, cwd }
    try {
      expect(ssh.terminal(id, DEFAULT_PROFILE, cwd)).toBeNull()
      const endpoint = await ssh.open(id, target, DEFAULT_PROFILE)
      if (isFailure(endpoint)) throw new Error(endpoint.message)
      expect(ssh.terminal(id, 'work' as ProfileId, cwd)).toBeNull()
      expect(ssh.terminal('other' as never, DEFAULT_PROFILE, cwd)).toBeNull()
      expect(ssh.terminal(id, DEFAULT_PROFILE, '../bad')).toBeNull()
      expect(ssh.terminal(id, DEFAULT_PROFILE, '/bad\npath')).toBeNull()
      const owned = ssh.terminal(id, DEFAULT_PROFILE, cwd)
      if (!owned) throw new Error('missing SSH shell')
      const launched = sessions.start(2, request, owned)
      const start = messages[0]
      if (start?.type !== 'start') throw new Error('missing PTY')
      expect(start.file).toBe(join(FIXTURE, 'ssh'))
      expect(start.cwd).toBe(dir)
      expect(start.args).toEqual(
        expect.arrayContaining(['StrictHostKeyChecking=yes', 'ForwardAgent=no', '-tt', 'alice', '2222']),
      )
      expect(start.args.slice(-3)).toEqual([
        '--',
        'box.test',
        "cd '/project user'\\''s notes; echo $(pwd)' && exec \"$SHELL\" -l",
      ])
      expect(JSON.stringify(start)).not.toContain('never-in-pty')
      expect(JSON.stringify(start)).not.toContain(endpoint.token)
      receive({ type: 'started', id: start.id, pid: process.pid })
      expect(await launched).toEqual({ ok: true, id: start.id, shell: 'ssh', cwd })
      expect(await sessions.cwd(2, start.id)).toBeNull()
      receive({ type: 'data', id: start.id, data: 'discard this' })
      const pending = sessions.start(2, request, owned)
      ssh.closeExcept(null)
      // A switch must retire the old process before the OS even reports forward exit.
      expect(owned.signal.aborted).toBe(true)
      expect(await pending).toMatchObject({ ok: false })
      expect(ssh.terminal(id, DEFAULT_PROFILE, cwd)).toBeNull()
      expect(await sessions.start(2, request, owned)).toMatchObject({ ok: false })
      sessions.write(2, start.id, 'stale')
      sessions.attach(2, start.id)
      expect(exits).toEqual(['disconnected'])
      expect(messages.map(message => message.type)).toEqual(['start', 'start', 'kill', 'kill'])
      expect(sessions.size).toBe(0)
    } finally {
      await sessions.close()
      await children.drain()
      const file = join(standin, 'remote', 'backend-default.json')
      if (existsSync(file))
        process.kill((JSON.parse(readFileSync(file, 'utf8')) as { pid: number }).pid, 'SIGKILL')
    }
  }, 30_000)

  test('a changed host key and refused credentials are named as such', async () => {
    const { dir } = scratch()
    const base = {
      ...process.env,
      PATH: `${FIXTURE}:${process.env['PATH'] ?? ''}`,
      STANDIN_DIR: join(dir, 'standin'),
    }
    const children = new ChildRegistry(nodeSpawner)
    const hostKey = await tunnels(children, { ...base, STANDIN_SSH_FAIL: 'host-key' }).ensure(
      target,
      'default' as ProfileId,
    )
    expect(hostKey).toMatchObject({ kind: 'host-key-changed', retryable: false })
    expect(isFailure(hostKey) && hostKey.message.includes('ssh-keygen -R box.test')).toBe(true)
    const auth = await tunnels(children, { ...base, STANDIN_SSH_FAIL: 'auth' }).ensure(
      target,
      'default' as ProfileId,
    )
    expect(auth).toMatchObject({ kind: 'ssh-auth' })
    const missing = await new SshTunnels({
      children,
      log: silent,
      env: base,
      options: { command: join(dir, 'no-such-ssh'), connectTimeoutS: 5, forwardTimeoutS: 5 },
    }).ensure(target, 'default' as ProfileId)
    expect(missing).toMatchObject({ kind: 'ssh-client', retryable: false })
  }, 30_000)

  test('host aliases come from ~/.ssh/config and its Includes, without patterns', () => {
    const { dir } = scratch()
    mkdirSync(join(dir, '.ssh', 'conf.d'), { recursive: true })
    writeFileSync(
      join(dir, '.ssh', 'config'),
      'Host homelab work\n  HostName 10.0.0.5\nHost *.internal !bad\nInclude conf.d/*.conf\nHost homelab\n',
    )
    writeFileSync(join(dir, '.ssh', 'conf.d', 'a.conf'), 'Host = box\nHost pi?\n')
    writeFileSync(join(dir, '.ssh', 'conf.d', 'b.conf'), '# Host commented\nHost nas\n')
    expect(sshHosts(dir)).toEqual(['homelab', 'work', 'box', 'nas'])
    expect(sshHosts(join(dir, 'nowhere'))).toEqual([])
  })

  test('SSH defaults follow included files, ignore Match exec and keep host overrides', () => {
    const { dir } = scratch()
    mkdirSync(join(dir, '.ssh', 'conf d'), { recursive: true })
    writeFileSync(
      join(dir, '.ssh', 'config'),
      'Include "conf d/*.conf" # local aliases\nHost * !desk\n User bob\n Port 2209\n',
    )
    writeFileSync(
      join(dir, '.ssh', 'conf d', 'a.conf'),
      'Include config\nMatch exec "invalid-command"\n User wrong\nHost = desk # workstation\n User alice\n' +
        ' IdentityFile "~/.ssh/key one"\n IdentityFile ~/.ssh/second\nHost des?\n Port 2203\n',
    )
    expect(sshHosts(dir)).toEqual(['desk'])
    expect(sshDefaults(dir, 'desk')).toEqual({ user: 'alice', port: 2203, keyPath: '~/.ssh/key one' })
    expect(sshDefaults(dir, 'custom@desk:8822')).toEqual({
      user: 'custom',
      port: 8822,
      keyPath: '~/.ssh/key one',
    })
    expect(sshDefaults(dir, 'box')).toEqual({ user: 'bob', port: 2209, keyPath: null })
    expect(sshDefaults(dir, '-invalid')).toEqual({ user: null, port: null, keyPath: null })
  })
})

test('startup repair cannot import or rewrite a changed gateway document before validation', async () => {
  const { root, userData } = scratch()
  let opened = 0
  const store = new ConnectionStore({
    root,
    userData,
    log: () => {},
    decrypt: secret => {
      opened++
      return decrypt(secret)
    },
  })
  await store.read()
  writeJson(join(userData, 'connections.json'), {
    version: 2,
    primary: 'saved',
    connections: [
      {
        id: 'saved',
        kind: 'remote',
        label: 'Prior',
        authMode: 'token',
        url: 'https://prior.example',
        token: sealed('legacy'),
      },
    ],
  })
  const file = join(root, 'gateway-connections.json')
  for (const replacement of ['{incomplete', '{"version":2,"connections":[]}']) {
    writeFileSync(file, replacement)
    let checked = false
    await expect(
      store.update(registry => {
        checked = true
        return registry
      }, 'repair'),
    ).rejects.toThrow('connection list')
    expect(checked).toBe(false)
    expect(opened).toBe(0)
    expect(readFileSync(file, 'utf8')).toBe(replacement)
  }
})
