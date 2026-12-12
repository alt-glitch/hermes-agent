/** Project choices in both shells drive real relative tool calls, and survive a restart. */
import { afterEach, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { once } from 'node:events'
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

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: workspace review stages one file, checks its diff and commits only that selection`, async () => {
    const w = await World.create([])
    world = w
    const root = project(w, 'Git project')
    const git = (...args: string[]) => {
      const result = spawnSync('git', args, {
        cwd: root,
        env: { PATH: process.env['PATH'], HOME: w.dir, GIT_CONFIG_NOSYSTEM: '1' },
        encoding: 'utf8',
      })
      if (result.status !== 0) throw new Error(result.stderr)
      return result.stdout.trim()
    }
    git('init', '-q', '-b', 'main')
    git('config', 'user.name', 'Desktop Test')
    git('config', 'user.email', 'test@localhost')
    git('add', 'marker.txt')
    git('commit', '-qm', 'first')
    git('branch', 'other')
    writeFileSync(join(root, 'marker.txt'), 'replacement\n')
    writeFileSync(join(root, 'more.txt'), 'other\n')
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    await guard(w, app, 'review-' + shell, async () => {
      await folderShown(app, 'Home')
      await choose(app, 'Git project')
      await folderShown(app, root)
      for (const type of ['rawKeyDown', 'keyUp']) {
        // oxlint-disable-next-line no-await-in-loop -- one chord
        await app.page.call('Input.dispatchKeyEvent', {
          type,
          key: 'g',
          code: 'KeyG',
          modifiers: 2,
          windowsVirtualKeyCode: 71,
        })
      }
      const row = '.review-file:has([title="marker.txt"])'
      const button = (label: string) => `document.querySelector('${row} [aria-label="${label}"]')`
      await pressButton(app, `document.querySelector('${row} [title="marker.txt"]')`)
      await app.waitFor(
        "document.querySelector('.review-diff')?.textContent.includes('+replacement')",
        'new line',
      )
      await pressButton(app, button('Stage'))
      await pressButton(app, button('Unstage'))
      await pressButton(app, button('Stage'))
      await app.waitFor(`!!${button('Unstage')}`, 'restaged')
      await app.waitFor("!!document.querySelector('.review-commit textarea:enabled')", 'commit enabled')
      await app.eval("document.querySelector('.review-commit textarea').focus()")
      await app.type('changed one')
      await pressButton(
        app,
        `[...document.querySelectorAll('.review-commit button')].find(e=>e.textContent==='Commit')`,
      )
      await app.waitFor(
        `!document.querySelector('${row}') && !!document.querySelector('.review-file [title="more.txt"]')`,
        'committed selected file',
      )
      expect(git('log', '-1', '--format=%s')).toBe('changed one')
      expect(git('status', '--short')).toBe('?? more.txt')
      await pressButton(app, `document.querySelector('.review-file [aria-label="Revert"]')`)
      await pressButton(
        app,
        `[...document.querySelectorAll('.app-dialog button')].find(e=>e.textContent==='Revert')`,
      )
      await app.waitFor(
        "document.querySelector('.review-files')?.textContent.includes('No changes')",
        'clean',
      )
      expect(git('status', '--short')).toBe('')
      await app.eval(
        `{const select=document.querySelector('.workspace-heading select'); select.value='other';select.dispatchEvent(new Event('change',{bubbles:true}))}`,
      )
      await app.waitFor(
        "document.querySelector('.workspace-heading select')?.value==='other'",
        'branch switch',
      )
      expect(git('branch', '--show-current')).toBe('other')
      await app.click('.workspace-panel [aria-label="File system"]')
      await app.waitFor("!!document.querySelector('.workspace-tree')", 'back to files')
    })
  }, 120_000)
}

const editor = async (window: AppWindow) => {
  for (const type of ['rawKeyDown', 'keyUp']) {
    // oxlint-disable-next-line no-await-in-loop -- one chord
    await window.page.call('Input.dispatchKeyEvent', {
      type,
      key: '|',
      code: 'Backslash',
      modifiers: 10,
      windowsVirtualKeyCode: 220,
    })
  }
  await window.waitFor("!!document.querySelector('.layout-customize')", 'layouts', 5000)
}
const button = (name: string) =>
  `[...document.querySelectorAll('.app-dialog button')].find(e=>e.textContent.trim()===${JSON.stringify(name)})`
const x = (selector: string) => `document.querySelector('${selector}').getBoundingClientRect().x`

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: workspace layout swaps sides, saves widths and reapplies a template after restart`, async () => {
    const w = await World.create([])
    world = w
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    const chat = shell === 'portal' ? '.portal-chats-panel' : '.classic-sidebar'
    const splitter = '.' + shell + '-pane-resize'
    const wide = (shell === 'portal' ? 340 : 260) + 16
    const swapped = `${x(chat)} > ${x('.workspace-panel')}`
    await guard(w, app, 'layout-' + shell, async () => {
      await folderShown(app, 'Home')
      await app.click('button[aria-label="Show right sidebar"]')
      await app.eval(`document.querySelector('${splitter}').focus()`)
      await app.page.call('Input.dispatchKeyEvent', {
        type: 'rawKeyDown',
        key: 'ArrowRight',
        code: 'ArrowRight',
        windowsVirtualKeyCode: 39,
      })
      await app.page.call('Input.dispatchKeyEvent', {
        type: 'keyUp',
        key: 'ArrowRight',
        code: 'ArrowRight',
        windowsVirtualKeyCode: 39,
      })
      await app.waitFor(
        `document.querySelector('${splitter}').ariaValueNow==='${wide}'`,
        'increased width',
        5000,
      )
      await editor(app)
      await app.eval(
        `[...document.querySelectorAll('.layout-customize label')].find(e=>e.textContent.includes('Swap sidebar sides')).click()`,
      )
      await app.waitFor(swapped, 'swapped sides', 5000)
      await app.eval("document.querySelector('.layout-template input').focus()")
      await app.type('My layout')
      await pressButton(app, button('Save'))
      await pressButton(app, button('Close'))
      // Chromium flushes localStorage on clean shutdown.
      if (!app.process) throw new Error('Missing Electron process')
      const exited = once(app.process, 'exit')
      await app.eval("window.hermes.send('app.quit')")
      expect((await exited)[0]).toBe(0)
    })
    const restarted = await w.launch()
    await guard(w, restarted, 'restored-' + shell, async () => {
      await folderShown(restarted, 'Home')
      await restarted.waitFor(swapped, 'restored sides', 5000)
      await editor(restarted)
      await pressButton(restarted, button('Reset'))
      await restarted.waitFor("!document.querySelector('.workspace-panel')", 'no files after reset', 5000)
      await pressButton(restarted, button('My layout'))
      await restarted.waitFor(swapped, 'reapplied sides', 5000)
      await pressButton(restarted, button('Close'))
      expect(await restarted.eval(`document.querySelector('${chat}').getBoundingClientRect().width`)).toBe(
        wide,
      )
    })
  }, 120_000)
}
