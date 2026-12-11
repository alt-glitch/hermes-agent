/**
 * First run: no Hermes installed. The backend reports `not-installed`, the renderer asks for the
 * install, main runs the installer's stages (the stand-in for pm's `install.sh`), and once it is
 * done the backend starts with the launcher the install wrote. A cancel stops the installer and
 * everything it started.
 */

import { afterEach, describe, expect, test } from 'bun:test'
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { alive, App, Driver, FIXTURE, stopStandins, until } from './harness.ts'

const NO_HERMES = {
  HERMES_DESKTOP_HERMES: '',
  HERMES_DESKTOP_IGNORE_EXISTING: '1',
  HERMES_DESKTOP_INSTALLER: join(FIXTURE, 'install.sh'),
}

interface Status {
  state: string
  stages?: { name: string; state: string; reason: string | null }[]
  stage?: string | null
  reason?: string
}

let app: App | undefined

afterEach(async () => {
  await app?.kill()
  if (app !== undefined) stopStandins(app.dir)
  app = undefined
})

describe('first run', () => {
  test('Repair runs the installer again over the install and dials again', async () => {
    app = await App.launch({ env: NO_HERMES })
    const d = new Driver(app, await app.firstPage())
    expect((await d.invoke<Status>('runtime.install')).state).toBe('done')
    await until(
      async () => ((await d.invoke<{ state: string }>('backend.status')).state === 'ready' ? true : null),
      20_000,
      'ready',
    )
    const repaired = await d.invoke<{ ok: boolean; status: Status }>('runtime.repair')
    expect(repaired.ok).toBe(true)
    expect(repaired.status.state).toBe('done')
    expect(((await d.pushes('runtime.changed')) as Status[]).filter(s => s.state === 'done')).toHaveLength(2)
    expect((await d.invoke<{ ok: boolean }>('backend.connect', {})).ok).toBe(true)
  }, 60_000)

  test('no Hermes: not-installed, the install runs every stage, then the backend starts', async () => {
    app = await App.launch({ env: NO_HERMES })
    const d = new Driver(app, await app.firstPage())
    const before = await d.invoke<{ ok: boolean; failure: { kind: string } }>('backend.connect', {})
    expect(before.ok).toBe(false)
    expect(before.failure.kind).toBe('not-installed')

    const done = await d.invoke<Status>('runtime.install')
    expect(done.state).toBe('done')
    expect(done.stages?.map(s => [s.name, s.state])).toEqual([
      ['repository', 'succeeded'],
      ['command', 'succeeded'],
      ['setup', 'skipped'],
      ['complete', 'succeeded'],
    ])
    expect(existsSync(join(app.home, 'hermes-agent', '.hermes', 'bin', 'hermes'))).toBe(true)

    // The renderer saw the stages progress and the installer's lines, escapes stripped.
    const seen = (await d.pushes('runtime.changed')) as Status[]
    expect(seen.some(s => s.state === 'running')).toBe(true)
    const lines = (await d.pushes('runtime.line')) as { stage: string; stream: string; line: string }[]
    expect(lines).toContainEqual({ stage: 'command', stream: 'stdout', line: '→ command starting' })
    expect(lines).toContainEqual({ stage: 'command', stream: 'stderr', line: 'stand-in installer: command' })
    expect(lines.some(l => l.line.includes('"ok"'))).toBe(false)

    // Main retries the backend by itself; the boot screen sees it become ready.
    await until(
      async () =>
        ((await d.pushes('backend.changed')) as { state: string }[]).some(s => s.state === 'ready') || null,
      20_000,
      'the backend after the install',
    )
    const after = await d.invoke<{ ok: boolean }>('backend.connect', {})
    expect(after.ok).toBe(true)
  }, 60_000)

  test('a failing stage stops the install and says which and why', async () => {
    app = await App.launch({ env: { ...NO_HERMES, STANDIN_INSTALL_FAIL: 'command' } })
    const d = new Driver(app, await app.firstPage())
    const failed = await d.invoke<Status>('runtime.install')
    expect(failed.state).toBe('failed')
    expect(failed.stage).toBe('command')
    expect(failed.reason).toBe('the stand-in failed command')
    expect(failed.stages?.find(s => s.name === 'complete')?.state).toBe('pending')
  }, 60_000)

  test('cancel stops the stage and every process it started', async () => {
    app = await App.launch({ env: { ...NO_HERMES, STANDIN_INSTALL_SLOW: 'repository' } })
    const d = new Driver(app, await app.firstPage())
    const ended = d.invoke<Status>('runtime.install')
    const pidFile = join(app.home, 'hermes-agent.slow-child.pid')
    const grandchild = await until(
      () => (existsSync(pidFile) ? Number(readFileSync(pidFile, 'utf8')) || null : null),
      10_000,
      'the slow stage',
    )
    expect(alive(grandchild)).toBe(true)
    await d.send('runtime.cancel')
    expect((await ended).state).toBe('cancelled')
    await until(() => (alive(grandchild) ? null : true), 5000, 'the stage child to stop')
  }, 60_000)
})
