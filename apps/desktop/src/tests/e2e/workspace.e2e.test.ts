/** Project choices drive real relative tool calls, and survive a restart. */
import { afterEach, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { once } from 'node:events'
import { existsSync, mkdirSync, readFileSync, statSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { pressKeys } from '../../../tests/e2e/harness'
import { recoveryPath } from '../../../main/workspace/recovery'
import { guard, sendPrompt } from './conversation.e2e.test'
import { HERMES, World, AppWindow, Page, until } from './world'
import { nativePdf, pdfSample } from './pdf'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const chip = '[data-status-item="workspace-cwd"] button'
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

test(`portal: workspace project switches the agent folder and survives restart`, async () => {
  const tool = { tool_calls: [{ name: 'terminal', arguments: { command: 'cat marker.txt' } }] }
  const w = await World.create([tool, { text: 'First answer.' }, tool, { text: 'Second answer.' }], {
    aux: 'Workspace check',
  })
  world = w
  const first = project(w, 'Alpha folder')
  const second = project(w, 'Other project')
  const app = await w.launch()
  let route = ''
  await guard(w, app, 'workspace-portal', async () => {
    await folderShown(app, 'Home')
    await choose(app, 'Alpha folder')
    await folderShown(app, first)
    await sendPrompt(app, 'Read the marker')
    await app.waitFor(
      `document.body.innerText.includes('First answer.') && !document.querySelector('[aria-label="Stop"]')`,
      'first reply',
    )
    await folderShown(app, first)
    route = await app.eval<string>('location.hash')
    await choose(app, 'Other project')
    await folderShown(app, second)
    await sendPrompt(app, 'Read it again')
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
  await guard(w, restarted, 'workspace-restart-portal', async () => {
    await folderShown(restarted, 'Home')
    await restarted.eval(`location.hash=${JSON.stringify(route)}`)
    await folderShown(restarted, second)
    await restarted.waitFor(`document.body.innerText.includes('Second answer.')`, 'reopened history')
  })
}, 120_000)

test('portal: a URL gateway only opens a labeled device shell without the remote cwd or credentials', async () => {
  const device = await World.create([])
  world = device
  writeFileSync(join(device.dir, 'marker.txt'), 'device home only')
  const remote = await World.create([])
  try {
    const folder = project(remote, 'Server project')
    const gateway = spawnSync(HERMES, ['gateway', 'ensure', '--json'], {
      cwd: remote.dir,
      env: { ...process.env, HOME: remote.dir, HERMES_HOME: remote.home },
      timeout: 60_000,
    })
    expect(gateway.status).toBe(0)
    const endpoint = JSON.parse(readFileSync(join(remote.home, 'rpc', 'endpoint.json'), 'utf8')) as {
      http_origin: string
      token: string
    }
    const app = await device.launch({
      env: {
        HOME: device.dir,
        USERPROFILE: device.dir,
        HERMES_DESKTOP_SHELL: '/bin/sh',
        HERMES_DESKTOP_REMOTE_URL: endpoint.http_origin,
        HERMES_DESKTOP_REMOTE_TOKEN: endpoint.token,
      },
    })
    await guard(device, app, 'gateway-terminal-device', async () => {
      await folderShown(app, 'Home')
      await choose(app, 'Server project')
      await folderShown(app, folder)
      await app.click('button[aria-label="Show right sidebar"]')
      const opener = '.workspace-panel button[aria-label="Terminal · This device"]'
      await app.waitFor(`!!document.querySelector('${opener}')`, 'visible local destination')
      expect(await app.text('.workspace-panel')).toContain('Server project')
      expect(await app.text('.workspace-panel')).not.toContain('No project open')
      await app.click('.workspace-panel .workspace-empty button')
      await app.waitFor(
        "document.querySelector('.remote-picker header > span')?.title===" + JSON.stringify(folder),
        'draft folder on the gateway',
      )
      await app.press('Escape')
      await app.waitFor("!document.querySelector('.remote-picker')", 'picker closed')
      expect(await app.eval("!!document.querySelector('.workspace-terminal')")).toBe(false)
      const gatewayFolder = JSON.stringify(folder)
      expect(
        await app.eval(`window.hermes.invoke('connections.list').then(view =>
        window.hermes.invoke('terminal.start', {cols: 80, rows: 24, cwd: ${gatewayFolder},
          owner: {gateway: view.active, generation: view.generation, profile: 'default', ssh: false}})
      ).then(value=>value.ok)`),
      ).toBe(false)
      await app.click(opener)
      await app.waitFor(
        "document.querySelector('[data-terminal-status=live] textarea')===document.activeElement",
        'device shell',
      )
      expect(await app.text('.workspace-terminal-host')).toBe('This device')
      await app.type('test -z "$HERMES_DESKTOP_REMOTE_TOKEN$HERMES_DESKTOP_REMOTE_URL" && cat marker.txt')
      await app.press('Enter')
      await app.waitFor(
        "document.querySelector('.xterm-rows')?.textContent.includes('device home only')",
        'local home without remote credentials',
      )
      expect(device.requests()).toHaveLength(0)
      expect(remote.requests()).toHaveLength(0)
    })
  } finally {
    remote.close()
  }
}, 120_000)

test(`portal: workspace terminal runs in the project and retains the shell while hidden`, async () => {
  const w = await World.create([])
  world = w
  const folder = project(w, 'Console project')
  const other = project(w, 'Other console')
  const app = await w.launch()
  await guard(w, app, 'terminal-portal', async () => {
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

const fileButton = (name: string) =>
  `[...document.querySelectorAll('.workspace-entry')].find(e=>e.textContent.trim()===${JSON.stringify(name)})`
const fileListed = (name: string) => '!!(' + fileButton(name) + ')'
const previewButton = (name: string) =>
  `[...document.querySelectorAll('.workspace-preview button')].find(e=>e.textContent.trim()===${JSON.stringify(name)})`
const pressButton = async (app: AppWindow, button: string) => {
  await app.waitFor(`!!(${button}) && !(${button}).disabled`, button, 8_000)
  await app.eval(`(${button}).click()`)
}

test('portal: the workspace PDF viewer opens a local document, rejects a disguised page and drops stale bytes', async () => {
  const w = await World.create([])
  world = w
  const root = project(w, 'Documents')
  const path = join(root, 'report.pdf')
  writeFileSync(path, pdfSample())
  const app = await w.launch()
  await guard(w, app, 'pdf-local', async () => {
    await folderShown(app, 'Home')
    await choose(app, 'Documents')
    await folderShown(app, root)
    await app.click('button[aria-label="Show right sidebar"]')
    await pressButton(app, fileButton('report.pdf'))
    const first = await nativePdf(app)
    expect(await app.eval(`!!(${previewButton('Edit')})`)).toBe(false)
    await app.screenshot(join(w.dir, 'pdf-local.png'))
    writeFileSync(path, '<html><title>Disguised page</title></html>')
    await app.waitFor(
      "!!document.querySelector('.workspace-source [role=alert]') && !document.querySelector('iframe.workspace-pdf')",
      'non-PDF refused',
    )
    expect(await app.text('.workspace-preview')).not.toContain('Disguised page')
    writeFileSync(path, pdfSample())
    expect(await nativePdf(app)).not.toBe(first)
    await pressButton(app, fileButton('marker.txt'))
    await app.waitFor("!document.querySelector('iframe.workspace-pdf')", 'PDF closed')
  })
}, 120_000)

test('portal: review an interrupted save after restart without replacing newer edits', async () => {
  const w = await World.create([])
  world = w
  const root = project(w, 'Restore')
  const path = join(root, 'marker.txt')
  const app = await w.launch()
  await guard(w, app, 'before-recovery', async () => {
    await folderShown(app, 'Home')
    await choose(app, 'Restore')
    await folderShown(app, root)
  })
  // A crash after sync and a short rewrite leaves a complete private copy.
  const text = 'Recovered draft'
  const copy = await recoveryPath(
    join(w.userData, 'recovery'),
    path,
    statSync(path, { bigint: true }),
    [w.home, 'default'].join('\0'),
    Buffer.from(text),
  )
  writeFileSync(copy, text, { mode: 0o600 })
  writeFileSync(path, 'partial')
  const next = await w.launch()
  await guard(w, next, 'file-recovery', async () => {
    await next.waitFor(`!!document.querySelector('${chip}')`, 'workspace picker')
    if (await next.eval(`document.querySelector('${chip}').title==='Home'`)) await choose(next, 'Restore')
    await folderShown(next, root)
    await next.click('button[aria-label="Show right sidebar"]')
    await pressButton(next, fileButton('marker.txt'))
    const review = previewButton('Review copy')
    await next.waitFor(`!!(${review})`, 'offer the recovery copy', 5000)
    expect(
      await next.eval(
        `window.hermes.invoke('fs.readText', {path:${JSON.stringify(path)},profile:'elsewhere'}).then(file=>file.ok && !file.value.recovery)`,
      ),
    ).toBe(true)
    await next.screenshot(join(w.dir, 'recovery-copy.png'))
    expect(await next.text('.workspace-source')).toContain('partial')
    expect(await next.text('.workspace-preview')).not.toContain(text)
    const openDraft = async () => {
      await pressButton(next, review)
      await next.waitFor(
        `document.querySelector('.cm-content')?.innerText.includes('${text}')`,
        'review recovered text',
      )
    }
    await openDraft()
    await pressButton(next, previewButton('Cancel'))
    expect(readFileSync(path, 'utf8')).toBe('partial')
    expect(readFileSync(copy, 'utf8')).toBe(text)
    await openDraft()
    writeFileSync(path, 'changed elsewhere')
    await pressButton(next, previewButton('Save'))
    await next.waitFor(`!!(${previewButton('Discard & reload')})`, 'conflict')
    expect(readFileSync(path, 'utf8')).toBe('changed elsewhere')
    await pressButton(next, previewButton('Discard & reload'))
    await openDraft()
    await pressButton(next, previewButton('Save'))
    await next.waitFor("!document.querySelector('.cm-editor')", 'restored file')
    expect(readFileSync(path, 'utf8')).toBe(text)
    expect(existsSync(copy)).toBe(false)
    expect(await next.eval(`!!(${review})`)).toBe(false)
  })
}, 120_000)

test('portal: a relative delivery and its workspace file share the unsaved edit', async () => {
  const w = await World.create([{ text: 'Your notes.\nMEDIA:./marker.txt' }], { aux: 'Notes' })
  world = w
  const root = project(w, 'Notes')
  const path = join(root, 'marker.txt')
  const app = await w.launch()
  await guard(w, app, 'delivery-draft', async () => {
    await folderShown(app, 'Home')
    await choose(app, 'Notes')
    await folderShown(app, root)
    await sendPrompt(app, 'Prepare my notes')
    const delivered = '.inline-delivery button[title="marker.txt"]'
    await app.waitFor(`!!document.querySelector('${delivered}')`, 'delivered workspace text')
    await app.click(delivered)
    await pressButton(app, previewButton('Edit'))
    await app.waitFor("document.activeElement.matches('.cm-content')", 'delivery editor')
    await app.type('Revised ')
    await app.click('.workspace-preview [aria-label="Close preview pane"]')
    await app.waitFor('!document.querySelector(".library-preview")', 'closed delivery')
    expect(readFileSync(path, 'utf8')).toBe('Notes file contents')
    await app.click('button[aria-label="Show right sidebar"]')
    await pressButton(app, fileButton('marker.txt'))
    await app.waitFor(
      `document.querySelector('.workspace-preview .cm-content')?.textContent.includes('Revised Notes file contents')`,
      'same unsaved text in the workspace tree',
      8000,
    )
    await app.click(delivered)
    await app.waitFor(
      "document.activeElement.matches('.library-preview .cm-content')",
      'shared editor in delivery',
    )
    await app.type('More ')
    await app.click('.library-preview .workspace-preview [aria-label="Close preview pane"]')
    await app.waitFor(
      `!document.querySelector(".library-preview") && document.querySelector('.workspace-preview .cm-content')?.textContent.includes('More Revised Notes file contents')`,
      'the mounted workspace editor follows the delivery edit',
      8000,
    )
    await pressButton(app, previewButton('Save'))
    await app.waitFor('!document.querySelector(".cm-editor")', 'saved delivery')
    expect(readFileSync(path, 'utf8')).toBe('More Revised Notes file contents')
    await app.click(delivered)
    await app.waitFor(
      `document.querySelector('.library-preview .workspace-source')?.textContent.includes('More Revised Notes file contents')`,
      'delivery reopens the saved version',
    )
    expect(await app.eval('!!document.querySelector(".library-preview .cm-editor")')).toBe(false)
  })
}, 120_000)

test(`portal: workspace tree watches edits and protects a conflicting save`, async () => {
  const w = await World.create([])
  world = w
  const root = project(w, 'File project')
  const folder = join(root, 'notes')
  mkdirSync(folder)
  const path = join(folder, 'hello.md')
  writeFileSync(path, '# Before')
  const app = await w.launch()
  await guard(w, app, 'tree-portal', async () => {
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

test(`portal: workspace tree reveals ignored files per project including expanded subfolders`, async () => {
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
  const app = await w.launch()
  const show = 'button[aria-label="Show gitignored files"]'
  const hide = 'button[aria-label="Hide gitignored files"]'
  await guard(w, app, 'ignored-portal', async () => {
    await folderShown(app, 'Home')
    await choose(app, 'Filtered project')
    await folderShown(app, first.root)
    await app.click('button[aria-label="Show right sidebar"]')
    await pressButton(app, fileButton('notes'))
    await app.waitFor(fileListed('doc.md'), 'loaded subfolder')
    for (const name of ['out', 'build.log', 'debug.log']) expect(await app.eval(fileListed(name))).toBe(false)
    await app.click(show)
    for (const name of ['out', 'build.log', 'debug.log']) await app.waitFor(fileListed(name), 'show ' + name)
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

test('portal: Review actions follow the exact nested file into a draft, preview, index and file tree', async () => {
  const w = await World.create([])
  world = w
  const { root, git } = gitProject(w, 'Review actions')
  const relative = 'notes/latest/marker.txt'
  const path = join(root, relative)
  git('switch', '-q', 'other')
  mkdirSync(join(root, 'notes', 'latest'), { recursive: true })
  writeFileSync(path, 'earlier contents')
  git('add', relative)
  git('commit', '-qm', 'add nested marker')
  writeFileSync(path, 'nested changes')
  const app = await w.launch()
  await guard(w, app, 'review-actions', async () => {
    await folderShown(app, 'Home')
    await choose(app, 'Review actions')
    await folderShown(app, root)
    await app.click('button[aria-label="Show right sidebar"]')
    const review = '.workspace-panel [aria-label="Review"]'
    await app.click(review)
    const node = 'document.querySelector(\'.review-file [title="notes/latest/marker.txt"]\')'
    const menu = async (label: string) => {
      await app.waitFor('!!' + node, 'changed file')
      await app.eval(
        node +
          ".dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true,button:2,clientX:940,clientY:220}))",
      )
      const item = `[...document.querySelectorAll('[role=menuitem]')].find(row=>row.textContent.trim()===${JSON.stringify(label)})`
      await pressButton(app, item)
      await app.waitFor("!document.querySelector('[role=menu]')", 'menu dismissed')
    }
    await menu('Copy path')
    expect(await app.eval("window.hermes.invoke('clipboard.readText')")).toBe(path)
    await menu('Copy relative path')
    expect(await app.eval("window.hermes.invoke('clipboard.readText')")).toBe(relative)
    await menu('Open changes')
    await app.waitFor(
      "document.querySelector('.review-diff')?.textContent.includes('+nested changes')",
      'nested diff',
    )
    await menu('Open file')
    const source = "document.querySelector('.workspace-preview .workspace-source')?.textContent"
    await app.waitFor(source + "?.includes('nested changes')", 'working file')
    await app.click('.workspace-preview header button:last-child')
    await menu('Stage')
    await app.waitFor("!!document.querySelector('.review-file [aria-label=Unstage]')", 'staged')
    expect(git('diff', '--cached', '--name-only')).toBe(relative)
    await menu('Unstage')
    await app.waitFor("!!document.querySelector('.review-file [aria-label=Stage]')", 'unstaged')
    expect(git('diff', '--cached', '--name-only')).toBe('')
    await menu('Revert')
    await app.waitFor("!!document.querySelector('.app-dialog')", 'confirmation')
    await app.press('Escape')
    await app.waitFor("!document.querySelector('.app-dialog')", 'cancelled revert')
    expect(readFileSync(path, 'utf8')).toBe('nested changes')
    const box = "document.querySelector('[data-pane-active=true] [data-composer-input]')"
    await app.eval(`{
      const transfer=new DataTransfer()
      const item=${node}
      const input=${box}
      for(const [target,type] of [[item,'dragstart'],[input,'dragover'],[input,'drop'],[input,'drop'],[item,'dragend']]) {
        target.dispatchEvent(new DragEvent(type,{dataTransfer:transfer,bubbles:true,cancelable:true}))
      }
    }`)
    await app.waitFor(box + ".querySelectorAll('[data-ref=file]').length===1", 'single-use file reference')
    expect(await app.eval(box + ".querySelector('[data-ref=file]').textContent")).toBe(relative)
    expect(await app.eval("!!document.querySelector('.composer-attachment')")).toBe(false)
    const draft = "document.querySelector('.review-commit textarea')"
    await app.eval(draft + '.focus()')
    await app.type('Keep this message')
    await menu('Reveal in filetree')
    await app.waitFor(
      "document.querySelector('.workspace-tree [aria-selected=true] .workspace-entry')?.title===" +
        JSON.stringify(path),
      'nested path selected without opening the other marker.txt',
    )
    await app.screenshot(join(w.dir, 'review-revealed.png'))
    await app.click(review)
    await app.waitFor(draft + "?.value==='Keep this message'", 'commit draft survives reveal')
    await app.eval(node + ".dispatchEvent(new MouseEvent('dblclick',{bubbles:true,cancelable:true}))")
    await app.waitFor(source + "?.includes('nested changes')", 'double-click working file')
    await app.click('.workspace-preview header button:last-child')
    await pressButton(app, scope('Branch'))
    await app.waitFor("!!document.querySelector('.review-scope-note') && !!" + node, 'historical file')
    expect(await app.eval(node + '.draggable')).toBe(false)
    await app.eval(
      node +
        ".dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true,button:2,clientX:940,clientY:220}))",
    )
    await app.waitFor("!!document.querySelector('[role=menuitem]')", 'historical menu')
    expect(
      await app.eval("[...document.querySelectorAll('[role=menuitem]')].map(row=>row.textContent.trim())"),
    ).toEqual(['Open changes', 'Copy path', 'Copy relative path'])
    expect(w.requests().some(request => request.body['stream'] === true)).toBe(false)
  })
}, 120_000)

test('portal: Revert refuses unsaved edits and changes made while confirming', async () => {
  const w = await World.create([])
  world = w
  const { root, git } = gitProject(w, 'Review checkout')
  const path = join(root, 'marker.txt')
  writeFileSync(path, 'before')
  const app = await w.launch()
  await guard(w, app, 'revert-change', async () => {
    await folderShown(app, 'Home')
    await choose(app, 'Review checkout')
    await folderShown(app, root)
    await app.click('button[aria-label="Show right sidebar"]')
    await pressButton(app, fileButton('marker.txt'))
    await pressButton(app, previewButton('Edit'))
    await app.waitFor("document.activeElement.matches('.cm-content')", 'editor focus')
    await app.type('unsaved ')
    const review = '.workspace-panel [aria-label="Review"]'
    const row = '.review-file:has([title="marker.txt"])'
    const ask = async () => {
      await pressButton(app, `document.querySelector('${row} [aria-label="Revert"]')`)
      await app.waitFor('!!document.querySelector(".app-dialog")', 'confirm revert')
    }
    const confirm = async () => {
      await pressButton(app, button('Revert'))
      await app.waitFor('!document.querySelector(".app-dialog")', 'review result')
    }
    await app.click(review)
    await ask()
    await confirm()
    expect(await app.text('.workspace-panel')).toContain('unsaved')
    expect(readFileSync(path, 'utf8')).toBe('before')
    await app.click('.workspace-panel [aria-label="File system"]')
    await pressButton(app, previewButton('Cancel'))
    await app.click(review)
    await ask()
    writeFileSync(path, 'later')
    await confirm()
    expect(await app.text('.workspace-panel')).toContain('changed')
    expect(await app.text('.workspace-panel')).not.toContain('hermes:git.')
    expect(readFileSync(path, 'utf8')).toBe('later')
    await app.screenshot(join(w.dir, 'revert-changed.png'))
    await ask()
    await confirm()
    await app.waitFor(`!document.querySelector('${row}')`, 'review clean')
    expect(readFileSync(path, 'utf8')).toBe(git('show', 'HEAD:marker.txt'))
  })
}, 120000)

test(`portal: workspace review stages one file, checks its diff and commits only that selection`, async () => {
  const w = await World.create([])
  world = w
  const { root, git } = gitProject(w, 'Git project')
  writeFileSync(join(root, 'marker.txt'), 'replacement\n')
  writeFileSync(join(root, 'more.txt'), 'other\n')
  const app = await w.launch()
  await guard(w, app, 'review-portal', async () => {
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
    await app.waitFor("document.querySelector('.review-files')?.textContent.includes('No changes')", 'clean')
    expect(git('status', '--short')).toBe('')
    await app.eval(
      `{const select=document.querySelector('.workspace-heading select'); select.value='other';select.dispatchEvent(new Event('change',{bubbles:true}))}`,
    )
    await app.waitFor("document.querySelector('.workspace-heading select')?.value==='other'", 'branch switch')
    expect(git('branch', '--show-current')).toBe('other')
    await app.click('.workspace-panel [aria-label="File system"]')
    await app.waitFor("!!document.querySelector('.workspace-tree')", 'back to files')
  })
}, 120_000)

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

test(`portal: workspace layout swaps sides, saves widths and reapplies a template after restart`, async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  const chat = '.portal-chats-panel'
  const splitter = '.portal-pane-resize'
  const wide = 340 + 16
  const swapped = `${x(chat)} > ${x('.workspace-panel')}`
  await guard(w, app, 'layout-portal', async () => {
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
  await guard(w, restarted, 'restored-portal', async () => {
    await folderShown(restarted, 'Home')
    await restarted.waitFor(swapped, 'restored sides', 5000)
    await editor(restarted)
    await pressButton(restarted, button('Reset'))
    await restarted.waitFor("!document.querySelector('.workspace-panel')", 'no files after reset', 5000)
    await pressButton(restarted, button('My layout'))
    await restarted.waitFor(swapped, 'reapplied sides', 5000)
    await pressButton(restarted, button('Close'))
    expect(await restarted.eval(`document.querySelector('${chat}').getBoundingClientRect().width`)).toBe(wide)
  })
}, 120_000)

test(`portal: workspace grid editor splits, merges and applies without losing the original draft`, async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  const box = 'document.querySelector("[data-composer-input]")'
  const zoneCount = "document.querySelectorAll('.zone-box').length"
  const paneCount = "document.querySelectorAll('[data-pane-active]').length"
  await guard(w, app, 'zones-portal', async () => {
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

test('portal: closing a window, reloading and quitting protect another window’s unsaved file edits', async () => {
  const w = await World.create([])
  world = w
  const root = project(w, 'Keep drafts')
  const path = join(root, 'marker.txt')
  const app = await w.launch()
  await guard(w, app, 'unsaved-exit', async () => {
    await folderShown(app, 'Home')
    const existing = new Set((await AppWindow.targets(app.port)).map(page => page.webSocketDebuggerUrl))
    await app.eval("window.hermes.invoke('window.openInstance', {})")
    const target = await until(
      async () =>
        (await AppWindow.targets(app.port)).find(
          page => page.type === 'page' && !existing.has(page.webSocketDebuggerUrl),
        ),
      10000,
      'second instance',
    )
    const other = new AppWindow(await Page.open(target.webSocketDebuggerUrl, target.url), app.port)
    await other.waitFor(`!!document.querySelector('${chip}')`, 'second workspace')
    await choose(other, 'Keep drafts')
    await folderShown(other, root)
    await other.click('button[aria-label="Show right sidebar"]')
    await pressButton(other, fileButton('marker.txt'))
    const edit = async (text: string) => {
      await pressButton(other, previewButton('Edit'))
      await other.waitFor("document.activeElement.matches('.cm-content')", 'file editor')
      await other.type(text)
    }
    const dialog = "document.querySelector('.app-dialog')"
    const review = async () =>
      other.waitFor(dialog + "?.textContent.includes('marker.txt')", 'save before leaving', 6000)
    await edit('keep ')
    await other.eval("window.hermes.send('window.control',{action:'close'})")
    await review()
    await other.screenshot(join(w.dir, 'exit-review.png'))
    await pressButton(other, button('Keep editing'))
    expect(await other.text('.cm-content')).toContain('keep ')
    const gateway = await app.eval<{ id: string; ok: boolean }>(
      "window.hermes.invoke('connections.save',{kind:'remote',label:'Other machine',url:'http://127.0.0.1:9',token:'synthetic'})",
    )
    expect(gateway.ok).toBe(true)
    const select = `window.hermes.invoke('connections.select',{id:${JSON.stringify(gateway.id)}})`
    expect(await app.eval(select)).toMatchObject({ ok: false })
    await review()
    expect(await app.eval("window.hermes.invoke('connections.list')")).toMatchObject({
      active: 'local',
      primary: 'local',
    })
    await pressButton(other, button('Keep editing'))
    // The CLI or another writer can update the saved primary under this app.
    const registry = join(w.home, 'gateway-connections.json')
    const before = JSON.parse(readFileSync(registry, 'utf8')) as Record<string, unknown>
    writeFileSync(registry, JSON.stringify({ ...before, primary: gateway.id }))
    await review()
    expect(await app.eval("window.hermes.invoke('connections.list')")).toMatchObject({
      active: 'local',
      primary: gateway.id,
    })
    await pressButton(other, button('Keep editing'))
    await app.eval("window.hermes.send('app.quit')")
    await review()
    writeFileSync(path, 'external')
    await pressButton(other, button('Save all'))
    await other.waitFor("!!document.querySelector('.app-dialog [role=alert]')", 'conflict when quitting')
    expect(readFileSync(path, 'utf8')).toBe('external')
    await pressButton(other, button('Keep editing'))
    expect(await other.text('.cm-content')).toContain('keep ')
    await other.eval('location.reload()')
    await review()
    await pressButton(other, button('Discard changes'))
    await other.waitFor('!document.querySelector(".cm-editor")', 'discard finished')
    expect(readFileSync(path, 'utf8')).toBe('external')
    await edit('saved ')
    expect(await other.text('.cm-content')).toContain('saved external')
    await app.eval("window.hermes.send('app.quit')")
    await review()
    await pressButton(other, button('Save all'))
    await other.waitFor(`!${dialog}&& !document.querySelector('.cm-editor')`, 'saved on request')
    expect(readFileSync(path, 'utf8')).toBe('saved external')
    await other.eval("window.hermes.send('window.control',{action:'close'})")
    await until(
      async () =>
        (await AppWindow.targets(app.port)).some(
          page => page.webSocketDebuggerUrl === target.webSocketDebuggerUrl,
        )
          ? null
          : true,
      5000,
      'clean window closed',
    )
  })
}, 120_000)

test('portal: a second window can join a worktree during confirmation and keep an unsaved edit', async () => {
  const w = await World.create([])
  world = w
  const { root, git } = gitProject(w, 'Shared checkout')
  const tree = join(root, '.worktrees', 'side')
  git('worktree', 'add', tree, 'other')
  const app = await w.launch()
  await guard(w, app, 'worktree-windows', async () => {
    await folderShown(app, 'Home')
    await choose(app, 'Shared checkout')
    await folderShown(app, root)
    await app.waitFor('!!document.querySelector("[data-branch=main]")', 'root checkout')
    await choose(app, 'Remove worktree…')
    await app.waitFor('!!document.querySelector(".app-dialog")', 'confirmation open')
    const existing = new Set((await AppWindow.targets(app.port)).map(page => page.webSocketDebuggerUrl))
    await app.eval("window.hermes.invoke('window.openInstance', {})")
    const target = await until(
      async () =>
        (await AppWindow.targets(app.port)).find(
          page => page.type === 'page' && !existing.has(page.webSocketDebuggerUrl),
        ),
      10_000,
      'second window',
    )
    const other = new AppWindow(await Page.open(target.webSocketDebuggerUrl, target.url), app.port)
    await other.waitFor("window.hermes?.boot.window.kind==='instance'", 'other workspace')
    await other.waitFor(`!!document.querySelector('${chip}')`, 'second workspace')
    await choose(other, 'Shared checkout')
    await folderShown(other, root)
    await choose(other, 'New conversation in other')
    await folderShown(other, tree)
    const blocked = async (reason: string) => {
      await app.page.call('Page.bringToFront', {})
      await pressButton(app, button('Remove worktree'))
      await app.waitFor(
        'document.querySelector(".app-dialog [role=alert]")?.textContent.includes(' +
          JSON.stringify(reason) +
          ')',
        reason,
        7000,
      )
      expect(existsSync(tree)).toBe(true)
      await other.page.call('Page.bringToFront', {})
    }
    await blocked('chat')
    await other.click('button[aria-label="Show right sidebar"]')
    await pressButton(other, fileButton('marker.txt'))
    await pressButton(other, previewButton('Edit'))
    await other.waitFor("document.activeElement.matches('.cm-content')", 'second window editor')
    await other.type('keep this ')
    await choose(other, 'Shared checkout')
    await folderShown(other, root)
    await blocked('unsaved')
    await choose(other, 'New conversation in other')
    await folderShown(other, tree)
    await pressButton(other, fileButton('marker.txt'))
    await other.waitFor(
      "document.querySelector('.cm-content')?.textContent.startsWith('keep this ')",
      'preserved edit',
    )
    await pressButton(other, previewButton('Cancel'))
    await choose(other, 'Shared checkout')
    await folderShown(other, root)
    await app.page.call('Page.bringToFront', {})
    await pressButton(app, button('Remove worktree'))
    await app.waitFor('!document.querySelector(".app-dialog")', 'no stale reservation', 7000)
    expect(existsSync(tree)).toBe(false)
    expect(git('show', 'other:marker.txt')).toBe('Shared checkout file contents')
  })
}, 120_000)

test('portal: remove worktree protects open chats, drafts and a changed checkout then retries safely', async () => {
  const w = await World.create([])
  world = w
  const { root, git } = gitProject(w, 'Local checkout')
  const tree = join(root, '.worktrees', 'review')
  git('worktree', 'add', tree, 'other')
  const app = await w.launch()
  await guard(w, app, 'remove-worktree', async () => {
    const open = async () => {
      await choose(app, 'Remove worktree…')
      await app.waitFor(
        'document.querySelector(".app-dialog")?.innerText.includes(' + JSON.stringify(tree) + ')',
        'confirm exact worktree path',
      )
      expect(await app.eval('document.querySelectorAll(".app-dialog option").length')).toBe(1)
    }
    const blocked = async (reason: string) => {
      await pressButton(app, button('Remove worktree'))
      await app.waitFor(
        'document.querySelector(".app-dialog [role=alert]")?.textContent.includes(' +
          JSON.stringify(reason) +
          ')',
        reason,
      )
      expect(existsSync(tree)).toBe(true)
    }
    const cancel = async () => {
      await pressButton(app, button('Cancel'))
      await app.waitFor('!document.querySelector(".app-dialog")', 'dialog dismissed')
    }
    await folderShown(app, 'Home')
    await choose(app, 'Local checkout')
    await folderShown(app, root)
    await app.waitFor('!!document.querySelector("[data-branch=main]")', 'root checkout')
    await open()
    await app.screenshot(join(w.dir, 'remove-worktree.png'))
    await cancel()
    expect(existsSync(tree)).toBe(true)
    await choose(app, 'New conversation in other')
    await folderShown(app, tree)
    await app.click('.portal-tab')
    await folderShown(app, root)
    await open()
    await blocked('chat')
    await cancel()
    await app.click('.portal-tab[aria-selected=false]')
    await folderShown(app, tree)
    await app.click('button[aria-label="Show right sidebar"]')
    await pressButton(app, fileButton('marker.txt'))
    await pressButton(app, previewButton('Edit'))
    await app.waitFor("document.activeElement.matches('.cm-content')", 'editor focus')
    await app.type('unsaved')
    await choose(app, 'Local checkout')
    await folderShown(app, root)
    await open()
    await blocked('unsaved')
    await cancel()
    await choose(app, 'New conversation in other')
    await folderShown(app, tree)
    await pressButton(app, fileButton('marker.txt'))
    await pressButton(app, previewButton('Cancel'))
    await choose(app, 'Local checkout')
    await folderShown(app, root)
    await open()
    git('-C', tree, 'switch', '-c', 'new-owner')
    await blocked('changed')
    await cancel()
    await open()
    const scratch = join(tree, 'notes.txt')
    writeFileSync(scratch, 'keep')
    await blocked('untracked')
    expect(readFileSync(scratch, 'utf8')).toBe('keep')
    git('-C', tree, 'add', 'notes.txt')
    git('-C', tree, 'commit', '-qm', 'save notes')
    await blocked('changed')
    await cancel()
    await open()
    await pressButton(app, button('Remove worktree'))
    await app.waitFor('!document.querySelector(".app-dialog")', 'worktree removed')
    expect(existsSync(tree)).toBe(false)
    expect(git('show', 'new-owner:notes.txt')).toBe('keep')
    expect(git('branch', '--show-current')).toBe('main')
  })
}, 120000)

test(`portal: workspace worktree creates, reopens and converts branches while retaining the original draft`, async () => {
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
  const app = await w.launch()
  await guard(w, app, 'worktree-portal', async () => {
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
    await sendPrompt(app, 'Check the marker')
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
    const command = 'New chat in Branch project'
    await app.waitFor(
      `document.querySelector('[role=option][aria-selected=true] .truncate')?.textContent===${JSON.stringify(command)}`,
      'project command',
    )
    await app.press('Enter')
    await folderShown(app, root)
  })
}, 120_000)

const diff = (text: string) =>
  "document.querySelector('.review-diff')?.textContent.includes(" + JSON.stringify(text) + ')'
const scope = (name: string) =>
  `[...document.querySelectorAll('.review-scopes button')].find(button=>button.textContent===${JSON.stringify(name)})`

test(`portal: workspace review compares against the last turn and distinguishes staged from unstaged text`, async () => {
  const w = await World.create([{ text: 'Ready for review.' }], { aux: 'Review test' })
  world = w
  const { root, git } = gitProject(w, 'Review folder')
  const base = git('rev-parse', 'HEAD')
  const app = await w.launch()
  await guard(w, app, 'review-turn-portal', async () => {
    await folderShown(app, 'Home')
    await choose(app, 'Review folder')
    await folderShown(app, root)
    await sendPrompt(app, 'Check this project')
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

export const fileMenu = async (app: AppWindow, name: string, action: string) => {
  const node = fileButton(name)
  await app.waitFor('!!' + node, 'entry ' + name)
  await app.eval(
    `(${node}).dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true,button:2,clientX:800,clientY:210}))`,
  )
  const item = `[...document.querySelectorAll('[role=menuitem]')].find(row=>row.textContent.trim()===${JSON.stringify(action)})`
  await pressButton(app, item)
  await app.waitFor("!document.querySelector('[role=menu]')", 'menu dismissed')
}

test(`portal: workspace file tabs keep unsaved edits through swaps, close requests and folder rename`, async () => {
  const w = await World.create([])
  world = w
  const root = project(w, 'Open files')
  mkdirSync(join(root, 'notes'))
  writeFileSync(join(root, 'notes', 'intro.md'), '# Intro')
  const app = await w.launch()
  const selected = `document.querySelector('.workspace-file-tabs [role=tab][aria-selected=true]')`
  const count = "document.querySelectorAll('.workspace-file-tabs [role=tab]').length"
  const draft = "document.querySelector('.workspace-preview .cm-content')?.textContent"
  await guard(w, app, 'file-tabs-portal', async () => {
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
    await app.waitFor(count + '===1 && ' + selected + "?.title.endsWith('/manual/intro.md')", 'other preview')
  })
}, 120000)

test('portal: an unsaved conflict follows a renamed folder and never overwrites a later change silently', async () => {
  const w = await World.create([])
  world = w
  const root = project(w, 'Editing')
  mkdirSync(join(root, 'notes'))
  const name = 'Report #1.md'
  const source = join(root, 'notes', name)
  const target = join(root, 'renamed', name)
  writeFileSync(source, '# Before')
  const app = await w.launch()
  await guard(w, app, 'file-draft-rename', async () => {
    await folderShown(app, 'Home')
    await choose(app, 'Editing')
    await folderShown(app, root)
    await app.click('button[aria-label="Show right sidebar"]')
    await pressButton(app, fileButton('notes'))
    await pressButton(app, fileButton(name))
    await pressButton(app, previewButton('Edit'))
    await app.waitFor("document.activeElement.matches('.cm-content')", 'editor focus')
    await app.type('My changes ')
    writeFileSync(source, '# Another writer')
    const warning = "document.querySelector('.workspace-preview [role=alert]')"
    await app.waitFor(
      warning + "?.textContent.includes('File changed on disk')",
      'conflict before save',
      6000,
    )
    await pressButton(app, previewButton('Save'))
    const overwrite = previewButton('Overwrite')
    await app.waitFor('!!(' + overwrite + ')', 'explicit confirmation')
    await fileMenu(app, 'notes', 'Rename…')
    const input = 'document.querySelector(\'.app-dialog input[aria-label="New name"]\')'
    await app.waitFor('!!' + input, 'rename with unsaved draft')
    await app.eval(input + '.select()')
    await app.type('renamed')
    await app.press('Enter')
    await app.waitFor(
      "document.querySelector('.workspace-file-tabs [aria-selected=true]')?.title===" +
        JSON.stringify(target),
      'new editor path',
    )
    const draft = "document.querySelector('.workspace-preview .cm-content')?.textContent"
    await app.waitFor(draft + "==='My changes # Before'", 'unsaved text under the new path')
    await app.waitFor(fileListed('renamed'), 'updated folder')
    expect(await app.eval('!!(' + overwrite + ')')).toBe(true)
    await app.screenshot(join(w.dir, 'renamed-draft.png'))
    writeFileSync(target, '# Later change')
    await pressButton(app, overwrite)
    await app.waitFor(
      '!!(' + overwrite + ') && !(' + overwrite + ').disabled',
      'second change requires new confirmation',
    )
    expect(readFileSync(target, 'utf8')).toBe('# Later change')
    expect(existsSync(source)).toBe(false)
    await pressButton(app, overwrite)
    await app.waitFor("!document.querySelector('.cm-editor')", 'confirmed save')
    expect(readFileSync(target, 'utf8')).toBe('My changes # Before')
    expect(await app.text('.workspace-panel')).not.toContain('Could not read this folder')
    expect(existsSync(source)).toBe(false)
  })
}, 120000)

test(`portal: workspace files copy relative paths, add references and drag into the draft without uploading`, async () => {
  const w = await World.create([{ text: 'I received the paths.' }], { aux: 'File refs' })
  world = w
  const root = project(w, 'Reference project')
  mkdirSync(join(root, 'notes'))
  writeFileSync(join(root, 'notes', 'draft #1.md'), 'explicitly-selected-draft')
  writeFileSync(join(root, 'notes', 'sibling.md'), 'private-unread-file-text')
  const app = await w.launch()
  await guard(w, app, 'file-refs-portal', async () => {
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
    expect(w.requests().some(request => request.body['stream'] === true)).toBe(false)
    await app.press('Enter')
    await app.waitFor(
      "document.querySelector('.response-text')?.textContent.includes('I received the paths.')",
      'file reference prompt',
    )
    const body = JSON.stringify(w.requests().find(request => request.body['stream'] === true)?.body)
    expect(body).toContain('Look at @folder:notes/ @file:`notes/draft #1.md`')
    const attached = body.split('--- Attached Context ---')
    expect(attached).toHaveLength(2)
    expect(attached[0]).not.toContain('explicitly-selected-draft')
    expect(attached[1]).toContain('sibling.md')
    expect(attached[1]?.match(/explicitly-selected-draft/g)).toHaveLength(1)
    expect(body).not.toContain('private-unread-file-text')
  })
}, 120000)

test('portal: terminal file drop inserts one literal argument and waits for Enter', async () => {
  const w = await World.create([])
  world = w
  const root = project(w, 'Shell drop')
  const name = "Don't expand $HOME #1.md"
  writeFileSync(join(root, name), 'literal file path reached the shell\n')
  const app = await w.launch()
  await guard(w, app, 'terminal-drop-portal', async () => {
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
}, 120000)

const publish = (label: string) =>
  "[...document.querySelectorAll('.review-publish button')].find(e=>e.textContent.trim()===" +
  JSON.stringify(label) +
  ')'

test('portal: workspace review publishes only on confirmation and retries an incomplete lookup', async () => {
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
    env: { HERMES_DESKTOP_GH: gh, HOME: w.dir },
  })
  await guard(w, app, 'review-publish-portal', async () => {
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
}, 120000)

const patch = (old_string: string, new_string: string) => ({
  tool_calls: [{ name: 'patch', arguments: { path: 'marker.txt', old_string, new_string } }],
})

test('portal: changed files summarize the latest reply, restore after restart and open the owning Git diff', async () => {
  const w = await World.create(
    [
      { tool_calls: [{ name: 'read_file', arguments: { path: 'marker.txt' } }] },
      patch('Report file contents', 'first\nsecond'),
      patch('first', 'updated'),
      { text: 'Files changed.' },
      { text: 'Nothing else.' },
    ],
    { aux: 'Review files' },
  )
  world = w
  const { root } = gitProject(w, 'Report')
  const app = await w.launch()
  let route = ''
  const summary =
    "document.querySelector('.changed-files')?.textContent.includes('1 file changed') && document.querySelector('.changed-files > div button')?.textContent === 'marker.txt+3−2'"
  await guard(w, app, 'changed-files-portal', async () => {
    await folderShown(app, 'Home')
    await choose(app, 'Report')
    await folderShown(app, root)
    await sendPrompt(app, 'Update the report twice')
    await app.waitFor(summary, 'one file, both edits counted')
    await app.click('.changed-files header button')
    await app.waitFor("!!document.querySelector('.review-files')", 'review open')
    await pressButton(app, scope('Last turn'))
    await app.waitFor("!!document.querySelector('.review-scope-note code')", 'read-only turn comparison')
    await app.click('.changed-files header button')
    await app.click('.changed-files > div button')
    await app.waitFor(diff('+updated') + ' && ' + diff('-Report file contents'), 'selected file diff')
    expect(
      await app.eval(
        "!!document.querySelector('.review-scope-note code') && !document.querySelector('.review-commit')",
      ),
    ).toBe(true)
    route = await app.eval<string>('location.hash')
    await app.screenshot(w.dir + '/changed-files-portal.png')
  })
  const next = await w.launch()
  await guard(w, next, 'changed-files-restart-portal', async () => {
    await next.eval(`location.hash=${JSON.stringify(route)}`)
    await folderShown(next, root)
    await next.waitFor(summary, 'saved counts')
    await sendPrompt(next, 'Anything else?')
    await next.waitFor(
      "document.body.innerText.includes('Nothing else.') && !document.querySelector('.changed-files')",
      'only the latest reply can have a summary',
    )
  })
}, 120_000)

test('portal: a renamed folder, trash and branch switch wait for the other window’s file editor', async () => {
  const w = await World.create([])
  world = w
  const { root, git } = gitProject(w, 'Peer edits')
  const path = join(root, 'notes', 'draft.txt')
  const next = join(root, 'saved', 'draft.txt')
  mkdirSync(join(root, 'notes'))
  writeFileSync(path, 'from main')
  git('add', 'notes')
  git('commit', '-qm', 'add draft')
  const app = await w.launch()
  await guard(w, app, 'peer-edits', async () => {
    await folderShown(app, 'Home')
    await choose(app, 'Peer edits')
    await folderShown(app, root)
    await app.click('button[aria-label="Show right sidebar"]')
    await fileMenu(app, 'notes', 'Rename…')
    const input = "document.querySelector('.app-dialog input')"
    await app.waitFor('!!' + input, 'name before peer opens')
    await app.eval(input + '.select()')
    await app.type('saved')
    const existing = new Set((await AppWindow.targets(app.port)).map(page => page.webSocketDebuggerUrl))
    await app.eval("window.hermes.invoke('window.openInstance', {})")
    const target = await until(
      async () =>
        (await AppWindow.targets(app.port)).find(
          page => page.type === 'page' && !existing.has(page.webSocketDebuggerUrl),
        ),
      10000,
      'other window',
    )
    const other = new AppWindow(await Page.open(target.webSocketDebuggerUrl, target.url), app.port)
    await other.waitFor(`!!document.querySelector('${chip}')`, 'other workspace')
    await choose(other, 'Peer edits')
    await folderShown(other, root)
    await other.waitFor(
      `!!document.querySelector('.workspace-tree,button[aria-label="Show right sidebar"]')`,
      'visible workspace controls',
    )
    if (!(await other.eval("!!document.querySelector('.workspace-tree')")))
      await other.click('button[aria-label="Show right sidebar"]')
    await pressButton(other, fileButton('notes'))
    await pressButton(other, fileButton('draft.txt'))
    await pressButton(other, previewButton('Edit'))
    await other.waitFor("document.activeElement.matches('.cm-content')", 'other editor')
    await other.type('kept ')
    await app.page.call('Page.bringToFront', {})
    const blocked = async (label: string) => {
      await pressButton(app, button(label))
      await app.waitFor(
        "document.querySelector('.app-dialog [role=alert]')?.textContent.includes('unsaved')",
        'unsaved edit blocks ' + label,
      )
      await app.screenshot(join(w.dir, 'peer-edits-' + label + '.png'))
      expect(readFileSync(path, 'utf8')).toBe('from main')
      expect(existsSync(next)).toBe(false)
      await app.press('Escape')
      await app.waitFor("!document.querySelector('.app-dialog')", 'cancel ' + label)
    }
    await blocked('Save')
    await fileMenu(app, 'notes', 'Delete')
    await blocked('Delete')
    await app.click('.workspace-panel [aria-label="Review"]')
    await app.waitFor("document.querySelector('.workspace-heading select')?.value==='main'", 'branch menu')
    await app.eval(
      "{const select=document.querySelector('.workspace-heading select');select.value='other';select.dispatchEvent(new Event('change',{bubbles:true}))}",
    )
    await app.waitFor(
      "document.querySelector('.workspace-panel [role=alert]')?.textContent.includes('unsaved')",
      'unsaved edit blocks switch',
    )
    expect(git('branch', '--show-current')).toBe('main')
    await other.page.call('Page.bringToFront', {})
    expect(await other.text('.cm-content')).toContain('kept from main')
    await pressButton(other, previewButton('Save'))
    await other.waitFor("!document.querySelector('.cm-editor')", 'peer saved')
    await app.page.call('Page.bringToFront', {})
    await app.click('.workspace-panel [aria-label="File system"]')
    await fileMenu(app, 'notes', 'Rename…')
    await app.waitFor('!!' + input, 'retry after peer save')
    await app.eval(input + '.select()')
    await app.type('saved')
    await app.press('Enter')
    await app.waitFor(fileListed('saved'), 'rename after peer save')
    expect(readFileSync(next, 'utf8')).toBe('kept from main')
    expect(existsSync(path)).toBe(false)
  })
}, 120_000)

test('portal: Review windows 5000 changed paths and Stage all includes the last one', async () => {
  const w = await World.create([])
  world = w
  const { root, git } = gitProject(w, 'Bulk review')
  mkdirSync(join(root, 'notes'))
  for (let i = 0; i < 5000; i++) writeFileSync(join(root, 'notes', String(10000 + i)), 'added\n')
  const app = await w.launch()
  await guard(w, app, 'bulk-review', async () => {
    await folderShown(app, 'Home')
    await choose(app, 'Bulk review')
    await folderShown(app, root)
    await app.click('button[aria-label="Show right sidebar"]')
    await app.click('.workspace-panel [aria-label="Review"]')
    await app.waitFor('!!document.querySelector(\'.review-file [title="notes/10000"]\')', 'first path', 20000)
    const count = "document.querySelectorAll('.review-file').length"
    expect(await app.eval<number>(count)).toBeLessThan(120)
    await app.eval("{const list=document.querySelector('.review-files'); list.scrollTop=list.scrollHeight}")
    const last = '.review-file:has([title="notes/14999"])'
    await app.waitFor(`!!document.querySelector('${last}')`, 'last path')
    expect(await app.eval<number>(count)).toBeLessThan(120)
    await app.screenshot(join(w.dir, 'review-large.png'))
    await pressButton(
      app,
      "[...document.querySelectorAll('.workspace-heading button')].find(e=>e.textContent.trim()==='Stage all')",
    )
    await app.waitFor(`!!document.querySelector('${last} [aria-label="Unstage"]')`, 'staged last file', 30000)
    expect(git('diff', '--cached', '--name-only').split('\n')).toHaveLength(5000)
    expect(git('show', ':notes/14999')).toBe('added')
  })
}, 120000)
