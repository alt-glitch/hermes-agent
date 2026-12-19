import { expect } from 'bun:test'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import type { UserDeviceState } from '@hermes/desktop-ipc'
import { until } from '../harness.ts'
import type { Driver } from '../harness.ts'
import type { Rows } from '../rows.ts'

// "Execution on this computer": the page relays the backend's device.* requests; here they come
// straight from the test with the device id the app reports.
const agent = { connection: 'box', profile: 'work' }
const from = { connection: 'box', session: 'chat-1' }
const deviceId = async (d: Driver): Promise<string> =>
  (await d.invoke<UserDeviceState>('userDevice.state')).descriptor.device_id

/** A grant the person allowed for `agent`'s chat-1. */
const grant = async (d: Driver): Promise<string> => {
  const answer = await d.invoke<{ ok: boolean; result: { grant: string } }>('userDevice.grant', {
    agent,
    session: 'chat-1',
    scope: 'once',
  })
  expect(answer.ok).toBe(true)
  return answer.result.grant
}

export const userDeviceRows = (d: () => Driver): Rows => ({
  'userDevice.state': async () => {
    const state = await d().invoke<UserDeviceState>('userDevice.state')
    expect(state.descriptor).toMatchObject({ os: 'linux', shell_available: true })
    expect(state.descriptor.device_id).toMatch(/^[a-z0-9-]{8,64}$/)
  },
  'userDevice.setMode': async () => {
    const state = await d().invoke<UserDeviceState>('userDevice.setMode', { agent, mode: 'off' })
    expect(state.agents).toEqual({ '["box","work"]': 'off' })
    // Saved in main's file, under main's key.
    const file = JSON.parse(readFileSync(join(d().app.userData, 'user-device.json'), 'utf8'))
    expect(file.agents).toEqual({ '["box","work"]': 'off' })
    expect((await d().invoke<UserDeviceState>('userDevice.setMode', { agent, mode: 'ask' })).agents).toEqual(
      {},
    )
  },
  'userDevice.changed': async () => {
    const before = (await d().pushes('userDevice.changed')).length
    await d().invoke('userDevice.setMode', { agent: { connection: 'box', profile: 'pushed' }, mode: 'off' })
    await d().invoke('userDevice.setMode', { agent: { connection: 'box', profile: 'pushed' }, mode: 'ask' })
    await until(
      async () => ((await d().pushes('userDevice.changed')).length >= before + 2 ? true : null),
      5000,
      'both changes pushed to the window',
    )
  },
  'userDevice.forgetAgent': async () => {
    await d().invoke('userDevice.setMode', { agent, mode: 'always' })
    const renamed = await d().invoke<UserDeviceState>('userDevice.forgetAgent', { agent, renamedTo: 'job' })
    expect(renamed.agents).toEqual({ '["box","job"]': 'always' })
    const gone = await d().invoke<UserDeviceState>('userDevice.forgetAgent', {
      agent: { connection: 'box', profile: 'job' },
    })
    expect(gone.agents).toEqual({})
  },
  'userDevice.authorize': async () => {
    const id = await deviceId(d())
    expect(
      await d().invoke('userDevice.authorize', {
        ...from,
        params: { device_id: id, profile: 'work', tool: 'terminal' },
      }),
    ).toEqual({ ok: true, result: { ask: true } })
    expect(
      await d().invoke('userDevice.authorize', {
        ...from,
        params: { device_id: 'someone-else', profile: 'work' },
      }),
    ).toMatchObject({ ok: false, code: 4404 })
  },
  'userDevice.grant': async () => {
    expect(await grant(d())).not.toBe('')
  },
  'userDevice.exec': async () => {
    const id = await deviceId(d())
    const params = {
      device_id: id,
      profile: 'work',
      exec_id: 'x1',
      command: 'echo "$((6 * 7))"',
      grant: await grant(d()),
    }
    expect(await d().invoke('userDevice.exec', { ...from, params })).toEqual({
      ok: true,
      result: { output: '42\n', exit_code: 0, truncated: false },
    })
    // Another chat's request with that grant is refused.
    expect(
      await d().invoke('userDevice.exec', {
        connection: 'box',
        session: 'chat-2',
        params: { ...params, exec_id: 'x2' },
      }),
    ).toMatchObject({ ok: false, code: 4403 })
  },
  'userDevice.cancel': async () => {
    const id = await deviceId(d())
    expect(
      await d().invoke('userDevice.cancel', {
        ...from,
        params: { device_id: id, profile: 'work', exec_id: 'none' },
      }),
    ).toEqual({ ok: true, result: { cancelled: false } })
  },
  'userDevice.release': async () => {
    const id = await deviceId(d())
    const params = { device_id: id, profile: 'work', grant: await grant(d()) }
    expect(await d().invoke('userDevice.release', { ...from, params })).toEqual({
      ok: true,
      result: { released: true },
    })
    expect(await d().invoke('userDevice.release', { ...from, params })).toEqual({
      ok: true,
      result: { released: false },
    })
  },
})
