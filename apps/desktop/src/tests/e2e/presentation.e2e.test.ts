/** Visit the same saved settings through the Command Center, Classic and Portal. */
import { expect, test } from 'bun:test'
import { appendFileSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { World, until } from './world'

for (const shell of ['classic', 'portal'] as const) {
  test(`${shell}: memory status and reading preferences follow saved values`, async () => {
    const world = await World.create([{ text: 'unused' }])
    try {
      const config = join(world.home, 'config.yaml')
      appendFileSync(
        config,
        'memory:\n  memory_enabled: false\n  user_profile_enabled: true\n  provider: fixture-memory\n',
      )
      const window = await world.launch({
        prefs: {
          'hermes.desktop.agentShell.v1': String(shell === 'portal'),
          'hermes.desktop.chat-text-scale.v1': '1.1',
        },
        env: { HOME: world.dir },
      })
      const summary =
        "document.body.innerText.includes('USER.md only') && document.body.innerText.includes('fixture-memory')"
      await window.eval("location.hash='#/command-center?section=maintenance'")
      await window.waitFor(summary, 'memory summary from saved config')
      await window.eval("location.hash='#/settings?tab=config:memory&page=persistent'")
      await window.waitFor(
        "!!document.querySelector('.s-row input.s-input') && " + summary,
        'memory fields from saved config',
      )
      await window.eval("location.hash='#/settings?tab=config:appearance&page=typography'")
      const size =
        "[...document.querySelectorAll('.s-appearance .s-segments')].find(group=>group.textContent.includes('175%'))"
      await window.waitFor(`!!${size}`, 'chat text size')
      expect(await window.eval(`${size}.querySelector('[aria-pressed=true]').textContent`)).toBe('110%')
      await window.eval(`[...${size}.children].find(b=>b.textContent==='125%').click()`)
      await window.waitFor(
        "document.documentElement.style.getPropertyValue('--chat-text-scale') === '1.25'",
        'saved text scale applied',
      )
      if (shell === 'portal') {
        await window.eval(
          "document.querySelector('.s-radios[data-kind=accent] label:nth-of-type(2) input').click()",
        )
        await window.waitFor("document.documentElement.dataset.portalAccent === 'violet'", 'applied accent')
        await window.eval(
          "document.querySelector('.s-radios[data-kind=artwork] label:nth-of-type(2) input').click()",
        )
        await window.waitFor(
          "getComputedStyle(document.documentElement).getPropertyValue('--artwork-image').includes('ascend')",
          'applied artwork',
        )
      }
      await window.eval("document.querySelector('.s-appearance .s-search-box input').focus()")
      await window.type('chat font')
      const font = ".s-appearance .s-font-controls input[aria-label='Chat Font']"
      await window.waitFor(`!!document.querySelector("${font}")`, 'font search')
      expect(await window.eval("document.querySelectorAll('.s-appearance .s-row').length")).toBe(1)
      await window.eval(`document.querySelector("${font}").focus()`)
      await window.type('monospace')
      await window.press('Enter')
      await window.waitFor(
        "document.documentElement.style.getPropertyValue('--dt-font-sans').startsWith('monospace')",
        'active profile font applied',
      )
      await until(
        () => (readFileSync(config, 'utf8').includes('monospace') ? true : null),
        10_000,
        'font saved',
      )
      window.close()
    } finally {
      world.close()
    }
  }, 120_000)
}
