/** The sheet is temporary. The current agent, project, draft and docked layout are not. */
import { expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { choose } from './workspace.e2e.test'
import { HERMES, World, type AppWindow } from './world'

const sheet = "document.querySelector('.portal-navigation-sheet')"
const compact = "document.querySelector('[data-slot=portal-compact-nav-toggle]')"
const composer = "document.querySelector('[data-composer-input]')"
const workspace = "document.querySelector('button[aria-label=Workspace]')"
const owner =
  "document.querySelector('[role=combobox][aria-label^=\"New chat in\"]')?.getAttribute('aria-label').includes('Research')"

const resize = async (app: AppWindow, width: number) => {
  await app.page.call('Emulation.setDeviceMetricsOverride', {
    width,
    height: 800,
    deviceScaleFactor: 1,
    mobile: false,
  })
  await app.waitFor(`innerWidth === ${width}`, 'the resized viewport')
}

const activate = async (app: AppWindow, target: string) => {
  await app.waitFor(`!!(${target})`, target)
  await app.eval(`(${target}).focus()`)
  await app.press('Enter')
}

test('portal: compact navigation preserves the agent, project, draft and docked layout', async () => {
  const w = await World.create([])
  try {
    const folder = join(w.dir, 'Research notes')
    mkdirSync(folder)
    const cli = (args: string[]) => {
      const made = spawnSync(HERMES, args, {
        cwd: w.home,
        env: { ...process.env, HERMES_HOME: w.home },
        encoding: 'utf8',
        timeout: 60_000,
      })
      if (made.status !== 0) throw new Error(made.stderr)
    }
    cli(['profile', 'create', 'research', '--clone'])
    cli(['--profile', 'research', 'project', 'create', 'Notes', folder])
    const app = await w.launch()
    await guard(w, app, 'compact-navigation', async () => {
      await app.waitFor(
        `!!document.querySelector('[role=group][aria-label^=Research]')`,
        'the Research agent',
      )
      await activate(app, `document.querySelector('[role=combobox][aria-label^="New chat in"]')`)
      await activate(app, `document.querySelector('[role=option][aria-label^=Research]')`)
      await app.waitFor(owner, 'the Research draft')
      await choose(app, 'Notes')
      const project = `${workspace}?.title === ${JSON.stringify(folder)}`
      await app.waitFor(project, 'the project path')
      await app.eval(`${composer}.focus()`)
      await app.type('Unsent notes')
      const draft = `${composer}?.textContent === 'Unsent notes'`
      await app.waitFor(draft, 'draft text')

      await resize(app, 768)
      await app.waitFor(
        "!!document.querySelector('.portal-rail') && !document.querySelector('.portal-chats-panel')",
        'the rail only',
      )
      const key = { key: 'b', code: 'KeyB', windowsVirtualKeyCode: 66, modifiers: 2 }
      await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...key })
      await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...key })
      await app.waitFor(`!!${sheet} && ${owner}`, 'Ctrl+B opens the chat list')
      await resize(app, 320)
      await app.waitFor(
        `!!${compact} && !${sheet} && !document.querySelector('.portal-rail')`,
        'a leading compact toggle',
      )
      await activate(app, compact)
      await app.waitFor(`${sheet}?.contains(document.activeElement) && ${owner}`, 'focus inside the sheet')
      await app.press('Tab')
      expect(await app.eval(`${sheet}.contains(document.activeElement)`)).toBe(true)
      expect(
        await app.eval(
          `[...document.querySelectorAll('.portal-chats-panel,.portal-frame')].every(e=>e.scrollWidth===e.clientWidth)`,
        ),
      ).toBe(true)
      await app.screenshot(join(w.dir, 'compact-navigation.png'))
      await app.press('Escape')
      await app.waitFor(
        `!${sheet} && document.activeElement === ${compact}`,
        'Escape returns focus to the menu',
      )
      await app.press('Enter')
      await activate(app, `document.querySelector('.portal-chat-row-draft')?.closest('button')`)
      await app.waitFor(
        `!${sheet} && document.activeElement === ${composer}`,
        'selecting the draft resumes writing',
      )
      expect(await app.eval(`${draft} && ${project}`)).toBe(true)

      await activate(app, compact)
      await activate(app, `document.querySelector('.portal-nav-row[aria-label=Settings]')`)
      await app.waitFor(`!!document.querySelector('.sp-home') && !${sheet}`, 'Settings closes the sheet')
      await activate(app, compact)
      await activate(app, `document.querySelector('.portal-nav-row[aria-label=Chats]')`)
      await app.waitFor(`!${sheet} && ${draft} && ${project}`, 'the original project and draft')
      await resize(app, 1280)
      await app.waitFor(
        `!${compact} && !${sheet} && ${owner} && ${draft} && ${project}`,
        'the docked chat list and the same draft',
      )
    })
  } finally {
    w.close()
  }
}, 120_000)

test('portal: narrow chat search handles Escape before dismissing navigation', async () => {
  const w = await World.create([])
  try {
    const app = await w.launch()
    await guard(w, app, 'narrow-chat-search', async () => {
      const input = "document.querySelector('.portal-chat-search input')"
      const key = { key: 'f', code: 'KeyF', windowsVirtualKeyCode: 70, modifiers: 10 }
      await app.waitFor(`!!${composer}`, 'the composer')
      for (const width of [768, 400]) {
        await resize(app, width)
        const toggle = width === 400 ? compact : "document.querySelector('[data-slot=portal-sidebar-toggle]')"
        await app.waitFor(
          `!!${toggle} && !document.querySelector('.portal-chats-panel')`,
          'the resized navigation',
        )
        await app.eval(`${composer}.focus()`)
        await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...key })
        await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...key })
        await app.waitFor(`!!${sheet} && document.activeElement === ${input}`, 'Ctrl+Shift+F focuses search')
        await app.type('needle')
        await app.waitFor(`${input}?.value === 'needle'`, 'a filter')
        await app.press('Escape')
        await app.waitFor(
          `${input}?.value === '' && document.activeElement === ${input}`,
          'Escape clears search',
        )
        await app.press('Escape')
        await app.waitFor(
          `!${input} && document.activeElement?.matches('[data-open-chat-search]')`,
          'Escape returns to search toggle',
        )
        await app.press('Escape')
        await app.waitFor(
          `!${sheet} && document.activeElement === ${composer}`,
          'Escape returns to the composer',
        )
      }
    })
  } finally {
    w.close()
  }
}, 120_000)
