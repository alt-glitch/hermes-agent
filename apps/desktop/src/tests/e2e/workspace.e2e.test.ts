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

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: workspace terminal runs in the project and retains the shell while hidden`, async () => {
    const w = await World.create([])
    world = w
    const folder = project(w, 'Console project')
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    await guard(w, app, 'terminal-' + shell, async () => {
      await folderShown(app, 'Home')
      await choose(app, 'Console project')
      await folderShown(app, folder)
      const toggle = async () => {
        await app.page.call('Input.dispatchKeyEvent', {
          type: 'rawKeyDown',
          key: '`',
          code: 'Backquote',
          modifiers: 2,
          windowsVirtualKeyCode: 192,
        })
        await app.page.call('Input.dispatchKeyEvent', {
          type: 'keyUp',
          key: '`',
          code: 'Backquote',
          modifiers: 2,
          windowsVirtualKeyCode: 192,
        })
      }
      const ready = `document.querySelector('.workspace-console:not([hidden]) [data-terminal-status="live"] textarea')===document.activeElement`
      await toggle()
      await app.waitFor(ready, 'focused shell')
      await app.type('export HERMES_DECK_TEST=alive; cat marker.txt')
      await app.press('Enter')
      await app.waitFor(
        `document.querySelector('.xterm-rows')?.textContent.includes('Console project file contents')`,
        'relative file from PTY',
      )
      await app.click('button[aria-label="Hide terminal"]')
      await app.waitFor(`!!document.querySelector('.workspace-terminal[hidden]')`, 'terminal hidden')
      await toggle()
      await app.waitFor(ready, 'restored shell')
      await app.type('echo restored-$HERMES_DECK_TEST')
      await app.press('Enter')
      await app.waitFor(
        `document.querySelector('.xterm-rows')?.textContent.includes('restored-alive')`,
        'original PTY',
      )
      await app.click('button[aria-label="New terminal"]')
      await app.waitFor(
        `document.querySelectorAll('.workspace-terminal [role="tab"]').length === 2 && (${ready})`,
        'second shell',
      )
      await app.click('.workspace-terminal-tab:has([aria-selected="true"]) [aria-label="Close terminal"]')
      await app.waitFor(
        `document.querySelectorAll('.workspace-terminal [role="tab"]').length === 1 && (${ready})`,
        'first shell',
      )
    })
  }, 120_000)
}

const fileButton = (name: string) =>
  `[...document.querySelectorAll('.workspace-entry')].find(e=>e.textContent.trim()===${JSON.stringify(name)})`
const previewButton = (name: string) =>
  `[...document.querySelectorAll('.workspace-preview button')].find(e=>e.textContent.trim()===${JSON.stringify(name)})`
const pressButton = async (app: AppWindow, button: string) => {
  await app.waitFor(`!!(${button}) && !(${button}).disabled`, button, 8_000)
  await app.eval(`(${button}).click()`)
}

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: workspace tree watches edits and protects a conflicting save`, async () => {
    const w = await World.create([])
    world = w
    const root = project(w, 'File project')
    const folder = join(root, 'notes')
    mkdirSync(folder)
    const path = join(folder, 'hello.md')
    writeFileSync(path, '# Before')
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    await guard(w, app, 'tree-' + shell, async () => {
      await folderShown(app, 'Home')
      await choose(app, 'File project')
      await folderShown(app, root)
      await app.click('button[aria-label="Show right sidebar"]')
      await pressButton(app, fileButton('notes'))
      await pressButton(app, fileButton('hello.md'))
      const heading = `document.querySelector('.workspace-source h1')?.textContent`
      await app.waitFor(`${heading}==='Before'`, 'rendered markdown', 8_000)
      writeFileSync(path, '# External')
      await app.waitFor(`${heading}==='External'`, 'live update', 8_000)
      await pressButton(app, previewButton('Edit'))
      await app.waitFor(`document.activeElement?.classList.contains('cm-content')`, 'editor focus', 8_000)
      await app.type('Changed ')
      await pressButton(app, previewButton('Save'))
      await app.waitFor(`!document.querySelector('.cm-editor')`, 'save', 8_000)
      expect(readFileSync(path, 'utf8')).toBe('Changed # External')
      await pressButton(app, previewButton('Edit'))
      await app.waitFor(`document.activeElement?.classList.contains('cm-content')`, 'editor focus', 8_000)
      await app.type('Conflict ')
      writeFileSync(path, '# Newest')
      await pressButton(app, previewButton('Save'))
      await app.waitFor(
        `!!document.querySelector('.workspace-preview [role="alert"]')`,
        'conflict warning',
        8_000,
      )
      expect(readFileSync(path, 'utf8')).toBe('# Newest')
      await pressButton(app, previewButton('Discard & reload'))
      await app.waitFor(`${heading}==='Newest'`, 'newest version', 8_000)
      await app.click('button[aria-label="Hide right sidebar"]')
      await app.waitFor(`!document.querySelector('.workspace-panel')`, 'panel closed', 8_000)
    })
  }, 120_000)
}
