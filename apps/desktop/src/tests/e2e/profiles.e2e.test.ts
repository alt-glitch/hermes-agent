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

for (const shell of ['classic', 'portal'] as const) {
  test(`${shell}: a portable profile is exported, imported under a new name and edited after restart`, async () => {
    const w = await World.create([{ text: 'unused' }])
    world = w
    const prefs = shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {}
    const env = { HOME: w.dir, USERPROFILE: w.dir }
    const entry = join(import.meta.dir, 'fixture', 'profile-picker.mjs')
    const original = 'An assistant for geography.'
    writeFileSync(join(w.home, 'SOUL.md'), original)
    const file = join(w.userData, 'Shared profile.tar.gz')
    const imported = join(w.home, 'profiles', 'geography')
    const soul = join(imported, 'SOUL.md')
    const first = await w.launch({ prefs, entry, env })
    await guard(w, first, 'export-' + shell, async () => {
      await sendPrompt(first, shell, '/backup export default')
      await until(async () => existsSync(file) || null, 20_000, 'the profile archive')
      if (shell === 'classic') await first.click('.classic-profile-rail [aria-label^="Import"]')
      else {
        await first.eval('location.hash="#/profiles"')
        await first.waitFor(
          "!!document.querySelector('.agent-directory-button:has(.codicon-cloud-download)')",
          'the import button',
        )
        await first.click('.agent-directory-button:has(.codicon-cloud-download)')
      }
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
      if (shell === 'classic')
        await first.waitFor(
          "!!document.querySelector('.classic-profile-chip[aria-label=Geography][aria-pressed=true]')",
          'the imported profile selected',
        )
      expect(readFileSync(soul, 'utf8')).toBe(original)
      expect(existsSync(join(imported, 'auth.json'))).toBe(false)
      expect(w.requests()).toHaveLength(0)
    })
    const second = await w.launch({ env })
    await guard(w, second, 'edit-' + shell, async () => {
      await second.eval('location.hash="#/profiles?edit=geography"')
      const editor = `document.querySelector('.app-dialog .profile-soul-text')`
      await second.waitFor(`${editor}?.value === ${JSON.stringify(original)}`, 'the imported identity')
      await second.eval(`${editor}.select()`)
      await second.type('Study rivers.')
      await second.click('.app-dialog .profile-soul-actions button')
      await until(
        async () => readFileSync(soul, 'utf8') === 'Study rivers.' || null,
        10_000,
        'identity saved',
      )
      expect(readFileSync(join(w.home, 'SOUL.md'), 'utf8')).toBe(original)
    })
  }, 120_000)
}
