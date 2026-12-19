/** The Screen pane's install (main's ScreenInstallCard): the password goes only with `display.install` and only
 * when sudo asks, the output is shown once per line however the gateway hands it out, and the end of the install
 * is reported once. A scripted gateway stands in for `display.*`. */
import { expect, test } from 'bun:test'
import type { DisplayInstallLog, DisplayInstallPlan } from '@hermes/wire'
import fc from 'fast-check'

import { LOG_KEEP, screenInstall } from '../../workspace/screen-install-store'

interface Script {
  readonly needsPassword: boolean
  readonly lines: readonly string[]
  /** How many lines each read hands out (the last chunk repeats until the lines run out). */
  readonly chunks: readonly number[]
  readonly code: number
}

const gateway = (script: Script) => {
  const sent: { method: string; params: unknown }[] = []
  let started = false
  let reads = 0
  const call = async (method: string, params?: unknown): Promise<unknown> => {
    sent.push({ method, params })
    if (method === 'display.installPlan')
      return {
        command: 'sudo apt-get install -y xvfb',
        needs_password: script.needsPassword,
        refusal: null,
        running: false,
      } satisfies DisplayInstallPlan
    if (method === 'display.install') {
      started = true
      return { command: 'sudo apt-get install -y xvfb', needs_password: script.needsPassword, running: true }
    }
    if (method === 'display.installLog') {
      expect(started).toBe(true)
      const after = (params as { after: number }).after
      const size = script.chunks[Math.min(reads, script.chunks.length - 1)] ?? 1
      reads++
      const lines = script.lines.slice(after, after + size)
      const next = after + lines.length
      const running = next < script.lines.length
      return { lines, next, running, code: running ? null : script.code } satisfies DisplayInstallLog
    }
    throw new Error(`unexpected ${method}`)
  }
  return { sent, client: async () => ({ call }) as never }
}

const ended = (install: ReturnType<typeof screenInstall>) =>
  new Promise<void>(resolve => {
    const check = () => {
      if (install.view.get().phase !== 'running') {
        off()
        resolve()
      }
    }
    const off = install.view.subscribe(check)
    check()
  })

test('the password goes only with display.install, every output line shows once, and the end is told once', () =>
  fc.assert(
    fc.asyncProperty(
      fc.record({
        needsPassword: fc.boolean(),
        lines: fc.array(fc.string({ maxLength: 12 }), { maxLength: 260 }),
        chunks: fc.array(fc.integer({ min: 1, max: 40 }), { minLength: 1, maxLength: 8 }),
        code: fc.constantFrom(0, 1, -1, -2, -9),
      }),
      async script => {
        const { sent, client } = gateway(script)
        let installed = 0
        const install = screenInstall(client, () => installed++, 0)
        await install.load()
        expect(install.view.get().plan?.needs_password).toBe(script.needsPassword)
        const done = install.install('hunter2')
        expect(install.view.get().phase).toBe('running')
        await done
        await ended(install)
        install.dispose()
        const view = install.view.get()
        expect(view.log).toEqual(script.lines.slice(-LOG_KEEP))
        expect(view.phase).toBe(script.code === 0 ? 'done' : 'failed')
        expect(view.code).toBe(script.code)
        expect(installed).toBe(script.code === 0 ? 1 : 0)
        const withPassword = sent.filter(call => JSON.stringify(call.params ?? null).includes('hunter2'))
        expect(withPassword.map(call => call.method)).toEqual(script.needsPassword ? ['display.install'] : [])
        expect(sent.filter(call => call.method === 'display.install')).toHaveLength(1)
      },
    ),
    { numRuns: 60 },
  ))

test('a refused install says why and reads no output', async () => {
  const refusing = screenInstall(
    async () =>
      ({
        call: async (method: string) => {
          if (method === 'display.installPlan')
            return {
              command: 'sudo apt-get install -y xvfb',
              needs_password: true,
              refusal: null,
              running: false,
            }
          throw new Error('Enter the password sudo asks for on this computer.')
        },
      }) as never,
    () => {},
  )
  await refusing.load()
  await refusing.install('')
  refusing.dispose()
  expect(refusing.view.get()).toMatchObject({
    phase: 'failed',
    error: 'Enter the password sudo asks for on this computer.',
  })
})
