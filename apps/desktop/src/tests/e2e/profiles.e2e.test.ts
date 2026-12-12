/** Portable profile through the real renderer, main process and backend. */
import { afterEach, expect, test } from 'bun:test'
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard, sendPrompt } from './conversation.e2e.test'
import { until, World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const draft =
  "document.querySelector('.portal-chat-row-draft')?.closest('.portal-agent-group')?.querySelector('.portal-agent-card-name')?.textContent.toLowerCase()"

test(`portal: a portable profile is exported, imported under a new name and edited after restart`, async () => {
  const w = await World.create([{ text: 'unused' }])
  world = w
  const env = { HOME: w.dir, USERPROFILE: w.dir }
  const entry = join(import.meta.dir, 'fixture', 'profile-picker.mjs')
  const original = 'An assistant for geography.'
  writeFileSync(join(w.home, 'SOUL.md'), original)
  const file = join(w.userData, 'Shared profile.tar.gz')
  const imported = join(w.home, 'profiles', 'geography')
  const soul = join(imported, 'SOUL.md')
  const first = await w.launch({ entry, env })
  await guard(w, first, 'export-portal', async () => {
    await sendPrompt(first, 'portal', '/backup export default')
    await until(async () => existsSync(file) || null, 20_000, 'the profile archive')
    await first.eval('location.hash="#/profiles"')
    await first.waitFor(
      "!!document.querySelector('.agent-directory-button:has(.codicon-cloud-download)')",
      'the import button',
    )
    await first.click('.agent-directory-button:has(.codicon-cloud-download)')
    await first.waitFor(
      "!!document.querySelector('.profile-form input')",
      'a new name for the default profile',
    )
    await first.eval("document.querySelector('.profile-form input').focus()")
    await first.type('geography')
    await first.click('.profile-form [type="submit"]')
    await first.waitFor(
      "!document.querySelector('.profile-form') && !!document.querySelector('[data-composer-input]') && (location.hash === '' || location.hash === '#/')",
      'a fresh chat',
    )
    await first.waitFor(`${draft} === 'geography'`, 'the imported agent selected')
    expect(readFileSync(soul, 'utf8')).toBe(original)
    expect(existsSync(join(imported, 'auth.json'))).toBe(false)
    expect(w.requests()).toHaveLength(0)
  })
  const second = await w.launch({ env })
  await guard(w, second, 'edit-portal', async () => {
    await second.eval('location.hash="#/profiles?edit=geography"')
    const editor = `document.querySelector('.app-dialog .profile-soul-text')`
    await second.waitFor(`${editor}?.value === ${JSON.stringify(original)}`, 'the imported identity')
    await second.eval(`${editor}.select()`)
    await second.type('Study rivers.')
    await second.click('.app-dialog .profile-soul-actions button')
    await until(async () => readFileSync(soul, 'utf8') === 'Study rivers.' || null, 10_000, 'identity saved')
    expect(readFileSync(join(w.home, 'SOUL.md'), 'utf8')).toBe(original)
    await second.press('Escape')
    await second.waitFor("!!document.querySelector('.agent-directory input[type=search]')", 'find an agent')
    await second.eval("document.querySelector('.agent-directory input[type=search]').focus()")
    await second.type('geography')
    await second.waitFor(
      "document.querySelectorAll('.agent-directory-agent').length === 1",
      'the imported agent',
    )
    await second.click('.agent-directory-agent')
    await second.waitFor(
      "document.querySelector('[data-agent-link=skills]')?.textContent.includes(' of ') && document.querySelector('[data-agent-link=model]')?.textContent.includes('fake-model')",
      'the agent’s model and skill count',
    )
    await second.click('[data-agent-link=instructions]')
    await second.waitFor(`${editor}?.value === 'Study rivers.'`, 'the imported agent’s instructions')
    await second.eval(`${editor}.select()`)
    await second.type('Review maps.')
    writeFileSync(soul, 'An edit from another window.')
    await second.click('.app-dialog .profile-soul-actions button')
    await second.waitFor(
      "!!document.querySelector('.profile-soul [role=alert]')",
      'stale instructions refused',
    )
    expect(await second.eval(`${editor}.value`)).toBe('Review maps.')
    expect(readFileSync(soul, 'utf8')).toBe('An edit from another window.')
    await second.press('Escape')
    await second.waitFor("!document.querySelector('.app-dialog')", 'editor closed')
    await second.click('[data-agent-link=new-chat]')
    await second.waitFor(
      `${draft} === 'geography' && !!document.querySelector('[data-composer-input]')`,
      'an unsent chat with the imported agent',
    )
    expect(w.requests()).toHaveLength(0)
  })
}, 120_000)
