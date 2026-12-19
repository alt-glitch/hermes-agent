/**
 * A command the app runs on this computer for an agent (`userDevice.exec`) does not outlive the app:
 * at quit every running command is stopped with its process group (main's dispose -> cancelAll).
 */

import { expect, test } from 'bun:test'
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import type { UserDeviceState } from '@hermes/desktop-ipc'
import { alive, App, Driver, stopStandins, until } from './harness.ts'

test("quitting while an agent's command runs stops it and what it started", async () => {
  const app = await App.launch()
  try {
    const d = new Driver(app, await app.firstPage())
    const deviceId = (await d.invoke<UserDeviceState>('userDevice.state')).descriptor.device_id
    const agent = { connection: 'box', profile: 'work' }
    const granted = await d.invoke<{ ok: boolean; result: { grant: string } }>('userDevice.grant', {
      agent,
      session: 's',
      scope: 'once',
    })
    const pidFile = join(app.dir, 'job.pid')
    const params = {
      device_id: deviceId,
      profile: 'work',
      exec_id: 'long',
      grant: granted.result.grant,
      command: `sleep 600 & echo $! > ${JSON.stringify(pidFile)}; wait`,
    }
    // Started from the page and left running: the answer comes only when it ends.
    await d.page.eval(
      `void window.hermes.invoke('userDevice.exec', ${JSON.stringify({ connection: 'box', session: 's', params })}); 1`,
    )
    const pid = await until(
      () =>
        existsSync(pidFile) && readFileSync(pidFile, 'utf8').trim() !== ''
          ? Number(readFileSync(pidFile, 'utf8'))
          : null,
      10_000,
      'the command to start',
    )
    expect(alive(pid)).toBe(true)
    await d.quit()
    expect(await app.exited).toBe(0)
    await until(() => (alive(pid) ? null : true), 5000, 'the command to be stopped')
  } finally {
    await app.kill()
    stopStandins(app.dir)
  }
}, 60_000)
