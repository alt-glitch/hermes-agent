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
const workspace = "document.querySelector('[data-status-item=workspace-cwd] button')"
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

const openLayout = async (app: AppWindow) => {
  const key = { key: '|', code: 'Backslash', modifiers: 10, windowsVirtualKeyCode: 220 }
  await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...key })
  await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...key })
}

test('portal: narrow Settings and the layout editor change the docked chats preference', async () => {
  const w = await World.create([])
  try {
    const app = await w.launch()
    await guard(w, app, 'narrow-layout', async () => {
      const panel = "document.querySelector('.portal-chats-panel')"
      await resize(app, 1280)
      await app.waitFor(`!!${composer} && !!${panel}`, 'chats docked')
      const chat = await app.eval('location.hash')
      await resize(app, 400)
      await app.waitFor(`!!${compact} && !${panel}`, 'compact navigation')
      await app.eval("location.hash='#/settings?tab=config:appearance'")
      const summary = '.s-appearance .s-disclosure:has(.s-theme-gallery) > summary'
      await app.waitFor(`!!document.querySelector('${summary}')`, 'advanced appearance')
      await app.click(summary)
      const setting = `document.querySelector('.s-appearance [role=switch][aria-label$=" sidebar"]')`
      await app.waitFor(`!!${setting}`, 'the sidebar setting')
      expect(await app.eval(`${setting}.getAttribute('aria-checked')`)).toBe('true')
      await app.eval(`${setting}.click()`)
      await app.waitFor(
        `${setting}.getAttribute('aria-checked') === 'false' && !${sheet}`,
        'hide docked chats',
      )
      await app.eval(`location.hash=${JSON.stringify(chat)}`)
      await resize(app, 1280)
      await app.waitFor(`!!${composer} && !${compact} && !${panel}`, 'saved hidden sidebar')

      await resize(app, 400)
      await app.waitFor(`!!${compact}`, 'the compact composer')
      await openLayout(app)
      const box = "document.querySelector('.layout-customize input[type=checkbox]')"
      await app.waitFor(`${box}?.checked === false`, 'hidden chats in the layout editor')
      await app.eval(`${box}.click()`)
      await app.waitFor(`${box}.checked && !${sheet}`, 'the layout changes without opening navigation')
      await app.press('Escape')
      await app.waitFor(`!${box} && !${sheet}`, 'the compact composer alone')
      await resize(app, 1280)
      await app.waitFor(`!!${composer} && !!${panel}`, 'chats docked again')
    })
  } finally {
    w.close()
  }
}, 120_000)

test('portal: the chat divider folds on a deep drag and remembers the width before it', async () => {
  const w = await World.create([])
  try {
    const app = await w.launch()
    await guard(w, app, 'chat-divider', async () => {
      const panel = "document.querySelector('.portal-chats-panel')"
      const divider = "document.querySelector('.portal-pane-resize')"
      const toggle = "document.querySelector('[data-slot=portal-sidebar-toggle]')"
      const width = (size: number) =>
        app.waitFor(`${panel}?.getBoundingClientRect().width === ${size}`, 'chat width ' + size)
      await resize(app, 1440)
      await width(340)
      await app.eval(`${divider}.focus()`)
      await app.press('ArrowRight')
      await width(356)
      const point = await app.eval<{ x: number; y: number }>(
        `(() => {const box=${divider}.getBoundingClientRect(); return {x:box.left,y:box.top+160}})()`,
      )
      const move = (type: string, dx: number) =>
        app.page.call('Input.dispatchMouseEvent', {
          type,
          x: point.x + dx,
          y: point.y,
          button: 'left',
          buttons: type === 'mouseReleased' ? 0 : 1,
          clickCount: 1,
        })
      await move('mousePressed', 0)
      await move('mouseMoved', -100)
      await width(280)
      await move('mouseMoved', -170)
      await width(0)
      await move('mouseMoved', -60)
      await width(296)
      await move('mouseMoved', -170)
      await move('mouseReleased', -170)
      await app.waitFor(`!${panel} && !${divider}`, 'the collapsed chat sidebar')
      await activate(app, toggle)
      await width(356)
      // Releasing capture without a pointer-up abandons the preview.
      await app.eval(
        `${divider}.addEventListener('pointerdown', e => e.target.dataset.pointer = e.pointerId, {once:true})`,
      )
      await move('mousePressed', 0)
      await move('mouseMoved', -170)
      await width(0)
      await app.eval(`${divider}.releasePointerCapture(Number(${divider}.dataset.pointer))`)
      await move('mouseMoved', -60)
      await move('mouseReleased', -60)
      await width(356)

      await move('mousePressed', 0)
      await move('mouseMoved', -56)
      await move('mouseReleased', -56)
      await width(300)
      await app.eval(`${divider}.focus()`)
      const jump = async (key: 'Home' | 'End') => {
        const code = { key, code: key, windowsVirtualKeyCode: key === 'Home' ? 36 : 35 }
        await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...code })
        await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...code })
      }
      await jump('Home')
      await width(280)
      await app.press('ArrowRight', 8)
      await width(344)
      await jump('End')
      await width(380)
      await app.press('Enter')
      await app.waitFor(`!${panel} && !${divider}`, 'Enter folds the chats')
      await activate(app, toggle)
      await width(380)

      await openLayout(app)
      const swap =
        "[...document.querySelectorAll('.layout-customize label')].find(e=>e.textContent.includes('Swap sidebar sides'))"
      await app.waitFor(`!!${swap}`, 'swap sides')
      await app.eval(`${swap}.click()`)
      await app.press('Escape')
      await app.waitFor(`${panel}.getBoundingClientRect().x > innerWidth / 2`, 'the right side')
      await app.eval(`${divider}.focus()`)
      await app.press('ArrowRight')
      await width(364)
    })
  } finally {
    w.close()
  }
}, 120_000)
