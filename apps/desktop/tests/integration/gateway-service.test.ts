/**
 * Start-at-login through a real `hermes` subprocess: the stand-in plays main's
 * `gateway service-status|install|uninstall` contract on a JSON file (the rewrite's CLI does not
 * build these commands yet), so each test checks what the app ran and what the user is told.
 */

import { afterAll, describe, expect, test } from 'bun:test'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import type { GatewayServiceResult, GatewayServiceStatus } from '@hermes/desktop-ipc'
import type { TargetKind } from '../../main/backend.ts'
import { ChildRegistry, nodeSpawner } from '../../main/children.ts'
import { GatewayService, UNSUPPORTED } from '../../main/gateway-service.ts'
import type { Logger } from '../../main/log.ts'

const TMP = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'
const HERMES = join(import.meta.dir, '..', 'e2e', 'fixture', 'hermes')
const silent: Logger = { debug() {}, info() {}, warn() {}, error() {}, flush() {} }
const dirs: string[] = []

afterAll(() => {
  for (const dir of dirs) rmSync(dir, { recursive: true, force: true })
})

interface Rig {
  readonly service: GatewayService
  readonly dir: string
  readonly pushed: GatewayServiceStatus[]
  readonly children: ChildRegistry
  calls(): string[][]
}

function rig(
  options: {
    mode?: string
    target?: TargetKind
    installed?: boolean
    timeouts?: { statusMs: number; changeMs: number }
  } = {},
): Rig {
  mkdirSync(TMP, { recursive: true })
  const dir = mkdtempSync(join(TMP, 'gateway-service-'))
  dirs.push(dir)
  const pushed: GatewayServiceStatus[] = []
  const children = new ChildRegistry(nodeSpawner)
  const service = new GatewayService({
    children,
    log: silent,
    locate: () => (options.installed === false ? null : { command: HERMES, source: 'override' }),
    env: { ...process.env, STANDIN_DIR: dir, STANDIN_SERVICE: options.mode ?? '' },
    targetKind: () => options.target ?? 'local',
    broadcast: status => pushed.push(status),
    ...(options.timeouts === undefined ? {} : { timeouts: options.timeouts }),
  })
  const log = join(dir, 'gateway-service-calls.jsonl')
  const calls = (): string[][] =>
    existsSync(log)
      ? readFileSync(log, 'utf8')
          .trim()
          .split('\n')
          .map(l => JSON.parse(l) as string[])
      : []
  return { service, dir, pushed, children, calls }
}

const GATEWAY = ['--profile', 'default', 'gateway']
const STATUS = [...GATEWAY, 'service-status', '--json']
const ok = (result: GatewayServiceResult): GatewayServiceStatus => {
  if (!result.ok) throw new Error(result.message)
  return result.status
}

describe('reading the status', () => {
  test('a good line parses; older fields fall back; garbage is a failure to retry, not unsupported', async () => {
    const r = rig()
    expect(ok(await r.service.status())).toEqual({
      available: true,
      backend: 'systemd',
      installed: false,
      enabled: false,
      choice: null,
      managed: false,
      reason: null,
    })
    expect(r.calls()).toEqual([STATUS])
    const line = (text: string): void => writeFileSync(join(r.dir, 'gateway-service.line'), text)
    // A CLI from before `enabled`: an installed unit was an enabled one. Unknown values read as null.
    line(
      'note: reading units\n{"available":true,"backend":"upstart","installed":true,"choice":"maybe","managed":1,"reason":""}\n',
    )
    expect(ok(await r.service.status())).toMatchObject({
      backend: null,
      installed: true,
      enabled: true,
      choice: null,
      managed: false,
      reason: null,
    })
    line('{"available":false,"backend":null,"installed":false,"enabled":false,"reason":"container"}')
    expect(ok(await r.service.status())).toMatchObject({ available: false, reason: 'container' })
    for (const garbage of [
      '',
      'not json',
      '{"available":"yes","installed":false}',
      '[1]',
      '{"available":true',
    ]) {
      line(garbage)
      expect(await r.service.status()).toEqual({
        ok: false,
        message: 'hermes gateway service-status returned an unreadable status',
        status: null,
      })
    }
  })

  test('an older CLI, no Hermes here, or another target read as unsupported', async () => {
    expect(await rig({ mode: 'older' }).service.status()).toEqual({ ok: true, status: UNSUPPORTED })
    // What the rewrite's CLI answers today (`hermes.cli.context.not_built_message`, exit 69).
    expect(await rig({ mode: 'unbuilt' }).service.status()).toEqual({ ok: true, status: UNSUPPORTED })
    expect(await rig({ installed: false }).service.status()).toEqual({ ok: true, status: UNSUPPORTED })
    const remote = rig({ target: 'remote' })
    expect(await remote.service.status()).toEqual({ ok: true, status: UNSUPPORTED })
    // Nothing runs on this computer for a window that dials another one.
    expect(await remote.service.set(true)).toEqual({
      ok: false,
      message: "Refused start-at-login access: this window is not connected to this computer's gateway",
      status: UNSUPPORTED,
    })
    expect(remote.calls()).toEqual([])
    expect(await rig({ installed: false }).service.set(true)).toMatchObject({
      ok: false,
      message: 'Hermes is not installed on this computer',
    })
  })

  test('a CLI that does not answer in time is a failure, and its process is stopped', async () => {
    const r = rig({ mode: 'hang', timeouts: { statusMs: 1500, changeMs: 1500 } })
    expect(await r.service.status()).toEqual({
      ok: false,
      message: 'hermes gateway service-status timed out',
      status: null,
    })
    await Bun.sleep(100)
    expect(r.children.size).toBe(0)
    expect(await r.service.set(true)).toMatchObject({
      ok: false,
      message: 'hermes gateway install timed out',
    })
  })
})

describe('changing it', () => {
  test('on installs at login without starting a gateway; off keeps the gateway running', async () => {
    const r = rig()
    const on = ok(await r.service.set(true))
    expect(on).toMatchObject({ installed: true, enabled: true, choice: 'install' })
    expect(r.pushed).toEqual([on])
    const off = ok(await r.service.set(false))
    expect(off).toMatchObject({ installed: false, enabled: false, choice: 'decline' })
    expect(r.pushed).toEqual([on, off])
    expect(r.calls()).toEqual([
      [...GATEWAY, 'install', '--start-on-login', '--no-start-now'],
      STATUS,
      STATUS,
      [...GATEWAY, 'uninstall', '--decline', '--keep-running'],
      STATUS,
    ])
    expect(r.calls().flat()).not.toContain('stop')
  })

  test('off with nothing installed records the decline only', async () => {
    const r = rig()
    expect(ok(await r.service.set(false))).toMatchObject({ installed: false, choice: 'decline' })
    expect(r.calls()).toEqual([STATUS, [...GATEWAY, 'install', '--decline'], STATUS])
  })

  test('a failing change says why and pushes nothing; one that did not land pushes the real state', async () => {
    const failing = rig({ mode: 'fail' })
    expect(await failing.service.set(true)).toEqual({
      ok: false,
      message:
        'hermes gateway install failed (exit 1): Failed to enable hermes-gateway.service: Access denied',
      status: null,
    })
    expect(failing.pushed).toEqual([])
    // The queue is not wedged by a failure.
    expect(ok(await failing.service.status()).enabled).toBe(false)

    const stuck = rig({ mode: 'stuck' })
    const result = await stuck.service.set(true)
    expect(result).toMatchObject({
      ok: false,
      message: 'Start at login is still off after trying to turn it on',
    })
    expect(stuck.pushed).toEqual([result.status as GatewayServiceStatus])
  })

  test('changes run one at a time in call order, and a read waits for them', async () => {
    const r = rig()
    const results = await Promise.all([r.service.set(true), r.service.set(false), r.service.status()])
    expect(results.map(x => ok(x).enabled)).toEqual([true, false, false])
    const commands = r.calls().map(c => c.slice(3, 4)[0])
    expect(commands).toEqual([
      'install',
      'service-status',
      'service-status',
      'uninstall',
      'service-status',
      'service-status',
    ])
  })
})
