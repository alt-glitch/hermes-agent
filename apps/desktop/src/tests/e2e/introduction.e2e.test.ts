import { expect, test } from 'bun:test'
import { join } from 'node:path'
import { guard } from './conversation.e2e.test'
import { World } from './world'

const card = (name: string) =>
  `[...document.querySelectorAll('.tray-card')].find(e => e.innerText.includes(${JSON.stringify(name)}))`

test('notifications: portal reopens the splash over the chat, keeps suggestions unsent, and rows light the rail', async () => {
  const world = await World.create([])
  try {
    const app = await world.launch()
    await guard(world, app, 'introduction', async () => {
      const bell = '.portal-nav-row[aria-label="Notifications"]'
      const tray = async () => {
        await app.click(bell)
        await app.waitFor("!!document.querySelector('.tray')", 'the notification tray')
      }
      await app.waitFor("!!document.querySelector('[data-composer-input]')", 'a draft')
      await app.eval("document.querySelector('[data-composer-input]').focus()")
      await app.type('Keep my draft')
      await tray()
      await app.eval(`${card('Meet Hermes')}.querySelector('.tray-card-clear').click()`)
      await app.waitFor(`!${card('Meet Hermes')}`, 'the introduction card dismissed')
      // The tray's own button reopens the splash the ledger can reopen: a returning user's rename
      // splash first (main notification-tray.tsx), over the chat area.
      await app.click('.tray-primary')
      await app.waitFor("!!document.querySelector('[data-splash=rename]')", 'the reopened introduction')
      await app.screenshot(join(world.dir, 'introduction.png'))
      await app.press('Escape')
      await app.waitFor("!document.querySelector('[data-splash]')", 'leaving the splash')
      await tray()
      await app.eval(`${card('How’s Hermes')}.querySelector('.tray-card-action').click()`)
      await app.waitFor("!!document.querySelector('.introduction[data-guide=check-in]')", 'the check-in')
      await app.eval(
        `[...document.querySelectorAll('.introduction button')].find(e => e.innerText.includes('Keep me updated weekly')).click()`,
      )
      await app.waitFor(
        "document.querySelector('[data-composer-input]')?.textContent.includes('Keep me updated weekly')",
        'the suggested task in the composer',
      )
      await app.click('[role="tab"][title="Keep my draft"]')
      await app.waitFor(
        "document.querySelector('[data-composer-input]')?.textContent.includes('Keep my draft')",
        'the original draft intact',
      )
      expect(world.requests().length).toBe(0)
      await tray()
      await app.eval(`${card('Hermes got a new look')}.querySelector('.tray-card-action').click()`)
      await app.waitFor("!!document.querySelector('[data-splash=rename]')", 'renamed tools')
      // A row lights its place in the rail; it does not navigate (main splash-surface.tsx).
      const machines = `[...document.querySelectorAll('.discovery-welcome-place')].find(e => e.getAttribute('aria-label').includes('Machines'))`
      await app.eval(`${machines}.click()`)
      await app.waitFor(
        `document.querySelector('[data-nav-spot="settings"]').dataset.splashHighlight === 'true'`,
        'Settings lit for Machines',
      )
      expect(await app.eval('location.hash')).not.toContain('settings')
      await app.click('[data-nav-spot="settings"]')
      await app.waitFor(
        "!document.querySelector('[data-splash]') && location.hash.startsWith('#/settings')",
        'the nav click closes the splash and opens Settings',
      )
    })
  } finally {
    world.close()
  }
})
