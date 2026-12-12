import { expect, test } from 'bun:test'
import { existsSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { vsix } from '../../../tests/integration/fixtures/themes'
import { guard } from './conversation.e2e.test'
import { World } from './world'

test('portal: advanced appearance searches the Marketplace on demand and removes an imported theme', async () => {
  const w = await World.create([])
  try {
    const app = await w.launch({
      entry: join(import.meta.dir, 'fixture', 'marketplace.mjs'),
      prefs: { 'hermes-desktop-mode-v1': 'light' },
    })
    await guard(w, app, 'theme-settings', async () => {
      await app.waitFor("!!document.querySelector('[data-composer-input]')", 'the composer')
      writeFileSync(join(w.userData, 'sample.vsix'), vsix())
      await app.eval("location.hash='#/settings?tab=config:appearance'")
      const advanced = '.s-appearance .s-disclosure:has(.s-theme-gallery) > summary'
      await app.waitFor(`!!document.querySelector('${advanced}')`, 'the advanced appearance panel')
      const panel = `document.querySelector('${advanced}').parentElement`
      const matchesCount = `(panel=>Number(panel.querySelector('.s-disclosure-count').textContent) === panel.querySelectorAll('.s-row,.s-link-row').length)(${panel})`
      // Capability-dependent controls can arrive after the settings page mounts.
      expect(await app.waitFor(matchesCount, 'the disclosure count to match the rendered settings')).toBe(
        true,
      )
      await app.click(advanced)
      const input = "document.querySelector('.s-theme-gallery input')"
      const selected = "document.querySelector('.s-theme-pick[aria-pressed=true]')"
      const paint = "document.documentElement.style.getPropertyValue('--theme-background-seed').toLowerCase()"
      await app.waitFor(`${selected}?.innerText.includes('Hermes Portal')`, 'the default palette')
      await app.eval(
        "[...document.querySelectorAll('.s-theme-pick')].find(button=>button.innerText.includes('Catppuccin')).click()",
      )
      await app.waitFor(`${paint} === '#eff1f5'`, 'the installed skin on the real window')
      await app.eval(`${input}.scrollIntoView({block:'center'})`)
      await app.screenshot(join(w.dir, 'theme-gallery.png'))
      expect(existsSync(join(w.userData, 'theme-requests'))).toBe(false)
      await app.eval(`${input}.focus()`)
      await app.type('sunset')
      await app.waitFor(
        "document.querySelector('.s-theme-result')?.innerText.includes('paint.sunset')",
        'the remote search result',
      )
      await app.click('.s-theme-result')
      await app.waitFor(
        `${selected}?.innerText.includes('Sunset') && ${paint} === '#ffffcc'`,
        'the imported theme',
      )
      await app.click('.s-theme-remove')
      const confirm = '.app-dialog-button[data-variant=danger]'
      await app.waitFor(`!!document.querySelector('${confirm}')`, 'confirm theme removal')
      await app.press('Escape')
      await app.waitFor(
        `!document.querySelector('${confirm}') && ${paint} === '#ffffcc'`,
        'cancel preserves the theme',
      )
      await app.click('.s-theme-remove')
      await app.waitFor(`!!document.querySelector('${confirm}')`, 'remove the selected skin')
      // Simulate another window replacing the theme while this confirmation is open.
      await app.eval(`(async()=>{
        const key='hermes-desktop-user-themes-v1'
        const {values}=await window.hermes.invoke('prefs.read')
        const themes=JSON.parse(values[key])
        themes['vsc-sunset'].label='Sunset revised'
        await window.hermes.invoke('prefs.write',{changes:[{key,value:JSON.stringify(themes)}]})
        return true
      })()`)
      await app.waitFor(`${selected}?.innerText.includes('Sunset revised')`, 'peer change visible')
      await app.click(confirm)
      await app.waitFor(
        `!!document.querySelector('.app-dialog-error') && ${selected}?.innerText.includes('Sunset revised')`,
        'a stale confirmation cannot remove a replacement',
      )
      await app.press('Escape')
      await app.waitFor(`!document.querySelector('${confirm}')`, 'cancel stale removal')
      await app.click('.s-theme-remove')
      await app.waitFor(`!!document.querySelector('${confirm}')`, 'review the replacement')
      await app.click(confirm)
      await app.waitFor(`!${selected} && ${paint} === ''`, 'removed skin no longer paints the window')
      await app.eval("location.hash='#/settings?tab=config:appearance&page=theme'")
      await app.waitFor(
        `${selected}?.innerText.includes('Hermes Portal') && !document.querySelector('.s-theme-remove')`,
        'only built-in themes on the dedicated page',
      )
    })
  } finally {
    w.close()
  }
}, 120_000)
