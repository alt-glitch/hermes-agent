/** Saved browser logins stay encrypted, and metadata edits preserve the original secret. */
import { expect, test } from 'bun:test'
import { once } from 'node:events'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { World, type AppWindow } from './world'

const fill = async (window: AppWindow, name: string, value: string) => {
  await window.eval(`document.querySelector('.s-vault-form input[name=${name}]').select()`)
  await window.type(value)
}

for (const shell of ['classic', 'portal'] as const) {
  test(`${shell}: local vault adds, edits and deletes an encrypted login across restart`, async () => {
    const world = await World.create([{ text: 'unused' }])
    const launch = async () => {
      const window = await world.launch({
        prefs: { 'hermes.desktop.agentShell.v1': String(shell === 'portal') },
        env: { HOME: world.dir },
      })
      await window.eval("location.hash='#/settings?tab=vault&page=credentials'")
      await window.waitFor(
        "!!document.querySelector('.s-vault .s-section-aside button:enabled')",
        'vault loaded',
      )
      return window
    }
    try {
      const window = await launch()
      const save = '.s-vault-form button[type=submit]'
      const waitForForm = "!!document.querySelector('.s-vault-form input[name=label]')"
      await window.click('.s-vault .s-section-aside button')
      await window.waitFor(waitForForm, 'add a login')
      await fill(window, 'label', 'Development')
      await fill(window, 'origin', 'https://APP.example:443/login')
      await fill(window, 'identifier', 'fixture@example.test')
      await fill(window, 'password', 'synthetic-private')
      await fill(window, 'otp_secret', 'JBSWY3DPEHPK3PXP')
      await window.click(save)
      await window.waitFor(
        "document.querySelector('.s-vault')?.innerText.includes('https://app.example')",
        'origin-bound login',
      )
      const archive = join(world.home, 'vault/vault.json.enc')
      expect(readFileSync(archive, 'utf8')).not.toContain('synthetic-private')
      expect(await window.text('.s-vault')).not.toContain('synthetic-private')
      const edit = '.s-vault .s-row-control button:first-child'
      await window.click(edit)
      await window.waitFor(waitForForm, 'edit a login')
      expect(await window.eval("document.querySelector('.s-vault-form input[name=password]').value")).toBe('')
      expect(await window.eval("document.querySelector('.s-vault-form input[name=otp_secret]').value")).toBe(
        '',
      )
      await fill(window, 'label', 'Production')
      await window.click(save)
      await window.waitFor(
        "document.querySelector('.s-vault')?.innerText.includes('Production')",
        'metadata updated',
      )
      if (!window.process) throw new Error('Missing Electron process')
      const exited = once(window.process, 'exit')
      await window.eval("window.hermes.send('app.quit')")
      expect((await exited)[0]).toBe(0)
      const next = await launch()
      await next.waitFor(
        "document.querySelector('.s-vault')?.innerText.includes('Production')",
        'metadata after restart',
      )
      expect(await next.text('.s-vault')).toContain('fixture@example.test')
      await next.click('.s-vault .s-row-control button:last-child')
      await next.waitFor(
        "!!document.querySelector('.app-dialog-button[data-variant=danger]')",
        'remove confirmation',
      )
      await next.click('.app-dialog-button[data-variant=danger]')
      await next.waitFor("!!document.querySelector('.s-vault .s-empty-text')", 'vault emptied')
      next.close()
    } finally {
      world.close()
    }
  }, 120_000)
}
