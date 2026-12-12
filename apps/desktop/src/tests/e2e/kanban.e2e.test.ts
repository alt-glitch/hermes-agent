/** A board shared with the CLI. Exercise both card movement gestures through the real backend. */

import { expect, test } from 'bun:test'
import { execFileSync } from 'node:child_process'
import { once } from 'node:events'
import { join } from 'node:path'

import { field, parseJson } from '@hermes/wire'
import { guard } from './conversation.e2e.test'
import { HERMES, World, type AppWindow } from './world'

const lane = (name: string) => `document.querySelector('.kanban-lane[data-column="${name}"]')`
const card = (name: string) => `${lane(name)}?.querySelector('.kanban-card')`

const moveFromMenu = async (app: AppWindow, column: string, target: string) => {
  await app.waitFor(`!!${card(column)}`, 'a card in ' + column)
  await app.eval(`(() => {
    const el = ${card(column)}
    const r = el.getBoundingClientRect()
    el.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, button: 2, clientX: r.x + 6, clientY: r.y + 6 }))
  })()`)
  const labels = await app.waitFor<string[]>(
    `document.querySelector('[role=menuitem]') && [...document.querySelectorAll('[role=menuitem]')].map(item => item.textContent)`,
    'the card menu',
  )
  for (const name of ['Scheduled', 'Running', 'Review']) expect(labels).not.toContain('Move to ' + name)
  const index = labels.indexOf(target === 'Archived' ? 'Archive' : 'Move to ' + target)
  expect(index).toBeGreaterThanOrEqual(0)
  await app.eval(`document.querySelectorAll('[role=menuitem]')[${index}].click()`)
}

for (const shell of ['classic', 'portal']) {
  test(`kanban: ${shell}: move, recover from a rejected completion and reopen`, async () => {
    const w = await World.create([])
    try {
      const cli = (...args: string[]) =>
        execFileSync(HERMES, ['kanban', ...args], {
          cwd: w.home,
          env: { ...process.env, HERMES_HOME: w.home },
          encoding: 'utf8',
        })
      cli('create', 'Prepare release', '--triage')
      const prefs = { 'hermes.desktop.agentShell.v1': String(shell === 'portal') }
      const first = await w.launch({ prefs })
      await guard(w, first, `kanban-${shell}`, async () => {
        await first.eval('location.hash = "#/kanban"')
        await first.waitFor(`!!${card('triage')}`, 'the CLI task')
        await first.eval(`window.transfer = new DataTransfer()
          ${card('triage')}.dispatchEvent(new DragEvent('dragstart', { dataTransfer: window.transfer, bubbles: true }))`)
        const drag = (target: string, kind: string) =>
          first.eval<boolean>(
            `${lane(target)}.dispatchEvent(new DragEvent('${kind}', {dataTransfer: window.transfer, bubbles: true, cancelable: true}))`,
          )
        await first.waitFor(`${card('triage')}?.dataset.dragging === 'true'`, 'the drag to start')
        expect(await drag('running', 'dragover')).toBe(true)
        expect(await drag('ready', 'dragover')).toBe(false)
        await drag('ready', 'drop')
        await moveFromMenu(first, 'ready', 'Done')
        await first.waitFor(
          `document.querySelector('.kanban-error')?.textContent.includes('result or summary')`,
          'completion needs evidence',
        )
        await moveFromMenu(first, 'ready', 'Blocked')
        await first.waitFor(
          `!!${card('blocked')} && !document.querySelector('.kanban-error')`,
          'blocked after refusal',
        )
        expect(cli('list', '--status', 'blocked')).toContain('Prepare release')
      })
      const next = await w.launch({ prefs })
      await guard(w, next, `kanban-reopen-${shell}`, async () => {
        await next.eval('location.hash = "#/kanban"')
        await next.waitFor(
          `${card('blocked')}?.textContent.includes('Prepare release')`,
          'blocked task after relaunch',
        )
      })
    } finally {
      w.close()
    }
  }, 180_000)
}

const input = async (window: AppWindow, selector: string, value: string) => {
  const field = `document.querySelector('${selector}')`
  await window.waitFor(`!!${field}`, selector)
  await window.eval(`${field}.focus(); ${field}.select()`)
  await window.type(value)
}

for (const shell of ['classic', 'portal']) {
  test(`kanban: ${shell}: create, edit, comment and restore an archived card after relaunch`, async () => {
    const w = await World.create([])
    try {
      const prefs = { 'hermes.desktop.agentShell.v1': String(shell === 'portal') }
      const first = await w.launch({ prefs })
      const save = '.kanban-editor [data-variant="primary"]'
      const title = '.kanban-fields [name="title"]'
      await guard(w, first, `kanban-create-${shell}`, async () => {
        await first.eval('location.hash = "#/kanban"')
        await first.waitFor("!!document.querySelector('.kanban-button:enabled')", 'the empty board')
        await first.click('.kanban-button')
        await input(first, title, 'New task from Desktop')
        await input(first, '.kanban-fields [name="body"]', 'Original body')
        await first.click(save)
        await first.waitFor(
          `${card('ready')}?.textContent.includes('New task from Desktop')`,
          'the created card',
        )
        await first.click('.kanban-card')
        await input(first, title, 'Updated from Desktop')
        await input(first, '.kanban-comment textarea', 'Discussion')
        await first.click('.kanban-comment button')
        await first.waitFor(
          "document.querySelector('.kanban-history p b')?.parentElement.textContent.includes('Discussion')",
          'a posted comment',
        )
        expect(await first.eval(`document.querySelector('${title}').value`)).toBe('Updated from Desktop')
        await first.click(save)
        await first.waitFor(
          `${card('ready')}?.textContent.includes('Updated from Desktop')`,
          'the edited card',
        )
        await moveFromMenu(first, 'ready', 'Archived')
        await first.waitFor("!!document.querySelector('.kanban-empty')", 'the board after archiving')
      })
      const next = await w.launch({ prefs })
      await guard(w, next, `kanban-restore-${shell}`, async () => {
        await next.eval('location.hash = "#/kanban"')
        await next.waitFor("!!document.querySelector('.kanban-empty')", 'the archive to be hidden')
        await next.click('.kanban-tools input[type="checkbox"]')
        await moveFromMenu(next, 'archived', 'Triage')
        await next.waitFor(`!!${card('triage')}`, 'the restored task')
        await next.click('.kanban-card')
        await next.waitFor(
          "document.querySelector('.kanban-history')?.innerText.includes('Discussion')",
          'the comment after restart',
        )
        expect(await next.eval(`document.querySelector('${title}').value`)).toBe('Updated from Desktop')
      })
    } finally {
      w.close()
    }
  }, 180_000)
}

const boardMenu = async (app: AppWindow, action: string) => {
  await app.waitFor("!!document.querySelector('.kanban-switch')", 'board switcher')
  await app.eval("document.querySelector('.kanban-switch').focus()")
  await app.press('Enter')
  const item = `[...document.querySelectorAll('[role="menuitem"]')].find(el => el.textContent.trim() === ${JSON.stringify(action)})`
  await app.waitFor(`!!(${item})`, 'board menu ' + action)
  await app.eval(`(${item}).click()`)
}

for (const shell of ['classic', 'portal']) {
  test(`kanban: ${shell}: board switcher, pins, settings, restart and archive`, async () => {
    const w = await World.create([])
    try {
      const prefs = { 'hermes.desktop.agentShell.v1': String(shell === 'portal') }
      const cli = (...args: string[]) =>
        execFileSync(HERMES, args, {
          cwd: w.home,
          env: { ...process.env, HERMES_HOME: w.home },
          encoding: 'utf8',
        })
      cli('profile', 'create', 'scout', '--no-alias', '--no-skills')
      const first = await w.launch({ prefs })
      const name = '.kanban-board-editor input'
      const submit = '.kanban-board-editor button[type="submit"]'
      const title = "document.querySelector('.kanban-switch')?.textContent.trim()"
      const settings = '.kanban-tools .kanban-icon-button'
      const assignee = 'document.querySelector(\'[name="kanban.default_assignee"]\')'
      await guard(w, first, `board-${shell}`, async () => {
        await first.eval('location.hash = "#/kanban"')
        await boardMenu(first, 'New board…')
        await input(first, name, 'On Call')
        await first.click(submit)
        await first.waitFor(`${title} === 'On Call'`, 'new board')
        await boardMenu(first, 'Pin board')
        await first.waitFor("!!document.querySelector('.kanban-pins button')", 'pinned board')
        await boardMenu(first, 'Rename…')
        await input(first, name, 'Operations')
        await first.click(submit)
        await first.waitFor(`${title} === 'Operations'`, 'board renamed')
        await first.click(settings)
        await first.waitFor(`!!${assignee}`, 'routing settings')
        await first.eval(
          `${assignee}.value = 'scout'; ${assignee}.dispatchEvent(new Event('change', {bubbles: true}))`,
        )
        await first.waitFor(
          `${assignee}?.value === 'scout' && ${assignee}.matches(':enabled')`,
          'saved default assignee',
        )
        await first.click('.kanban-button')
        await input(first, '.kanban-fields [name="title"]', 'Respond to alert')
        await first.click('.kanban-editor [data-variant="primary"]')
        await first.waitFor(
          `${card('ready')}?.textContent.includes('scout')`,
          'configured assignee on new task',
        )
        expect(cli('kanban', 'boards', 'show')).toContain('Current board: default')
        expect(cli('kanban', '--board', 'on-call', 'list')).toContain('Respond to alert')
        // Let Electron flush localStorage before guard's fallback process kill.
        if (!first.process) throw new Error('Missing Electron process')
        const exited = once(first.process, 'exit')
        await first.eval("window.hermes.send('app.quit')")
        expect((await exited)[0]).toBe(0)
      })
      const next = await w.launch()
      await guard(w, next, `board-reopen-${shell}`, async () => {
        await next.eval('location.hash = "#/kanban"')
        await next.waitFor(`${title} === 'Operations'`, 'stored board')
        await next.waitFor(
          "document.querySelector('.kanban-pins button')?.textContent === 'Operations'",
          'stored pin',
        )
        await next.click(settings)
        await next.waitFor(`${assignee}?.value === 'scout'`, 'routing setting after restart')
        await boardMenu(next, 'Delete')
        await next.waitFor(`!!document.querySelector('${submit}')`, 'archive confirmation')
        await next.click(submit)
        await next.waitFor(`${title} === 'Default'`, 'current board after archive')
        expect(cli('kanban', 'boards', 'list', '--all')).toContain('Operations [archived]')
      })
    } finally {
      w.close()
    }
  }, 180_000)
}

for (const shell of ['classic', 'portal']) {
  test(`kanban: ${shell}: retain refused selections and attach files to the right task`, async () => {
    const w = await World.create([])
    try {
      const cli = (...args: string[]) =>
        execFileSync(HERMES, ['kanban', ...args], {
          cwd: w.home,
          env: { ...process.env, HERMES_HOME: w.home },
          encoding: 'utf8',
        })
      cli('create', 'Needs design', '--triage')
      cli('create', 'Ready to ship', '--assignee', 'default')
      const prefs = { 'hermes.desktop.agentShell.v1': String(shell === 'portal') }
      const first = await w.launch({ prefs })
      await guard(w, first, `kanban-selection-${shell}`, async () => {
        await first.eval('location.hash = "#/kanban"')
        await first.waitFor(`!!${card('triage')} && !!${card('ready')}`, 'the two CLI tasks')
        await first.click('.kanban-intro button')
        await first.eval(`document.querySelector('.kanban-header [aria-label="Filters"]').focus()`)
        await first.press('Enter')
        const group = `[...document.querySelectorAll('[role=menuitem]')].find(item => item.textContent.includes('Group Running by profile'))`
        await first.waitFor(`!!${group}`, 'the profile grouping preference')
        await first.eval(`${group}.click()`)
        await first.waitFor(
          `document.querySelector('.kanban-header [aria-label="Filters"]')?.dataset.active === "true"`,
          'profile grouping enabled',
        )
        for (const name of ['triage', 'ready']) {
          await first.eval(`${card(name)}.dispatchEvent(new MouseEvent('click',{bubbles:true,ctrlKey:true}))`)
          await first.waitFor(`${card(name)}?.getAttribute("aria-pressed") === "true"`, 'selected ' + name)
        }
        await first.eval("document.querySelector('.kanban-batch button').focus()")
        await first.press('Enter')
        const blocked = `[...document.querySelectorAll('[role=menuitem]')].find(item => item.textContent === 'Blocked')`
        await first.waitFor(`!!${blocked}`, 'the batch move menu')
        await first.eval(`${blocked}.click()`)
        await first.waitFor(
          `!!${card('blocked')} && document.querySelector('.kanban-batch')?.textContent.includes('1 selected') && !!document.querySelector('.kanban-error')`,
          'successful move and refused selection',
        )
        expect(cli('list', '--status', 'blocked')).toContain('Ready to ship')
        await first.click('.kanban-batch button:last-child')
        await first.click('.kanban-card[aria-label="Needs design"]')
        await first.waitFor("!!document.querySelector('.kanban-files summary')", 'the file controls')
        await first.click('.kanban-files summary')
        await first.eval(`(() => {
          const input = document.querySelector('.kanban-files input')
          const transfer = new DataTransfer()
          transfer.items.add(new File(['Test data'], 'note.txt', {type:'text/plain'}))
          input.files = transfer.files
          input.dispatchEvent(new Event('change', {bubbles:true}))
        })()`)
        await first.waitFor(
          `document.querySelector('.kanban-files')?.textContent.includes('note.txt')`,
          'the uploaded attachment',
        )
        // Flush preferences and keep the stored document on the second launch.
        if (!first.process) throw new Error('Missing Electron process')
        const exited = once(first.process, 'exit')
        await first.eval("window.hermes.send('app.quit')")
        expect((await exited)[0]).toBe(0)
      })
      const next = await w.launch()
      await guard(w, next, `kanban-attachment-${shell}`, async () => {
        await next.eval('location.hash = "#/kanban"')
        await next.waitFor(
          `!!${card('triage')} && !document.querySelector('.kanban-intro') && document.querySelector('.kanban-header [aria-label="Filters"]')?.dataset.active === "true"`,
          'board preferences after relaunch',
        )
        await next.click('.kanban-card[aria-label="Needs design"]')
        await next.waitFor("!!document.querySelector('.kanban-files summary')", 'the file controls')
        await next.click('.kanban-files summary')
        await next.waitFor(
          `document.querySelector('.kanban-files')?.textContent.includes('note.txt')`,
          'the attached file after relaunch',
        )
        await next.click('.kanban-files .kanban-row button:last-child')
        await next.waitFor(`!document.querySelector('.kanban-files .kanban-row')`, 'detached file')
      })
    } finally {
      w.close()
    }
  }, 180_000)
}

for (const shell of ['classic', 'portal']) {
  test(`kanban: ${shell}: export and import publish a new board without replacing the original`, async () => {
    const w = await World.create([])
    try {
      const cli = (...args: string[]) =>
        execFileSync(HERMES, ['kanban', ...args], {
          cwd: w.home,
          env: { ...process.env, HERMES_HOME: w.home },
          encoding: 'utf8',
        })
      cli('create', 'First draft', '--triage')
      const prefs = { 'hermes.desktop.agentShell.v1': String(shell === 'portal') }
      const entry = join(import.meta.dir, 'fixture', 'profile-picker.mjs')
      const first = await w.launch({ prefs, entry })
      await guard(w, first, `kanban-transfer-${shell}`, async () => {
        await first.eval('location.hash = "#/kanban"')
        await first.waitFor(`!!${card('triage')}`, 'the original board')
        await boardMenu(first, 'Export…')
        await first.waitFor("document.body.innerText.includes('Board exported')", 'the archive')
        cli('create', 'Later work', '--triage')
        await boardMenu(first, 'Import…')
        await first.waitFor("document.body.innerText.includes('default-2')", 'the renamed imported board')
        expect(cli('--board', 'default-2', 'list', '--status', 'triage')).toContain('First draft')
        expect(cli('--board', 'default-2', 'list', '--status', 'triage')).not.toContain('Later work')
        expect(cli('list', '--status', 'triage')).toContain('Later work')
        await first.waitFor(`${card('triage')}?.textContent.includes('First draft')`, 'the imported task')
      })
    } finally {
      w.close()
    }
  }, 180_000)
}

for (const shell of ['classic', 'portal']) {
  test(`kanban: ${shell}: notify only for a completion after opening the board`, async () => {
    const w = await World.create([])
    try {
      const cli = (...args: string[]) =>
        execFileSync(HERMES, ['kanban', ...args], {
          cwd: w.home,
          env: { ...process.env, HERMES_HOME: w.home },
          encoding: 'utf8',
        })
      const create = (name: string): string => {
        const id = field(parseJson(cli('create', name, '--assignee', 'default', '--json')), 'id')
        if (typeof id !== 'string' || !id) throw new Error('The CLI did not return a Kanban task ID')
        return id
      }
      const old = create('Prior work')
      cli('complete', old, '--summary', 'Already checked')
      const next = create('Current work')
      const first = await w.launch({ prefs: { 'hermes.desktop.agentShell.v1': String(shell === 'portal') } })
      await guard(w, first, `kanban-notice-${shell}`, async () => {
        await first.eval('location.hash = "#/kanban"')
        await first.waitFor(`!!${card('done')} && !!${card('ready')}`, 'completed history and queued work')
        expect(await first.eval("document.body.innerText.includes('Task completed')")).toBe(false)
        cli('complete', next, '--summary', 'Checked now')
        await first.waitFor(
          `!!${lane('done')}?.querySelector('[aria-label="Current work"]') && document.body.innerText.includes('Task completed')`,
          'completion notification and refreshed board',
        )
        expect(await first.eval("document.body.innerText.split('Task completed').length - 1")).toBe(1)
      })
    } finally {
      w.close()
    }
  }, 180_000)
}
