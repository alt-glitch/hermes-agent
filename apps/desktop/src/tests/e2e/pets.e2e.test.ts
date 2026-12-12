/** A synthetic installed pet exercises the gallery and both native windows with the real backend. */
import { expect, test } from 'bun:test'
import { once } from 'node:events'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { AppWindow, Page, World, until } from './world'

const pop = `document.querySelector('.pet-companion').dispatchEvent(new MouseEvent('click',{bubbles:true,shiftKey:true}))`
const sprite = "!!document.querySelector('.pet-companion .pet-sprite')"

for (const shell of ['classic', 'portal'] as const) {
  test(`${shell}: installed pet gallery, overlay and restart preserve the renamed companion`, async () => {
    const world = await World.create([{ text: 'unused' }])
    const launch = () =>
      world.launch({
        prefs: { 'hermes.desktop.agentShell.v1': String(shell === 'portal') },
        env: { HOME: world.dir },
      })
    try {
      const window = await launch()
      const sheet = await window.eval<string>(`(()=>{
        const canvas=document.createElement('canvas')
        canvas.width=1536
        canvas.height=1872
        canvas.getContext('2d').fillRect(0,0,2*192,208)
        return canvas.toDataURL().split(',')[1]
      })()`)
      const folder = join(world.home, 'pets/local')
      mkdirSync(folder, { recursive: true })
      writeFileSync(join(folder, 'sprite.png'), Buffer.from(sheet, 'base64'))
      writeFileSync(join(folder, 'pet.json'), JSON.stringify({ displayName: 'Local' }))
      await window.eval("location.hash='#/settings?tab=config:appearance&page=pet'")
      await window.waitFor("!!document.querySelector('.s-pet-choice:enabled')", 'installed local gallery')
      await window.click('.s-pet-choice')
      await window.waitFor(sprite, 'floating companion')
      expect(
        await window.eval(
          "document.querySelector('.pet-companion .pet-sprite').style.animationTimingFunction",
        ),
      ).toContain('steps(2')
      await window.click('.s-pet-card button[aria-label="Rename Local"]')
      const rename = '.s-pet-card form input'
      await window.waitFor(`!!document.querySelector('${rename}')`, 'rename input')
      await window.eval(`document.querySelector('${rename}').select()`)
      await window.type('Test Pet')
      await window.press('Enter')
      await window.waitFor(
        "document.querySelector('.s-pet-choice[aria-pressed=true]')?.innerText.includes('Test Pet')",
        'renamed active pet',
      )
      const config = join(world.home, 'config.yaml')
      expect(readFileSync(config, 'utf8')).toContain('slug: test-pet')
      const existing = new Set((await AppWindow.targets(window.port)).map(item => item.webSocketDebuggerUrl))
      await window.eval(pop)
      const out = await until(
        async () =>
          (await AppWindow.targets(window.port)).find(
            item => item.type === 'page' && !existing.has(item.webSocketDebuggerUrl),
          ),
        15_000,
        'detached pet window',
      )
      const overlay = new AppWindow(await Page.open(out.webSocketDebuggerUrl, out.url), window.port)
      await overlay.waitFor(sprite, 'active pet in overlay')
      await overlay.eval(pop)
      await window.waitFor(sprite, 'companion returned to the app')
      overlay.close()
      if (!window.process) throw new Error('Missing Electron process')
      const exited = once(window.process, 'exit')
      await window.eval("window.hermes.send('app.quit')")
      expect((await exited)[0]).toBe(0)
      const next = await launch()
      await next.waitFor(sprite, 'companion restored from profile')
      await next.click('.pet-companion')
      const remove = '.s-pet-card button[aria-label="Uninstall Test Pet"]'
      await next.waitFor(`!!document.querySelector('${remove}')`, 'installed after restart')
      await next.click(remove)
      await next.waitFor(
        "!!document.querySelector('.app-dialog-button[data-variant=danger]')",
        'confirm deletion',
      )
      expect(existsSync(join(world.home, 'pets/test-pet/sprite.png'))).toBe(true)
      await next.click('.app-dialog-button[data-variant=danger]')
      await next.waitFor("!document.querySelector('.pet-companion,.s-pet-choice')", 'removed pet')
      expect(existsSync(join(world.home, 'pets/test-pet'))).toBe(false)
      next.close()
    } finally {
      world.close()
    }
  }, 120_000)
}
