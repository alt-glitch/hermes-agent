/**
 * Reaching a backend the way users do, end to end with stand-ins:
 *
 * - an existing user's v1 `connection.json` naming a remote gateway (the stand-in backend served
 *   on its own) is imported and dialed; a change another writer makes to the list reaches the
 *   window; `--local` overrides the list for one launch, and `HERMES_DESKTOP_REMOTE_URL` both;
 * - an SSH host (the stand-in `ssh` runs the host's `gateway ensure` here and serves the forward):
 *   the renderer dials the forwarded port with the host backend's token, and quitting leaves no
 *   ssh process; a changed host key is a failure that stays until the user retries;
 * - a remote gateway with OAuth and Hermes Cloud: the sign-in window completes against the
 *   stand-in OAuth server, the backend becomes ready with the signed-in token, sign-out forgets it.
 */

import { afterEach, describe, expect, test } from 'bun:test'
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import type { ConnectionsView, ManagedUpdateResult, SignInResult } from '@hermes/desktop-ipc'
import { alive, App, describeProcess, Driver, FIXTURE, stopStandins, TMP, until } from './harness.ts'
import type { Page } from './harness.ts'
import { saveEntry } from '../../main/connections/registry.ts'
import { ConnectionStore } from '../../main/connections/store.ts'
import { startOAuthStandin } from './fixture/oauth-standin.ts'

interface Connect {
  ok: boolean
  connection: { wsUrl: string; httpOrigin: string; token: string }
  failure: { kind: string; message: string; retryable: boolean }
}

const cleanups: (() => Promise<void> | void)[] = []
afterEach(async () => {
  for (const cleanup of cleanups.splice(0).toReversed()) await cleanup()
})

function scratch(): string {
  mkdirSync(TMP, { recursive: true })
  const dir = mkdtempSync(join(TMP, 'e2e-conn-'))
  mkdirSync(join(dir, 'home'), { recursive: true })
  mkdirSync(join(dir, 'user-data'), { recursive: true })
  cleanups.push(() => rmSync(dir, { recursive: true, force: true }))
  return dir
}

async function launch(
  options: Parameters<typeof App.launch>[0],
): Promise<{ app: App; d: Driver; page: Page }> {
  const app = await App.launch(options)
  cleanups.push(async () => {
    await app.kill()
    stopStandins(app.dir)
    // The SSH host's backend, which the stand-in ssh started under standin/remote.
    const remote = join(app.dir, 'standin', 'remote')
    for (const name of existsSync(remote) ? readdirSync(remote) : []) {
      if (!name.startsWith('backend-')) continue
      try {
        process.kill((JSON.parse(readFileSync(join(remote, name), 'utf8')) as { pid: number }).pid, 'SIGKILL')
      } catch {
        // Already gone.
      }
    }
  })
  const page = await app.firstPage()
  return { app, d: new Driver(app, page), page }
}

async function quit(app: App, page: Page): Promise<void> {
  await page.evalEnding(`window.hermes.send('app.quit')`)
  expect(await app.exited).toBe(0)
}

/** Whether `pid` started its own session (setsid: a daemon, detached from whoever started it). */
const leadsSession = (pid: number): boolean => {
  try {
    const stat = readFileSync(`/proc/${pid}/stat`, 'utf8')
    return Number(stat.slice(stat.lastIndexOf(')') + 2).split(' ')[3]) === pid
  } catch {
    return false
  }
}

/** A process's full argument list (describeProcess shortens it). */
const commandLine = (pid: number): string[] => {
  try {
    return readFileSync(`/proc/${pid}/cmdline`, 'utf8').split('\0')
  } catch {
    return []
  }
}

/** The renderer's own dial: rpc's subprotocols, one ping. */
const ping = (page: Page, wsUrl: string, token: string): Promise<string> =>
  page.eval<string>(`new Promise((resolve, reject) => {
    const ws = new WebSocket(${JSON.stringify(wsUrl)}, ['hermes.wire.v1', 'hermes.token.' + ${JSON.stringify(token)}])
    ws.onopen = () => ws.send('ping')
    ws.onmessage = e => { resolve(String(e.data)); ws.close() }
    ws.onerror = () => reject(new Error('websocket failed'))
  })`)

/** A remote gateway: the stand-in backend served on its own, as on another machine. */
async function remoteGateway(dir: string): Promise<{ url: string; token: string }> {
  const state = join(dir, 'remote-gateway.json')
  const token = crypto.randomUUID()
  const child = Bun.spawn(
    [process.execPath, '--no-install', join(FIXTURE, 'standin.ts'), 'serve', state, token],
    {
      stdio: ['ignore', 'ignore', 'ignore'],
    },
  )
  cleanups.push(() => child.kill('SIGKILL'))
  const { port } = await until(
    () => (existsSync(state) ? (JSON.parse(readFileSync(state, 'utf8')) as { port: number }) : null),
    10_000,
    'the remote gateway',
  )
  return { url: `http://127.0.0.1:${port}`, token }
}

const writeList = (dir: string, connections: unknown[], primary: string): void =>
  writeFileSync(
    join(dir, 'home', 'gateway-connections.json'),
    JSON.stringify({
      version: 2,
      primary,
      connections: [{ id: 'local', kind: 'local', label: 'This device' }, ...connections],
    }),
  )

describe('connections', () => {
  test('an old connection.json gateway is dialed; --local and the environment override it', async () => {
    const dir = scratch()
    const remote = await remoteGateway(dir)
    writeFileSync(
      join(dir, 'user-data', 'connection.json'),
      JSON.stringify({
        mode: 'remote',
        remote: { url: remote.url, authMode: 'token', token: { encoding: 'plain', value: remote.token } },
      }),
    )
    const first = await launch({ dir })
    const result = await first.d.invoke<Connect>('backend.connect', {})
    expect(result.ok).toBe(true)
    expect(result.connection.wsUrl).toBe(`${remote.url.replace('http', 'ws')}/api/ws`)
    expect(result.connection.token).toBe(remote.token)
    expect(await ping(first.page, result.connection.wsUrl, result.connection.token)).toBe('pong')
    expect(await first.d.invoke('backend.status')).toMatchObject({ state: 'ready', target: 'remote' })
    const view = await first.d.invoke<ConnectionsView>('connections.list')
    expect(view.connections.find(c => c.id === view.primary)?.url).toBe(remote.url)
    // Another writer of the machine's list (the Web app, the CLI) adds an entry: the window hears of it.
    await new ConnectionStore({
      root: join(dir, 'home'),
      userData: join(dir, 'other-user-data'),
      decrypt: () => '',
      log: () => undefined,
    }).update(
      registry => saveEntry(registry, { kind: 'ssh', label: 'From the Web app', host: 'nas.lan' }).registry,
    )
    await until(
      async () =>
        ((await first.d.pushes('connections.changed')) as ConnectionsView[]).some(v =>
          v.connections.some(c => c.label === 'From the Web app'),
        ) || null,
      10_000,
      'the change another writer made',
    )
    await quit(first.app, first.page)

    const local = await launch({ dir, args: ['--local'] })
    const onLocal = await local.d.invoke<Connect>('backend.connect', {})
    expect(onLocal.ok).toBe(true)
    expect(onLocal.connection.token).not.toBe(remote.token)
    expect((await local.d.invoke<ConnectionsView>('connections.list')).override).toBe('local')
    await quit(local.app, local.page)

    const env = await launch({
      dir,
      args: ['--local'],
      env: { HERMES_DESKTOP_REMOTE_URL: `${remote.url}/`, HERMES_DESKTOP_REMOTE_TOKEN: remote.token },
    })
    const onEnv = await env.d.invoke<Connect>('backend.connect', {})
    expect(onEnv.connection.token).toBe(remote.token)
    expect((await env.d.invoke<ConnectionsView>('connections.list')).override).toBe('env')
    await quit(env.app, env.page)
  }, 90_000)

  test('an SSH host: the forwarded backend answers, and quitting stops every ssh process', async () => {
    const dir = scratch()
    writeList(dir, [{ id: 'box', kind: 'ssh', label: 'Box', host: 'alice@box.test' }], 'box')
    const { app, d, page } = await launch({ dir, env: { PATH: `${FIXTURE}:${process.env['PATH'] ?? ''}` } })
    const result = await d.invoke<Connect>('backend.connect', {})
    if (!result.ok) throw new Error(result.failure.message)
    const host = JSON.parse(readFileSync(join(dir, 'standin', 'remote', 'backend-default.json'), 'utf8')) as {
      port: number
      token: string
    }
    expect(result.connection.token).toBe(host.token)
    expect(new URL(result.connection.httpOrigin).port).not.toBe(String(host.port))
    expect(await ping(page, result.connection.wsUrl, result.connection.token)).toBe('pong')
    expect(await d.invoke('backend.status')).toMatchObject({ state: 'ready', target: 'ssh' })
    const forwards = app
      .descendants()
      .filter(
        pid => commandLine(pid).some(a => a.endsWith('ssh-standin.ts')) && commandLine(pid).includes('-L'),
      )
    expect(forwards.length).toBeGreaterThan(0)
    await quit(app, page)
    await until(
      () => (forwards.some(alive) ? null : true),
      5000,
      `the ssh forward to stop (${forwards.filter(alive).map(describeProcess).join('; ')})`,
    )
  }, 60_000)

  // A test's teardown kills the app rather than quitting it: what it started must go with it. A
  // SIGKILL to the main process alone left the GPU and network helpers and the ssh stand-ins running.
  test('an app killed while it holds an SSH forward leaves no process of its own behind', async () => {
    const dir = scratch()
    writeList(dir, [{ id: 'box', kind: 'ssh', label: 'Box', host: 'alice@box.test' }], 'box')
    const { app, d } = await launch({ dir, env: { PATH: `${FIXTURE}:${process.env['PATH'] ?? ''}` } })
    const result = await d.invoke<Connect>('backend.connect', {})
    if (!result.ok) throw new Error(result.failure.message)
    // Not a backend that detached itself on purpose (it leads its own session, as the real gateway does).
    const own = () => app.descendants().filter(pid => !leadsSession(pid))
    // Chromium starts its GPU helper a moment after the window (and may write its arguments back as
    // one string): wait for it, so the kill below has it to reap.
    const started = await until(
      () => {
        const pids = own()
        return pids.some(pid => commandLine(pid).join(' ').includes('--type=gpu-process')) ? pids : null
      },
      10_000,
      "Chromium's GPU helper",
    )
    expect(started.some(pid => commandLine(pid).some(a => a.endsWith('ssh-standin.ts')))).toBe(true)
    await app.kill()
    await until(
      () => (started.some(alive) ? null : true),
      5000,
      `every process the app started to stop (${started.filter(alive).map(describeProcess).join('; ')})`,
    )
  }, 60_000)

  test("the browser reaches an SSH host's localhost through a forward; a URL gateway keeps the address", async () => {
    const dir = scratch()
    // The host's dev server (the stand-in host is this machine, so it listens here).
    const dev = Bun.serve({
      port: 0,
      hostname: '127.0.0.1',
      fetch: request => new Response(`dev ${new URL(request.url).pathname}`),
    })
    cleanups.push(() => dev.stop(true))
    writeList(
      dir,
      [
        { id: 'box', kind: 'ssh', label: 'Box', host: 'alice@box.test' },
        { id: 'gw', kind: 'remote', label: 'GW', url: 'http://127.0.0.1:9', authMode: 'token' },
      ],
      'box',
    )
    const { app, d, page } = await launch({ dir, env: { PATH: `${FIXTURE}:${process.env['PATH'] ?? ''}` } })
    const connected = await d.invoke<Connect>('backend.connect', {})
    if (!connected.ok) throw new Error(connected.failure.message)
    const reach = (url: string) => d.invoke<string>('browser.reach', { url, profile: null })

    const first = new URL(await reach(`http://localhost:${dev.port}/docs?q=1#top`))
    expect(first.hostname).toBe('127.0.0.1')
    expect(first.port).not.toBe(String(dev.port))
    expect(`${first.pathname}${first.search}${first.hash}`).toBe('/docs?q=1#top')
    expect(await page.eval<string>(`fetch(${JSON.stringify(first.toString())}).then(r => r.text())`)).toBe(
      'dev /docs',
    )
    // Another page of the same server rides the same forward; https is carried as http.
    const second = new URL(await reach(`https://0.0.0.0:${dev.port}/about`))
    expect(second.port).toBe(first.port)
    expect(second.protocol).toBe('http:')
    // Not loopback: unchanged, nothing opened.
    expect(await reach('https://example.com/x')).toBe('https://example.com/x')
    const reachForwards = () =>
      app.descendants().filter(pid => commandLine(pid).some(a => a.endsWith(`127.0.0.1:${dev.port}`)))
    expect(reachForwards().length).toBe(1)

    // A URL gateway has no tunnel to borrow: the address comes back as it is, and the forward into
    // the SSH host closes with that connection.
    const forwards = reachForwards()
    await d.invoke('connections.select', { id: 'gw' })
    await until(
      () => (forwards.some(alive) ? null : true),
      5000,
      'the browser forward to close with its connection',
    )
    expect(await reach(`http://localhost:${dev.port}/docs`)).toBe(`http://localhost:${dev.port}/docs`)
    await quit(app, page)
  }, 60_000)

  test('a managed SSH update runs hermes update on the host and attaches its profile again', async () => {
    const dir = scratch()
    writeList(
      dir,
      [
        { id: 'box', kind: 'ssh', label: 'Box', host: 'alice@box.test' },
        { id: 'gw', kind: 'remote', label: 'GW', url: 'http://127.0.0.1:9', authMode: 'token' },
      ],
      'box',
    )
    const { d, page } = await launch({ dir, env: { PATH: `${FIXTURE}:${process.env['PATH'] ?? ''}` } })
    const remote = join(dir, 'standin', 'remote')
    const before = await d.invoke<Connect>('backend.connect', {})
    if (!before.ok) throw new Error(before.failure.message)
    const oldServe = (
      JSON.parse(readFileSync(join(remote, 'backend-default.json'), 'utf8')) as { pid: number }
    ).pid

    // Two clicks while one runs are one run on the host.
    const [result, joined] = await Promise.all([
      d.invoke<ManagedUpdateResult>('connections.updateManaged', { id: 'box' }),
      d.invoke<ManagedUpdateResult>('connections.updateManaged', { id: 'box' }),
    ])
    expect(joined.correlationId).toBe(result.correlationId)
    expect(readdirSync(remote).filter(n => n.startsWith('update-')).length).toBe(1)
    expect(result).toMatchObject({
      connectionId: 'box',
      ok: true,
      outcome: 'updated',
      message: null,
      preVersion: 'v1.0.0',
      postVersion: 'v1.1.0',
      scopes: [{ profile: 'default', restored: true, error: null }],
    })
    const update = JSON.parse(
      readFileSync(join(remote, readdirSync(remote).find(n => n.startsWith('update-')) ?? ''), 'utf8'),
    ) as { args: string[] }
    expect(update.args).toEqual(['update', '--yes'])
    // The old gateway stopped with the update; the profile is served again, on a new process,
    // and the app reaches it through the forward.
    const served = JSON.parse(readFileSync(join(remote, 'backend-default.json'), 'utf8')) as {
      pid: number
      token: string
    }
    expect(alive(oldServe)).toBe(false)
    expect(alive(served.pid)).toBe(true)
    const after = await until(
      async () => {
        const connected = await d.invoke<Connect>('backend.connect', {})
        return connected.ok && connected.connection.token === served.token ? connected : null
      },
      15_000,
      'the app on the restarted gateway',
    )
    expect(await ping(page, after.connection.wsUrl, after.connection.token)).toBe('pong')

    expect(await d.invoke<ManagedUpdateResult>('connections.updateManaged', { id: 'gw' })).toMatchObject({
      ok: false,
      outcome: 'refused',
      message: 'Only registered Desktop-managed SSH connections can use this update lifecycle.',
      scopes: [],
    })
    expect(await d.invoke<ManagedUpdateResult>('connections.updateManaged', { id: 'gone' })).toMatchObject({
      outcome: 'refused',
      message: 'No connection with id "gone".',
    })
    expect(readdirSync(remote).filter(n => n.startsWith('update-')).length).toBe(1)
  }, 90_000)

  test('a managed SSH update runs on after the app quits; attaches wait while it runs', async () => {
    const dir = scratch()
    const hold = join(dir, 'release-update')
    writeList(dir, [{ id: 'box', kind: 'ssh', label: 'Box', host: 'box.test' }], 'box')
    const { app, d, page } = await launch({
      dir,
      env: { PATH: `${FIXTURE}:${process.env['PATH'] ?? ''}`, STANDIN_UPDATE_HOLD: hold },
    })
    const remote = join(dir, 'standin', 'remote')
    const before = await d.invoke<Connect>('backend.connect', {})
    if (!before.ok) throw new Error(before.failure.message)
    const running = d
      .invoke<ManagedUpdateResult>('connections.updateManaged', { id: 'box' })
      .catch(() => null)
    await until(
      () => (readdirSync(remote).some(n => n.startsWith('update-')) ? true : null),
      15_000,
      'the update started on the host',
    )
    // main refuses SSH startup while the host's install is changing.
    const probe = await d.invoke<{ ok: boolean; failure?: { message: string } }>('connections.test', {
      id: 'box',
    })
    expect(probe.ok).toBe(false)
    expect(probe.failure?.message).toContain('is updating')
    // The app goes away mid-update; the host's update is not tied to its ssh session.
    await quit(app, page)
    await running
    writeFileSync(hold, '')
    await until(
      () =>
        existsSync(join(remote, 'version')) &&
        readFileSync(join(remote, 'version'), 'utf8').trim() === 'v1.1.0'
          ? true
          : null,
      15_000,
      'the update finished on the host after the app quit',
    )
  }, 90_000)

  test('a managed SSH update the host refuses reports why and leaves its gateway running', async () => {
    const dir = scratch()
    writeList(dir, [{ id: 'box', kind: 'ssh', label: 'Box', host: 'box.test' }], 'box')
    const { d } = await launch({
      dir,
      env: { PATH: `${FIXTURE}:${process.env['PATH'] ?? ''}`, STANDIN_UPDATE_FAIL: '1' },
    })
    const before = await d.invoke<Connect>('backend.connect', {})
    if (!before.ok) throw new Error(before.failure.message)
    const serve = JSON.parse(
      readFileSync(join(dir, 'standin', 'remote', 'backend-default.json'), 'utf8'),
    ) as { pid: number }
    const result = await d.invoke<ManagedUpdateResult>('connections.updateManaged', { id: 'box' })
    expect(result).toMatchObject({
      ok: false,
      outcome: 'update-failed',
      preVersion: 'v1.0.0',
      postVersion: null,
      scopes: [],
    })
    expect(result.message).toContain('pip install -U hermes-agent')
    expect(alive(serve.pid)).toBe(true)
  }, 60_000)

  test('a changed SSH host key fails once, stays failed, and a retry asks ssh again', async () => {
    const dir = scratch()
    writeList(dir, [{ id: 'box', kind: 'ssh', label: 'Box', host: 'box.test' }], 'box')
    const { d } = await launch({
      dir,
      env: { PATH: `${FIXTURE}:${process.env['PATH'] ?? ''}`, STANDIN_SSH_FAIL: 'host-key' },
    })
    const runs = (): number =>
      existsSync(join(dir, 'standin'))
        ? readdirSync(join(dir, 'standin')).filter(n => n.startsWith('ssh-')).length
        : 0
    const failed = await d.invoke<Connect>('backend.connect', {})
    expect(failed.ok).toBe(false)
    expect(failed.failure).toMatchObject({ kind: 'host-key-changed', retryable: false })
    expect(failed.failure.message).toContain('ssh-keygen -R box.test')
    const after = runs()
    expect((await d.invoke<Connect>('backend.connect', {})).failure.kind).toBe('host-key-changed')
    expect(runs()).toBe(after)
    expect(await d.invoke('backend.retry')).toMatchObject({
      state: 'failed',
      failure: { kind: 'host-key-changed' },
    })
    expect(runs()).toBe(after + 1)
  }, 60_000)

  test('OAuth: a gateway sign-in and Hermes Cloud sign-in through the window, and sign-out', async () => {
    const server = startOAuthStandin()
    cleanups.push(() => server.stop())
    const dir = scratch()
    writeList(dir, [{ id: 'gw', kind: 'remote', label: 'GW', url: server.url, authMode: 'oauth' }], 'gw')
    const { d, page } = await launch({ dir, env: { HERMES_PORTAL_BASE_URL: server.url } })
    const before = await d.invoke<Connect>('backend.connect', {})
    expect(before.failure).toMatchObject({ kind: 'reauth' })

    const signedIn = await d.invoke<SignInResult>('connections.signIn', { id: 'gw' })
    if (!signedIn.ok) throw new Error(signedIn.message)
    expect(signedIn.view.connections.find(c => c.id === 'gw')?.signedIn).toBe(true)
    const tokens = JSON.parse(readFileSync(join(dir, 'home', 'gateway-connection-tokens.json'), 'utf8')) as {
      tokens: Record<string, { accessToken: string; baseUrl: string }>
    }
    expect(tokens.tokens['gw']?.baseUrl).toBe(server.url)
    await until(
      async () => ((await d.invoke<{ state: string }>('backend.status')).state === 'ready' ? true : null),
      10_000,
      'the backend after the sign-in',
    )
    const after = await d.invoke<Connect>('backend.connect', {})
    expect(after.connection.token).toBe(tokens.tokens['gw']?.accessToken ?? '')
    expect(await ping(page, after.connection.wsUrl, after.connection.token)).toBe('pong')

    const cloud = await d.invoke<SignInResult>('cloud.signIn')
    if (!cloud.ok) throw new Error(cloud.message)
    expect(cloud.view.cloud).toEqual({ signedIn: true, portal: server.url })
    const stored = JSON.parse(readFileSync(join(dir, 'home', 'gateway-connection-tokens.json'), 'utf8')) as {
      unbound: Record<string, { provider: string }>
    }
    expect(stored.unbound[server.url]?.provider).toBe('hermes-desktop')
    expect((await d.invoke<ConnectionsView>('cloud.signOut')).cloud.signedIn).toBe(false)
    const out = await d.invoke<ConnectionsView>('connections.signOut', { id: 'gw' })
    expect(out.connections.find(c => c.id === 'gw')?.signedIn).toBe(false)
  }, 60_000)
})
