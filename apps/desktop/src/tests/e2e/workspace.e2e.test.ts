/** Project choices in both shells drive real relative tool calls, and survive a restart. */
import { afterEach, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard, sendPrompt } from './conversation.e2e.test'
import { HERMES, World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const chip = 'button[aria-label="Workspace"]'
const project = (w: World, name: string): string => {
  const folder = join(w.dir, name)
  mkdirSync(folder)
  writeFileSync(join(folder, 'marker.txt'), name + ' file contents')
  const result = spawnSync(HERMES, ['project', 'create', name, folder], {
    cwd: w.dir,
    env: { ...process.env, HERMES_HOME: w.home },
  })
  expect(result.status).toBe(0)
  return folder
}

const folderShown = async (window: AppWindow, folder: string): Promise<void> => {
  await window.waitFor(`document.querySelector('${chip}')?.title === ${JSON.stringify(folder)}`, folder)
}

const choose = async (window: AppWindow, name: string): Promise<void> => {
  await window.eval(`document.querySelector('${chip}').focus()`)
  await window.press('Enter')
  const item = `[...document.querySelectorAll('[role="menuitem"]')].find(e => e.innerText.trim() === ${JSON.stringify(name)})`
  await window.waitFor(`!!(${item})`, name)
  await window.eval(`(${item}).click()`)
  await window.waitFor(`!document.querySelector('[role="menu"]')`, 'project menu closed')
}

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: workspace project switches the agent folder and survives restart`, async () => {
    const tool = { tool_calls: [{ name: 'terminal', arguments: { command: 'cat marker.txt' } }] }
    const w = await World.create([tool, { text: 'First answer.' }, tool, { text: 'Second answer.' }], {
      aux: 'Workspace check',
    })
    world = w
    const first = project(w, 'Alpha folder')
    const second = project(w, 'Other project')
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    let route = ''
    await guard(w, app, 'workspace-' + shell, async () => {
      await folderShown(app, 'Home')
      await choose(app, 'Alpha folder')
      await folderShown(app, first)
      await sendPrompt(app, shell, 'Read the marker')
      await app.waitFor(
        `document.body.innerText.includes('First answer.') && !document.querySelector('[aria-label="Stop"]')`,
        'first reply',
      )
      await folderShown(app, first)
      route = await app.eval<string>('location.hash')
      await choose(app, 'Other project')
      await folderShown(app, second)
      await sendPrompt(app, shell, 'Read it again')
      await app.waitFor(
        `document.body.innerText.includes('Second answer.') && !document.querySelector('[aria-label="Stop"]')`,
        'second reply',
      )
      const requests = readFileSync(join(w.dir, 'requests.jsonl'), 'utf8')
      expect(requests).toContain('Alpha folder file contents')
      expect(requests).toContain('Other project file contents')
      await choose(app, 'Home')
      await folderShown(app, 'Home')
      expect(await app.eval<string>('location.hash')).not.toBe(route)
    })
    const restarted = await w.launch()
    await guard(w, restarted, 'workspace-restart-' + shell, async () => {
      await folderShown(restarted, 'Home')
      await restarted.eval(`location.hash=${JSON.stringify(route)}`)
      await folderShown(restarted, second)
      await restarted.waitFor(`document.body.innerText.includes('Second answer.')`, 'reopened history')
    })
  }, 120_000)
}
