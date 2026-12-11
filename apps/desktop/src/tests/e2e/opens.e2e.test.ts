/**
 * The app opens and shows the chat list: Electron loads the built renderer, the renderer asks
 * main for the backend, dials the real Hermes server and draws the chats it lists, in both shells.
 */

import { afterAll, beforeAll, expect, test } from 'bun:test'
import { existsSync } from 'node:fs'
import { join } from 'node:path'

import { World, type AppWindow } from './world'

let world: World

beforeAll(async () => {
  world = await World.create([{ text: 'Hello from the fake model.' }], { aux: 'Seeded chat title' })
  world.seed('A question asked before the app started')
})

afterAll(() => world?.close())

const SHELL_KEY = 'hermes.desktop.agentShell.v1'

const inspect = async (window: AppWindow, name: string, run: () => Promise<void>): Promise<void> => {
  try {
    await run()
  } catch (error) {
    await window.screenshot(`${world.dir}/${name}-fail.png`).catch(() => undefined)
    throw new Error(`${String(error)}\n${window.page.logs.join('\n')}\n${world.output.slice(-3000)}`, {
      cause: error,
    })
  } finally {
    window.close()
    window.process?.kill('SIGKILL')
  }
}

test('the portal shell opens on the chat list from the real backend', async () => {
  const window = await world.launch()
  await inspect(window, 'portal', async () => {
    expect(await window.waitFor<string>('document.documentElement.dataset.shell', 'the shell')).toBe('portal')
    await window.waitFor(
      'document.body.innerText.includes("A question asked before the app started")',
      'the seeded chat in the list',
    )
    await window.screenshot(`${world.dir}/portal.png`)
  })
}, 90_000)

test('the classic shell opens on the sidebar with the same chat', async () => {
  const window = await world.launch({ prefs: { [SHELL_KEY]: 'false' } })
  await inspect(window, 'classic', async () => {
    expect(await window.waitFor<string>('document.documentElement.dataset.shell', 'the shell')).toBe(
      'classic',
    )
    await window.waitFor(
      'document.body.innerText.includes("A question asked before the app started")',
      'the seeded chat in the sidebar',
    )
    await window.screenshot(`${world.dir}/classic.png`)
  })
}, 90_000)

const PACKAGED = join(import.meta.dir, '..', '..', '..', 'release', 'linux-unpacked', 'Hermes')

test.skipIf(!existsSync(PACKAGED))(
  'the packaged app opens on the chat list (`just desktop package --linux --dir` first)',
  async () => {
    const window = await world.launch({ binary: PACKAGED })
    await inspect(window, 'packaged', async () => {
      expect(await window.eval<boolean>('window.hermes.boot.packaged')).toBe(true)
      await window.waitFor(
        'document.body.innerText.includes("A question asked before the app started")',
        'the chat list',
      )
    })
  },
  90_000,
)
