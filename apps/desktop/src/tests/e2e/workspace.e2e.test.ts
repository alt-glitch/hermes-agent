/** Project choices in both shells drive real relative tool calls, and survive a restart. */
import { afterEach, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { once } from 'node:events'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { pressKeys } from '../../../tests/e2e/harness'
import { guard, sendPrompt } from './conversation.e2e.test'
import { HERMES, World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const chip = 'button[aria-label="Workspace"]'
export const project = (w: World, name: string): string => {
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

export const choose = async (window: AppWindow, name: string): Promise<void> => {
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
    const other = project(w, 'Other console')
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
      const current = `document.querySelector('.workspace-terminal [role="tab"][aria-selected="true"]')?.title`
      await app.type('cd ' + JSON.stringify(other) + ' && export HERMES_DECK_TEST=second')
      await app.press('Enter')
      await app.waitFor(current + '===' + JSON.stringify(other), 'other shell changed folder')
      await choose(app, 'Other console')
      await folderShown(app, other)
      await choose(app, 'Console project')
      await folderShown(app, folder)
      await app.waitFor(current + '===' + JSON.stringify(folder), 'shell follows chosen project')
      expect(await app.eval(ready)).toBe(false)
      await app.click('button[aria-label="Hide terminal"]')
      await choose(app, 'Other console')
      await folderShown(app, other)
      await app.waitFor(current + '===' + JSON.stringify(other), 'hidden shell follows live cwd')
      expect(await app.eval("!!document.querySelector('.workspace-terminal[hidden]')")).toBe(true)
      await toggle()
      await app.waitFor(ready, 'linked shell focused after explicit reveal')
      await app.type('echo linked-$HERMES_DECK_TEST')
      await app.press('Enter')
      await app.waitFor(
        "document.querySelector('.workspace-console:not([hidden]) .xterm-rows')?.textContent.includes('linked-second')",
        'original second shell',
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
const fileListed = (name: string) => '!!(' + fileButton(name) + ')'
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

const gitProject = (w: World, name: string) => {
  const root = project(w, name)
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
  return { root, git }
}

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: workspace tree reveals ignored files per project including expanded subfolders`, async () => {
    const w = await World.create([])
    world = w
    const first = gitProject(w, 'Filtered project')
    const second = gitProject(w, 'Other tree')
    for (const { root } of [first, second]) {
      mkdirSync(join(root, 'notes'))
      mkdirSync(join(root, 'out'))
      mkdirSync(join(root, 'node_modules'))
      writeFileSync(join(root, '.gitignore'), '*.log\n')
      writeFileSync(join(root, 'build.log'), 'build')
      writeFileSync(join(root, 'notes', 'debug.log'), 'debug')
      writeFileSync(join(root, 'notes', 'doc.md'), '# Instructions')
    }
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    const show = 'button[aria-label="Show gitignored files"]'
    const hide = 'button[aria-label="Hide gitignored files"]'
    await guard(w, app, 'ignored-' + shell, async () => {
      await folderShown(app, 'Home')
      await choose(app, 'Filtered project')
      await folderShown(app, first.root)
      await app.click('button[aria-label="Show right sidebar"]')
      await pressButton(app, fileButton('notes'))
      await app.waitFor(fileListed('doc.md'), 'loaded subfolder')
      for (const name of ['out', 'build.log', 'debug.log'])
        expect(await app.eval(fileListed(name))).toBe(false)
      await app.click(show)
      for (const name of ['out', 'build.log', 'debug.log'])
        await app.waitFor(fileListed(name), 'show ' + name)
      expect(await app.eval(fileListed('node_modules'))).toBe(false)
      await choose(app, 'Other tree')
      await folderShown(app, second.root)
      await app.waitFor(fileListed('marker.txt'), 'fresh tree')
      expect(await app.eval(fileListed('build.log'))).toBe(false)
      await choose(app, 'Filtered project')
      await folderShown(app, first.root)
      await app.waitFor(fileListed('build.log'), 'saved project preference')
      await app.click(hide)
      await app.waitFor('!' + fileListed('build.log'), 'ignored again')
      writeFileSync(join(first.root, '.gitignore'), '')
      await app.waitFor(fileListed('build.log'), 'live ignore rules')
      expect(await app.eval(fileListed('out'))).toBe(false)
    })
  }, 120_000)

  test(`${shell}: workspace review stages one file, checks its diff and commits only that selection`, async () => {
    const w = await World.create([])
    world = w
    const { root, git } = gitProject(w, 'Git project')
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

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: workspace grid editor splits, merges and applies without losing the original draft`, async () => {
    const w = await World.create([])
    world = w
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    const box = 'document.querySelector("[data-composer-input]")'
    const zoneCount = "document.querySelectorAll('.zone-box').length"
    const paneCount = "document.querySelectorAll('[data-pane-active]').length"
    await guard(w, app, 'zones-' + shell, async () => {
      await app.waitFor(`!!${box}`, 'first draft')
      await app.eval(box + '.focus()')
      await app.type('Save my text')
      await editor(app)
      await pressButton(app, button('New grid layout'))
      await app.waitFor(`${zoneCount}===1`, 'fresh canvas')
      const rect = await app.eval<{ left: number; top: number; width: number; height: number }>(
        "document.querySelector('.zone-canvas').getBoundingClientRect().toJSON()",
      )
      const mouse = (type: string, column: number, row: number, shift = false) =>
        app.page.call('Input.dispatchMouseEvent', {
          type,
          button: 'left',
          buttons: type === 'mouseReleased' ? 0 : 1,
          modifiers: shift ? 8 : 0,
          clickCount: 1,
          x: rect.left + rect.width * column,
          y: rect.top + rect.height * row,
        })
      await mouse('mousePressed', 0.6, 0.5)
      await mouse('mouseReleased', 0.6, 0.5)
      await app.waitFor(`${zoneCount}===2`, 'column split')
      await mouse('mousePressed', 0.8, 0.4, true)
      await mouse('mouseReleased', 0.8, 0.4, true)
      await app.waitFor(`${zoneCount}===3`, 'row split')
      await mouse('mousePressed', 0.8, 0.1)
      await mouse('mouseMoved', 0.8, 0.7)
      await mouse('mouseReleased', 0.8, 0.7)
      await pressButton(app, button('Merge 2 zones'))
      await app.waitFor(`${zoneCount}===2`, 'shared side merged')
      await app.eval("document.querySelector('.zone-toolbar .app-dialog-input').focus()")
      await app.type('Work zones')
      await pressButton(app, button('Save & apply'))
      await app.waitFor(`${paneCount}===2 && ${box}?.textContent==='Save my text'`, 'draft inside grid')
      await app.waitFor("document.querySelector('.chat-split-edge')?.ariaValueNow==='60'", 'custom ratio')
      await editor(app)
      await pressButton(app, button('Reset'))
      await app.waitFor(`${paneCount}===1`, 'merged chat panes')
      await pressButton(app, button('Work zones'))
      await pressButton(app, button('Close'))
      await app.waitFor(`${paneCount}===2 && ${box}?.textContent==='Save my text'`, 'draft after reapplying')
    })
  }, 120000)
}

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: workspace worktree creates, reopens and converts branches while retaining the original draft`, async () => {
    const w = await World.create(
      [
        { tool_calls: [{ name: 'terminal', arguments: { command: 'cat marker.txt' } }] },
        { text: 'Checked worktree.' },
      ],
      { aux: 'Branch test' },
    )
    world = w
    const { root, git } = gitProject(w, 'Branch project')
    const tree = join(root, '.worktrees', 'topic-first')
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    await guard(w, app, 'worktree-' + shell, async () => {
      await folderShown(app, 'Home')
      await choose(app, 'Branch project')
      await folderShown(app, root)
      await app.eval("document.querySelector('[data-composer-input]').focus()")
      await app.type('Retain this draft')
      for (const type of ['rawKeyDown', 'keyUp']) {
        // oxlint-disable-next-line no-await-in-loop -- one chord
        await app.page.call('Input.dispatchKeyEvent', {
          type,
          key: 'B',
          code: 'KeyB',
          modifiers: 10,
          windowsVirtualKeyCode: 66,
        })
      }
      const field = 'document.querySelector(".worktree-form [name=branch]")'
      await app.waitFor(
        'document.querySelector(".worktree-form [name=base]")?.value==="main"',
        'default branch',
      )
      await app.eval(field + '.focus()')
      await app.type('wrong..name')
      await pressButton(app, button('New worktree'))
      await app.waitFor('!!document.querySelector(".worktree-form [role=alert]")', 'invalid branch error')
      expect(await app.eval(field + '.value')).toBe('wrong..name')
      await app.eval(field + '.select()')
      await app.type('topic/first')
      await pressButton(app, button('New worktree'))
      await folderShown(app, tree)
      expect(git('branch', '--show-current')).toBe('main')
      expect(git('-C', tree, 'branch', '--show-current')).toBe('topic/first')
      writeFileSync(join(tree, 'marker.txt'), 'distinct worktree contents')
      await sendPrompt(app, shell, 'Check the marker')
      await app.waitFor(
        "document.body.innerText.includes('Checked worktree.') && !document.querySelector('[aria-label=Stop]')",
        'worktree reply',
      )
      expect(readFileSync(join(w.dir, 'requests.jsonl'), 'utf8')).toContain('distinct worktree contents')
      await app.click('[role="tab"][aria-label="Retain this draft"]')
      await folderShown(app, root)
      expect(await app.eval("document.querySelector('[data-composer-input]').textContent")).toBe(
        'Retain this draft',
      )
      const convert = async (name: string) => {
        await choose(app, 'New worktree')
        await pressButton(app, button('Convert an existing branch'))
        await pressButton(
          app,
          `[...document.querySelectorAll('.worktree-option')].find(e=>e.querySelector('span:not([aria-hidden])').textContent===${JSON.stringify(name)})`,
        )
      }
      await convert('topic/first')
      await folderShown(app, tree)
      await convert('other')
      await folderShown(app, join(root, '.worktrees', 'other'))
      expect(git('worktree', 'list', '--porcelain').match(/^worktree /gm)).toHaveLength(3)
      await app.waitFor("!!document.querySelector('[data-branch=other]')", 'secondary checkout indicator')
      await choose(app, 'New conversation in topic/first')
      await folderShown(app, tree)
      await app.waitFor('!!document.querySelector(\'[data-branch="topic/first"]\')', 'reopened branch')
      const key = { key: 'k', code: 'KeyK', modifiers: 2, windowsVirtualKeyCode: 75 }
      await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...key })
      await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...key })
      await app.waitFor("document.activeElement?.getAttribute('role')==='combobox'", 'command palette')
      await app.type('Branch project')
      const command = shell === 'portal' ? 'New chat in Branch project' : 'New session in Branch project'
      await app.waitFor(
        `document.querySelector('[role=option][aria-selected=true] .truncate')?.textContent===${JSON.stringify(command)}`,
        'project command',
      )
      await app.press('Enter')
      await folderShown(app, root)
    })
  }, 120_000)
}

const diff = (text: string) =>
  "document.querySelector('.review-diff')?.textContent.includes(" + JSON.stringify(text) + ')'
const scope = (name: string) =>
  `[...document.querySelectorAll('.review-scopes button')].find(button=>button.textContent===${JSON.stringify(name)})`

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: workspace review compares against the last turn and distinguishes staged from unstaged text`, async () => {
    const w = await World.create([{ text: 'Ready for review.' }], { aux: 'Review test' })
    world = w
    const { root, git } = gitProject(w, 'Review folder')
    const base = git('rev-parse', 'HEAD')
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    await guard(w, app, 'review-turn-' + shell, async () => {
      await folderShown(app, 'Home')
      await choose(app, 'Review folder')
      await folderShown(app, root)
      await sendPrompt(app, shell, 'Check this project')
      await app.waitFor(
        "document.querySelector('.response-text')?.textContent.includes('Ready for review.')",
        'turn resolved',
      )
      writeFileSync(join(root, 'marker.txt'), 'in the new commit\n')
      git('add', 'marker.txt')
      git('commit', '-qm', 'next')
      writeFileSync(join(root, 'marker.txt'), 'index only\n')
      git('add', 'marker.txt')
      writeFileSync(join(root, 'marker.txt'), 'working copy only\n')
      mkdirSync(join(root, 'nested'))
      writeFileSync(join(root, 'nested', 'note.md'), 'new file text\n')
      const key = { key: 'g', code: 'KeyG', modifiers: 2, windowsVirtualKeyCode: 71 }
      await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...key })
      await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...key })
      const marker = 'document.querySelector(\'.review-file [title="marker.txt"]\')'
      const folder = 'document.querySelector(\'.review-folder [title="nested/"]\')'
      const note = 'document.querySelector(\'.review-file [title="nested/note.md"]\')'
      await app.waitFor(folder + "?.textContent.includes('+1')", 'folder totals')
      await pressButton(app, folder)
      await app.waitFor('!' + note + ' && !!' + marker, 'fold only nested files')
      await pressButton(app, folder)
      await pressButton(app, note + '?.parentElement.querySelector(\'[aria-label="Open file"]\')')
      await app.waitFor(
        "document.querySelector('.workspace-preview')?.textContent.includes('new file text')",
        'working file in review',
      )
      await app.click('.workspace-preview header button:last-child')
      await pressButton(app, 'document.querySelector(\'.review-scopes [aria-label="View as list"]\')')
      await app.waitFor(
        "!document.querySelector('.review-folder') && " + note + "?.textContent.includes('nested/note.md')",
        'flat paths',
      )
      await pressButton(app, marker)
      await app.waitFor(diff('+index only') + ' && ' + diff('-in the new commit'), 'staged version')
      await pressButton(app, "document.querySelector('.review-parts button:last-child')")
      await app.waitFor(diff('-index only') + ' && ' + diff('+working copy only'), 'unstaged version')
      await app.eval("document.querySelector('.review-commit textarea').focus()")
      await app.type('message survives inspection')
      await pressButton(app, scope('Last turn'))
      await app.waitFor(
        `document.querySelector('.review-scope-note code')?.title===${JSON.stringify(base)}`,
        'baseline captured with review closed',
      )
      expect(
        await app.eval(
          "!!document.querySelector('.review-commit, .review-file [aria-label=Revert], .review-file [aria-label=Stage]')",
        ),
      ).toBe(false)
      expect(await app.eval("!!document.querySelector('.review-folder')")).toBe(false)
      await pressButton(app, marker)
      await app.waitFor(
        diff('-Review folder file contents') + ' && ' + diff('+working copy only'),
        'since start',
      )
      await pressButton(app, 'document.querySelector(\'.review-file [title="nested/note.md"]\')')
      await app.waitFor(diff('+new file text'), 'new file in last-turn diff')
      await pressButton(app, scope('Uncommitted'))
      await app.waitFor(
        "document.querySelector('.review-commit textarea')?.value==='message survives inspection'",
        'commit draft intact',
      )
      expect(git('show', ':marker.txt')).toBe('index only')
      expect(readFileSync(join(root, 'marker.txt'), 'utf8')).toBe('working copy only\n')
    })
  }, 120000)
}

const fileMenu = async (app: AppWindow, name: string, action: string) => {
  const node = fileButton(name)
  await app.waitFor('!!' + node, 'entry ' + name)
  await app.eval(
    `(${node}).dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true,button:2,clientX:800,clientY:210}))`,
  )
  const item = `[...document.querySelectorAll('[role=menuitem]')].find(row=>row.textContent.trim()===${JSON.stringify(action)})`
  await pressButton(app, item)
  await app.waitFor("!document.querySelector('[role=menu]')", 'menu dismissed')
}

for (const shell of ['classic', 'portal'] as const) {
  test(`${shell}: workspace file tabs keep unsaved edits through swaps, close requests and folder rename`, async () => {
    const w = await World.create([])
    world = w
    const root = project(w, 'Open files')
    mkdirSync(join(root, 'notes'))
    writeFileSync(join(root, 'notes', 'intro.md'), '# Intro')
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    const selected = `document.querySelector('.workspace-file-tabs [role=tab][aria-selected=true]')`
    const count = "document.querySelectorAll('.workspace-file-tabs [role=tab]').length"
    const draft = "document.querySelector('.workspace-preview .cm-content')?.textContent"
    await guard(w, app, 'file-tabs-' + shell, async () => {
      await folderShown(app, 'Home')
      await choose(app, 'Open files')
      await folderShown(app, root)
      await app.click('button[aria-label="Show right sidebar"]')
      await pressButton(app, fileButton('notes'))
      await pressButton(app, fileButton('intro.md'))
      await app.waitFor("document.querySelector('.workspace-source h1')?.textContent==='Intro'", 'intro file')
      await pressButton(app, fileButton('marker.txt'))
      await app.waitFor(count + '===2 && ' + selected + "?.title.endsWith('/marker.txt')", 'second tab')
      await pressButton(app, previewButton('Edit'))
      await app.waitFor("document.activeElement.matches('.cm-content')", 'editable file')
      await app.type('Edited ')
      await app.waitFor(draft + "?.startsWith('Edited ')", 'unsaved text')
      await app.click('.workspace-file-tabs [role=tab]')
      await app.waitFor(selected + "?.title.endsWith('/notes/intro.md')", 'first tab')
      await fileMenu(app, 'notes', 'Rename…')
      const input = 'document.querySelector(\'.app-dialog input[aria-label="New name"]\')'
      await app.waitFor('!!' + input, 'renaming folder')
      await app.eval(input + '.select()')
      await app.type('manual')
      await app.press('Enter')
      await app.waitFor(selected + "?.title.endsWith('/manual/intro.md')", 'retargeted file tab')
      await app.click('.workspace-file-tabs button[aria-label="Close marker.txt"]')
      await app.waitFor(
        count + '===2 && ' + draft + "?.startsWith('Edited ')",
        'closing brings back dirty editor',
      )
      await app.click('button[aria-label="Hide right sidebar"]')
      await app.waitFor("!document.querySelector('.workspace-panel')", 'hidden')
      await app.click('button[aria-label="Show right sidebar"]')
      await app.waitFor(draft + "?.startsWith('Edited ')", 'draft restored')
      expect(readFileSync(join(root, 'marker.txt'), 'utf8')).toBe('Open files file contents')
      await pressButton(app, previewButton('Save'))
      await app.waitFor("!document.querySelector('.cm-editor')", 'edit saved')
      expect(readFileSync(join(root, 'marker.txt'), 'utf8')).toBe('Edited Open files file contents')
      await app.click('.workspace-file-tabs button[aria-label="Close marker.txt"]')
      await app.waitFor(
        count + '===1 && ' + selected + "?.title.endsWith('/manual/intro.md')",
        'other preview',
      )
    })
  }, 120000)

  test(`${shell}: workspace files copy relative paths, add references and drag into the draft without uploading`, async () => {
    const w = await World.create([{ text: 'I received the paths.' }], { aux: 'File refs' })
    world = w
    const root = project(w, 'Reference project')
    mkdirSync(join(root, 'notes'))
    writeFileSync(join(root, 'notes', 'draft #1.md'), 'private-unread-file-text')
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    await guard(w, app, 'file-refs-' + shell, async () => {
      await folderShown(app, 'Home')
      await choose(app, 'Reference project')
      await folderShown(app, root)
      const box = "document.querySelector('[data-pane-active=true] [data-composer-input]')"
      await app.eval(box + '.focus()')
      await app.type('Look at')
      await app.click('button[aria-label="Show right sidebar"]')
      await pressButton(app, fileButton('notes'))
      await app.waitFor('!!' + fileButton('draft #1.md'), 'nested row')
      await app.eval("document.querySelector('.workspace-tree [role=tree]').focus()")
      await app.page.call('Input.dispatchKeyEvent', {
        type: 'rawKeyDown',
        key: 'F2',
        code: 'F2',
        windowsVirtualKeyCode: 113,
      })
      await app.page.call('Input.dispatchKeyEvent', {
        type: 'keyUp',
        key: 'F2',
        code: 'F2',
        windowsVirtualKeyCode: 113,
      })
      await app.waitFor(
        `!!document.querySelector('.app-dialog input[aria-label="New name"]')`,
        'keyboard rename',
      )
      await app.press('Escape')
      await app.waitFor("!document.querySelector('.app-dialog')", 'closed rename')
      await fileMenu(app, 'draft #1.md', 'Copy relative path')
      expect(await app.eval("window.hermes.invoke('clipboard.readText')")).toBe('notes/draft #1.md')
      await fileMenu(app, 'notes', 'Add to chat')
      await app.waitFor(
        box +
          '===document.activeElement && ' +
          box +
          ".querySelector('[data-ref=folder]')?.textContent==='notes/'",
        'folder added to active chat',
      )
      await app.eval(`{
        const transfer=new DataTransfer()
        const item=${fileButton('draft #1.md')}
        const input=${box}
        for(const [target,type] of [[item,'dragstart'],[input,'dragover'],[input,'drop'],[input,'drop'],[item,'dragend']]) {
          target.dispatchEvent(new DragEvent(type,{dataTransfer:transfer,bubbles:true,cancelable:true}))
        }
      }`)
      await app.waitFor(box + ".querySelectorAll('.composer-chip').length===2", 'single-use file drop')
      expect(await app.eval(box + ".querySelector('[data-ref=file]').textContent")).toBe('notes/draft #1.md')
      expect(await app.eval("!!document.querySelector('.composer-attachment')")).toBe(false)
      await app.press('Enter')
      await app.waitFor(
        "document.querySelector('.response-text')?.textContent.includes('I received the paths.')",
        'file reference prompt',
      )
      const body = JSON.stringify(w.requests().find(request => request.body['stream'] === true)?.body)
      expect(body).toContain('Look at @folder:notes/ @file:`notes/draft #1.md`')
      expect(body).not.toContain('private-unread-file-text')
    })
  }, 120000)
}

for (const shell of ['classic', 'portal'] as const) {
  test(
    shell + ': terminal file drop inserts one literal argument and waits for Enter',
    async () => {
      const w = await World.create([])
      world = w
      const root = project(w, 'Shell drop')
      const name = "Don't expand $HOME #1.md"
      writeFileSync(join(root, name), 'literal file path reached the shell\n')
      const app = await w.launch({
        prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
      })
      await guard(w, app, 'terminal-drop-' + shell, async () => {
        await folderShown(app, 'Home')
        await choose(app, 'Shell drop')
        await folderShown(app, root)
        await app.click('button[aria-label="Show right sidebar"]')
        const row = fileButton(name)
        await app.waitFor('!!' + row, 'file row')
        pressKeys('Control_L', 'grave')
        const input = "document.querySelector('.workspace-xterm[data-terminal-status=live] textarea')"
        const output = "document.querySelector('.xterm-rows')?.textContent"
        await app.waitFor(input + '===document.activeElement', 'focused terminal')
        await app.type('CHECK=ready; echo shell-$CHECK')
        await app.press('Enter')
        await app.waitFor(output + ".includes('shell-ready')", 'shell prompt')
        await app.type('cat ')
        await app.eval(
          '{' +
            'const transfer=new DataTransfer(), row=' +
            row +
            ', input=' +
            input +
            ';' +
            "for(const [target,type] of [[row,'dragstart'],[input,'dragover'],[input,'drop'],[input,'drop'],[row,'dragend']])" +
            'target.dispatchEvent(new DragEvent(type,{dataTransfer:transfer,bubbles:true,cancelable:true}));' +
            '}',
        )
        await app.waitFor(output + ".includes('$HOME #1.md')", 'literal path in shell')
        const marker = 'literal file path reached the shell'
        expect(await app.eval<string>(output)).not.toContain(marker)
        await app.press('Enter')
        await app.waitFor(output + ".includes('" + marker + "')", 'file read after Enter')
        expect((await app.eval<string>(output)).split(marker)).toHaveLength(2)
      })
    },
    120000,
  )
}

const publish = (label: string) =>
  "[...document.querySelectorAll('.review-publish button')].find(e=>e.textContent.trim()===" +
  JSON.stringify(label) +
  ')'

for (const shell of ['classic', 'portal'] as const) {
  test(
    shell + ': workspace review publishes only on confirmation and retries an incomplete lookup',
    async () => {
      const w = await World.create([])
      world = w
      const { root, git } = gitProject(w, 'Publish folder')
      git('switch', 'other')
      const remote = join(w.dir, 'local.git')
      git('init', '--bare', '-q', remote)
      git('remote', 'add', 'origin', remote)
      const gh = join(w.dir, 'fake-gh')
      const answer = join(w.dir, 'answer')
      const receipt = join(w.dir, 'created')
      writeFileSync(answer, '{"data":{"repository":null},"errors":[{"message":"retry"}]}')
      writeFileSync(
        gh,
        `#!/bin/sh
set -eu
dir=$(dirname "$0")
case "$1 $2" in
  'repo view') echo sample/example ;;
  'api graphql') cat "$dir/answer" ;;
  'pr create')
    printf '%s\\n' "$*" >> "$dir/created"
    echo https://example.invalid/sample/example/pull/7
    ;;
  *) exit 1 ;;
esac
`,
        { mode: 0o700 },
      )
      const app = await w.launch({
        prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
        env: { HERMES_DESKTOP_GH: gh, HOME: w.dir },
      })
      await guard(w, app, 'review-publish-' + shell, async () => {
        await folderShown(app, 'Home')
        await choose(app, 'Publish folder')
        await folderShown(app, root)
        const key = { key: 'g', code: 'KeyG', modifiers: 2, windowsVirtualKeyCode: 71 }
        await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...key })
        await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...key })
        await pressButton(app, publish('Pull request'))
        await app.waitFor(
          "document.querySelector('.workspace-panel [role=alert]')?.textContent.includes('Could not check')",
          'lookup incomplete',
        )
        writeFileSync(answer, '{"data":{"repository":{"b0":{"nodes":[]}}}}')
        await pressButton(app, publish('Pull request'))
        await app.waitFor(
          "document.querySelector('.app-dialog')?.textContent.includes('draft pull request')",
          'create confirmation',
        )
        await pressButton(app, button('Cancel'))
        expect(git('branch', '--remotes')).toBe('')
        await pressButton(app, publish('Push'))
        await pressButton(app, button('Push'))
        await app.waitFor(
          '!' + publish('Push') + "?.disabled && !document.querySelector('.app-dialog')",
          'local push',
        )
        expect(git('rev-parse', 'origin/other')).toBe(git('rev-parse', 'HEAD'))
        await pressButton(app, publish('Pull request'))
        await pressButton(app, button('Create PR'))
        await app.waitFor(
          publish('Open PR') + "?.title==='https://example.invalid/sample/example/pull/7'",
          'draft link available',
        )
        expect(readFileSync(receipt, 'utf8')).toBe('pr create --fill --draft --head other\n')
      })
    },
    120000,
  )
}
