/** A newcomer's landing and the notifications tray (main app/discovery/starter-ideas.tsx, check-in.tsx,
 *  notification-tray.tsx): the greeting above an empty chat, the welcome reopened over the chat, and the
 *  check-in brought back from the tray onto a new chat's landing, where its suggestion waits unsent. */
import { expect, test } from 'bun:test'
import { join } from 'node:path'
import { guard } from './conversation.e2e.test'
import { World } from './world'

const card = (name: string) =>
  `[...document.querySelectorAll('.tray-card')].find(e => e.innerText.includes(${JSON.stringify(name)}))`

/** A newcomer who has finished tasks in two chats, closed the welcome, and put the check-in away. */
const NEWCOMER = {
  'hermes.desktop.guidance.v1': JSON.stringify({
    renameSplash: 'not_applicable',
    firstTimeSplash: 'seen',
    finishedTaskChats: ['chat-a', 'chat-b'],
    checkIn: 'dismissed',
  }),
}

test('notifications: a newcomer reopens the welcome over the chat and answers the check-in from the tray', async () => {
  const world = await World.create([])
  try {
    const app = await world.launch({ prefs: NEWCOMER })
    await guard(world, app, 'introduction', async () => {
      const bell = '.portal-nav-row[aria-label="Notifications"]'
      const tray = async () => {
        await app.click(bell)
        await app.waitFor("!!document.querySelector('.tray')", 'the notification tray')
      }
      // A task has finished before: the empty chat says welcome back.
      await app.waitFor(
        "document.querySelector('.discovery-landing-greeting[data-moment=back]')?.innerText.includes('Welcome back.')",
        'the greeting',
      )
      await app.screenshot(join(world.dir, 'landing-back.png'))
      // Only what can be reopened is listed: the welcome (seen) and the check-in (dismissed).
      await tray()
      expect(await app.eval(`!!${card('Hermes got a new look')}`)).toBe(false)
      await app.eval(`${card('Meet Hermes')}.querySelector('.tray-card-clear').click()`)
      await app.waitFor(`!${card('Meet Hermes')}`, 'the introduction card dismissed')
      await app.click('.tray-primary')
      await app.waitFor("!!document.querySelector('[data-splash=first-time]')", 'the reopened welcome')
      await app.screenshot(join(world.dir, 'introduction.png'))
      await app.press('Escape')
      await app.waitFor("!document.querySelector('[data-splash]')", 'leaving the splash')
      await tray()
      await app.eval(`${card('How’s Hermes')}.querySelector('.tray-card-action').click()`)
      await app.waitFor("!!document.querySelector('[data-slot=check-in]')", 'the check-in on the landing')
      await app.screenshot(join(world.dir, 'landing-check-in.png'))
      await app.eval(
        `[...document.querySelectorAll('.discovery-check-in-row')].find(e => e.innerText.includes('Keep me updated weekly')).click()`,
      )
      await app.waitFor(
        "document.querySelector('[data-composer-input]')?.textContent.includes('Keep me updated weekly')",
        'the suggested task in the composer',
      )
      // It waits there: nothing was sent.
      expect(world.requests().length).toBe(0)
      await app.eval(
        `[...document.querySelectorAll('.discovery-check-in button')].find(e => e.innerText.includes('Going well')).click()`,
      )
      await app.waitFor(
        "!document.querySelector('[data-slot=check-in]') && !!document.querySelector('.discovery-landing-greeting[data-moment=back]')",
        'the answer retires the check-in',
      )
      await tray()
      await app.waitFor(`!${card('How’s Hermes')}`, 'an answered check-in is not offered again')
    })
  } finally {
    world.close()
  }
})
