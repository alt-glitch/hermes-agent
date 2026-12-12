/** A board shared with the CLI. Exercise both card movement gestures through the real backend. */

import { expect, test } from 'bun:test'
import { execFileSync } from 'node:child_process'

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
  const index = labels.indexOf('Move to ' + target)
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
