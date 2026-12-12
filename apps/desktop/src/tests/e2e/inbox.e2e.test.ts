/** A real scheduled run, seen once in the Inbox and continued on the Desktop surface. */
import { afterEach, expect, test } from 'bun:test'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard, sendPrompt } from './conversation.e2e.test'
import { World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const badge = '[data-slot="inbox-nav-badge"]'
const digest = 'Morning digest for the blue project.'
for (const shell of ['classic', 'portal'] as const) {
  test(`inbox: ${shell}: schedule a result, open it, reply and reopen after restart`, async () => {
    const w = await World.create([{ text: digest }, { text: 'More blue details.' }], { aux: 'Project news' })
    world = w
    const prefs = shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {}
    const first = await w.launch({ prefs })
    await guard(w, first, `inbox-${shell}`, async () => {
      await first.eval('location.hash = "#/inbox"')
      await first.waitFor("!!document.querySelector('.inbox-empty .panel-action')", 'the empty Inbox')
      await first.click('.inbox-empty .panel-action')
      const create = shell === 'classic' ? '.panel-add[aria-label="New cron"]' : '.routines-new'
      await first.waitFor(`!!document.querySelector('${create}')`, 'the new job button')
      await first.click(create)
      await first.waitFor("!!document.querySelector('.cron-form textarea')", 'the editor')
      await first.eval("document.querySelector('.cron-form input').focus()")
      await first.type('Blue briefing')
      await first.eval("document.querySelector('.cron-form textarea').focus()")
      await first.type('Summarize the project.')
      await first.click('.cron-destinations input[value="inbox"]')
      await first.eval(`(() => {
        const select = document.querySelector('.cron-form option[value="skip"]').parentElement
        select.value = 'skip'
        select.dispatchEvent(new Event('change', { bubbles: true }))
      })()`)
      await first.click('.cron-form .app-dialog-button[data-variant="primary"]')
      const trigger = `[...document.querySelectorAll('.panel-action')].find(e => e.textContent.trim() === 'Trigger now')`
      await first.waitFor(`!!(${trigger})`, 'the scheduled job')
      const saved = JSON.parse(readFileSync(join(w.home, 'cron/jobs.json'), 'utf8'))
      expect(saved.jobs[0].catch_up).toBe(false)
      expect(saved.jobs[0].deliver).toBe('local,inbox')
      await first.eval(`(${trigger}).click()`)
      await first.waitFor(
        `document.querySelector('${badge}')?.textContent === '1'`,
        'one unread result',
        65_000,
      )
      await first.eval('location.hash = "#/inbox"')
      await first.waitFor(
        `document.querySelector('.inbox-item[data-unread=true]')?.innerText.includes('${digest}')`,
        'the run preview',
      )
      await first.click('.inbox-item')
      await first.waitFor(
        `!document.querySelector('.inbox-page') && !document.querySelector('${badge}') && document.body.innerText.includes('${digest}')`,
        'the read transcript',
      )
      await sendPrompt(first, shell, 'Tell me more about blue')
      await first.waitFor("document.body.innerText.includes('More blue details.')", 'the interactive reply')
      const turn = w
        .requests()
        .find(request => JSON.stringify(request.body['messages']).includes('Tell me more about blue'))
      const messages = JSON.stringify(turn?.body['messages'])
      expect(messages).toContain(digest)
      expect(messages).toContain('inside the Hermes desktop app')
    })
    const second = await w.launch({ prefs })
    await guard(w, second, `inbox-restart-${shell}`, async () => {
      await second.eval('location.hash = "#/inbox"')
      await second.waitFor(
        "!!document.querySelector('.inbox-item[data-unread=false]')",
        'the result still read',
      )
      expect(await second.eval("document.querySelectorAll('.inbox-item').length")).toBe(1)
      await second.click('.inbox-item')
      await second.waitFor("document.body.innerText.includes('More blue details.')", 'the same conversation')
    })
  })
}
