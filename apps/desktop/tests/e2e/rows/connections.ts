import { expect } from 'bun:test'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import type { ConnectionsResult, ConnectionsView } from '@hermes/desktop-ipc'
import type { Driver } from '../harness.ts'
import { until } from '../harness.ts'
import type { Rows } from '../rows.ts'

const GATEWAY = { kind: 'remote', label: 'Row gateway', url: 'http://127.0.0.1:9', token: 'row-token' }

const ok = (result: ConnectionsResult): ConnectionsView => {
  if (!result.ok) throw new Error(result.message)
  return result.view
}

/**
 * The saved list on the app every row shares (no saved connections, the local stand-in backend).
 * Sign-ins against real stand-in servers, SSH and the old files run in `connections.test.ts`.
 */
export const connectionsRows = (d: () => Driver): Rows => ({
  // The update itself runs against an SSH stand-in in connections.test.ts.
  'connections.updateManaged': async () => {
    expect(await d().invoke('connections.updateManaged', { id: 'local' })).toMatchObject({
      connectionId: 'local',
      ok: false,
      outcome: 'refused',
      scopes: [],
    })
    expect(await d().refused('connections.updateManaged', { id: 'local', force: true })).toContain(
      'unknown key',
    )
  },
  'connections.list': async () => {
    const view = await d().invoke<ConnectionsView>('connections.list')
    expect(view.primary).toBe('local')
    expect(view.override).toBeNull()
    expect(view.connections.map(c => [c.id, c.kind, c.label])).toEqual([['local', 'local', 'This device']])
    expect(view.cloud.signedIn).toBe(false)
  },
  'connections.authentication': async () => {
    const seen: string[] = []
    const server = Bun.serve({
      hostname: '127.0.0.1',
      port: 0,
      fetch(request) {
        const url = new URL(request.url)
        seen.push(url.pathname + url.search)
        if (request.headers.has('authorization') || request.headers.has('cookie'))
          return new Response('unexpected secret', { status: 403 })
        if (url.pathname === '/lab/api/status')
          return Response.json({ auth_required: false, version: '1.2', unrelated: 'never expose this' })
        if (url.pathname === '/moved/api/status')
          return Response.redirect(new URL('/lab/api/status', url).href, 302)
        return new Response(null, { status: 404 })
      },
    })
    try {
      const base = 'http://127.0.0.1:' + server.port
      const read = (url: string) => d().invoke('connections.authentication', url)
      expect(await read(base + '/lab/?key=not-sent#ignored')).toEqual({
        baseUrl: base + '/lab',
        authMode: 'token',
        provider: null,
        version: '1.2',
      })
      expect(await read(base + '/moved')).toBeNull()
      expect(await read(base.replace('://', '://u:p@'))).toBeNull()
      expect(seen.filter(path => path.startsWith('/lab'))).toEqual(['/lab/api/status'])
      expect(
        await d().refused('connections.authentication', { url: base, token: 'not accepted' }),
      ).toBeTruthy()
    } finally {
      await server.stop(true)
    }
  },
  'connections.recover': async () => {
    const before = await d().invoke<ConnectionsView>('connections.list')
    expect(before.canRecover).toBe(false)
    expect(ok(await d().invoke<ConnectionsResult>('connections.recover'))).toEqual(before)
    expect(await d().refused('connections.recover', { secret: 'not accepted' })).toBeTruthy()
  },
  'connections.save': async () => {
    const view = ok(await d().invoke<ConnectionsResult>('connections.save', GATEWAY))
    expect(view.connections.find(c => c.id === 'row-gateway')).toMatchObject({
      kind: 'remote',
      url: 'http://127.0.0.1:9',
      authMode: 'token',
      tokenSet: true,
    })
    // The machine's list, beside the root Hermes home, holds it with the token; the renderer never sees it.
    const doc = JSON.parse(readFileSync(join(d().app.home, 'gateway-connections.json'), 'utf8')) as {
      connections: { id: string; token?: unknown }[]
    }
    expect(doc.connections.find(c => c.id === 'row-gateway')?.token).toEqual({
      encoding: 'plain',
      value: 'row-token',
    })
    expect(JSON.stringify(view)).not.toContain('row-token')
    const clash = await d().invoke<ConnectionsResult>('connections.save', {
      ...GATEWAY,
      label: 'row GATEWAY ',
    })
    expect(clash).toEqual({
      ok: false,
      message: 'A connection named "Row gateway" already exists. Names must be unique.',
    })
    expect(await d().refused('connections.save', { ...GATEWAY, password: 'x' })).toContain('unknown key')
  },
  'connections.changed': async () => {
    const seen = (await d().pushes('connections.changed')) as ConnectionsView[]
    expect(seen.some(v => v.connections.some(c => c.id === 'row-gateway'))).toBe(true)
  },
  'connections.setPrimary': async () => {
    expect(
      ok(await d().invoke<ConnectionsResult>('connections.setPrimary', { id: 'row-gateway' })).primary,
    ).toBe('row-gateway')
    // The window's backend follows the primary: nothing answers there.
    await until(
      async () =>
        ((await d().pushes('backend.changed')) as { state: string; failure?: { kind: string } }[]).some(
          s => s.state === 'failed' && s.failure?.kind === 'unreachable',
        ) || null,
      10_000,
      'the backend to follow the primary',
    )
    expect(ok(await d().invoke<ConnectionsResult>('connections.setPrimary', { id: 'local' })).primary).toBe(
      'local',
    )
    await until(
      async () => ((await d().invoke<{ state: string }>('backend.status')).state === 'ready' ? true : null),
      20_000,
      'the local backend again',
    )
    // "Save for next restart": the list changes, this launch stays on the backend it has.
    const failures = async (): Promise<number> =>
      ((await d().pushes('backend.changed')) as { state: string }[]).filter(s => s.state === 'failed').length
    const before = await failures()
    expect(
      ok(await d().invoke<ConnectionsResult>('connections.setPrimary', { id: 'row-gateway', now: false }))
        .primary,
    ).toBe('row-gateway')
    await Bun.sleep(1500)
    expect(await failures()).toBe(before)
    expect((await d().invoke<{ state: string }>('backend.status')).state).toBe('ready')
    expect((await d().invoke<{ ok: boolean }>('backend.connect', {})).ok).toBe(true)
    expect(ok(await d().invoke<ConnectionsResult>('connections.setPrimary', { id: 'local' })).primary).toBe(
      'local',
    )
    const missing = await d().invoke<ConnectionsResult>('connections.setPrimary', { id: 'nope' })
    expect(missing).toEqual({ ok: false, message: 'That connection is no longer saved.' })
  },
  'connections.dial': async () => {
    // A relay into another machine's backends: bots.e2e.test.ts. This computer's own gateway is never dialed this
    // way (it is reached as the active connection only, so relaying never starts it), nor a connection not saved.
    expect(await d().invoke('connections.dial', { id: 'local', profile: 'default' })).toMatchObject({
      ok: false,
      failure: {
        kind: 'start-failed',
        message: "This computer's gateway is reached as the active connection only.",
      },
    })
    expect(await d().invoke('connections.dial', { id: 'nope', profile: 'default' })).toMatchObject({
      ok: false,
      failure: { kind: 'start-failed', message: 'That connection is no longer saved.' },
    })
  },
  'connections.test': async () => {
    expect(await d().invoke('connections.test', { id: 'local' })).toEqual({ ok: true })
    expect(await d().invoke('connections.test', { id: 'row-gateway' })).toMatchObject({
      ok: false,
      failure: { kind: 'unreachable' },
    })
    const draft = { ...GATEWAY, label: 'Unsaved', url: 'http://127.0.0.1:8' }
    expect(await d().invoke('connections.test', { draft })).toMatchObject({ ok: false })
    const view = await d().invoke<ConnectionsView>('connections.list')
    expect(view.connections.some(c => c.label === draft.label)).toBe(false)
  },
  'connections.select': async () => {
    const view = ok(await d().invoke<ConnectionsResult>('connections.select', { id: 'local' }))
    expect(view.active).toBe('local')
    expect(view.primary).toBe('local')
    expect(await d().invoke('connections.select', { id: 'missing' })).toMatchObject({ ok: false })
  },
  'connections.launchMode': async () => {
    for (const mode of ['last-used', 'primary'] as const) {
      const view = ok(await d().invoke<ConnectionsResult>('connections.launchMode', mode))
      expect(view.launchMode).toBe(mode)
    }
  },
  'connections.signIn': async () => {
    expect(await d().invoke('connections.signIn', { id: 'local' })).toEqual({
      ok: false,
      cancelled: false,
      message: 'This connection does not use a sign-in.',
    })
  },
  'connections.signOut': async () => {
    const view = await d().invoke<ConnectionsView>('connections.signOut', { id: 'row-gateway' })
    expect(view.connections.find(c => c.id === 'row-gateway')?.signedIn).toBe(false)
  },
  'connections.remove': async () => {
    const view = ok(await d().invoke<ConnectionsResult>('connections.remove', { id: 'row-gateway' }))
    expect(view.connections.map(c => c.id)).toEqual(['local'])
    expect(await d().invoke('connections.remove', { id: 'local' })).toEqual({
      ok: false,
      message: 'This device cannot be removed.',
    })
  },
  'connections.sshHosts': async () => {
    expect(Array.isArray(await d().invoke('connections.sshHosts'))).toBe(true)
  },
  'connections.sshResolve': async () => {
    expect(await d().invoke('connections.sshResolve', 'alice@fixture.invalid:2222')).toMatchObject({
      user: 'alice',
      port: 2222,
    })
    expect(await d().refused('connections.sshResolve', '')).toBeTruthy()
  },
  'cloud.transfer': async () => {
    const target = { accountId: 'user:team', machineId: 'owl' }
    expect(await d().invoke('cloud.transfer', { accountId: target.accountId, kind: 'status' })).toMatchObject(
      { phase: 'idle' },
    )
    expect(await d().invoke('cloud.transfer', { ...target, kind: 'undo', confirmed: true })).toMatchObject({
      phase: 'failed',
    })
    expect(
      await d().refused('cloud.transfer', {
        ...target,
        kind: 'start',
        profile: 'default',
        confirmed: true,
        archive: '../private.zip',
      }),
    ).toContain('does not match')
  },
  'cloud.signIn': async () => {
    // Covered by connections.test.ts, against the stand-in portal.
  },
  'cloud.signOut': async () => {
    expect((await d().invoke<ConnectionsView>('cloud.signOut')).cloud.signedIn).toBe(false)
  },
  'cloud.discover': async () => {
    expect(await d().invoke('cloud.discover')).toMatchObject({ ok: false })
  },
  'cloud.reconnect': async () => {
    expect(await d().invoke('cloud.reconnect', { accountId: 'user:team', machineId: 'owl' })).toMatchObject({
      ok: false,
    })
    expect(
      await d().refused('cloud.reconnect', {
        accountId: 'user:team',
        machineId: 'owl',
        url: 'https://unlisted.invalid',
      }),
    ).toContain('unknown key')
  },
})
