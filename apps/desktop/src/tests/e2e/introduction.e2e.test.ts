import { expect, test } from 'bun:test'
import { join } from 'node:path'
import { guard } from './conversation.e2e.test'
import { World } from './world'

const card = (name: string) =>
  `[...document.querySelectorAll('.tray-card')].find(e => e.innerText.includes(${JSON.stringify(name)}))`

test('notifications: portal reopens the welcome guide after dismissal and keeps suggestions unsent', async () => {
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
      await app.click('.tray-primary')
      await app.waitFor(
        "!!document.querySelector('.introduction[data-guide=first-time]')",
        'the reopened introduction',
      )
      await app.screenshot(join(world.dir, 'introduction.png'))
      await app.press('Escape')
      await app.waitFor("!document.querySelector('.introduction')", 'leaving the guide')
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
      await app.click('[role="tab"][aria-label="Keep my draft"]')
      await app.waitFor(
        "document.querySelector('[data-composer-input]')?.textContent.includes('Keep my draft')",
        'the original draft intact',
      )
      expect(world.requests().length).toBe(0)
      await tray()
      await app.eval(`${card('Hermes got a new look')}.querySelector('.tray-card-action').click()`)
      await app.waitFor("!!document.querySelector('.introduction[data-guide=rename]')", 'renamed tools')
      await app.eval(
        `[...document.querySelectorAll('.introduction button')].find(e => e.innerText.includes('Machines')).click()`,
      )
      await app.waitFor(
        "location.hash === '#/settings?tab=gateway' && !!document.querySelector('[data-gateway=local]')",
        'Machines from the guide',
      )
    })
  } finally {
    world.close()
  }
})
