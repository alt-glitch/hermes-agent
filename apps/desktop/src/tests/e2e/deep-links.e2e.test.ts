/** OS delivery from two processes. All four targets share the actual launch,
 * IPC and consent flows. No external repositories, MCP server or hub required. */
import { afterEach, expect, test } from 'bun:test'
import { appendFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const choose = async (app: AppWindow, name: string) => {
  const item = `[...document.querySelectorAll('[role=dialog] button:enabled')].find(b=>b.innerText.trim()===${JSON.stringify(name)})`
  await app.waitFor(`!!(${item})`, name)
  await app.eval(`(${item}).click()`)
}

test(`portal: OS deep links review a plugin, skill and MCP server in the current profile`, async () => {
  const w = await World.create([])
  world = w
  const skills = join(w.dir, 'optional')
  const skill = join(skills, 'writing', 'river-walk')
  mkdirSync(skill, { recursive: true })
  writeFileSync(
    join(skill, 'SKILL.md'),
    '---\nname: river-walk\ndescription: Record a hike\n---\nDescribe the weather.\n',
  )
  appendFileSync(join(w.home, '.env'), `HERMES_OPTIONAL_SKILLS=${skills}\n`)
  const folder = join(w.home, 'plugins', 'hermes-tern')
  const config = join(w.home, 'config.yaml')
  const app = await w.launch({
    deepLink: 'hermes://plugin/install?catalog=hermes-tern&repo=invalid%2Frepo&enable=true&profile=other',
  })
  await guard(w, app, 'deep-links-portal', async () => {
    const dialog = `document.querySelector('[role=dialog]')`
    await app.waitFor(`${dialog}?.innerText.includes('hermes-tern')`, 'cold launch to release')
    expect(existsSync(folder)).toBe(false)
    await choose(app, 'Review repository')
    await app.waitFor(`${dialog}?.innerText.includes('write_review_guide')`, 'review before installation')
    expect(existsSync(folder)).toBe(false)
    await choose(app, 'Install')
    // The Market's Installed filter lists it, off until the person turns it on.
    const installed = `[...document.querySelectorAll('[data-catalog-toolbar] [data-slot="segmented-control"] button')].find(b=>b.innerText.trim().startsWith('Installed'))`
    await app.waitFor(`!!(${installed})`, 'Installed filter')
    await app.eval(`(${installed}).click()`)
    await app.waitFor(
      `!!document.querySelector('[data-entry-id="hermes-tern"] [role=switch][aria-checked=false]')`,
      'installed disabled despite link',
    )

    w.openLink('hermes://plugin/install?catalog=missing-link-test&repo=hermes-tern')
    await app.waitFor(
      `${dialog}?.innerText.includes('missing-link-test') && ${dialog}?.innerText.includes('Nothing was installed')`,
      'unknown entry',
    )
    await app.press('Escape')
    await app.waitFor(`!${dialog}`, 'dismiss')

    w.openLink('hermes://skill/install?identifier=official%2Fwriting%2Friver-walk&force=true')
    await app.waitFor(`${dialog}?.innerText.includes('official/writing/river-walk')`, 'source confirmation')
    expect(await app.eval("!!document.querySelector('.cap-doc')")).toBe(false)
    await choose(app, 'Preview')
    await app.waitFor(
      "document.querySelector('.cap-doc')?.innerText.includes('Describe the weather.')",
      'skill preview',
    )
    expect(existsSync(join(w.home, 'skills', 'writing', 'river-walk'))).toBe(false)
    await choose(app, 'Install')
    // The Skills tab's Installed filter lists it (the discovery page shelves only some skills).
    await app.waitFor(`!${dialog} && location.hash.includes('tab=skills') && !!(${installed})`, 'Skills tab')
    await app.eval(`(${installed}).click()`)
    await app.waitFor(`!!document.querySelector('[data-entry-id="installed:river-walk"]')`, 'skill installed')

    const draft = { command: 'echo', args: ['no server started', 'echo Ω'], env: { LABEL: 'linked' } }
    const encoded = Buffer.from(JSON.stringify(draft)).toString('base64url')
    w.openLink('hermes://mcp/install?name=linknotes&config=' + encoded + '&enabled=true')
    await app.waitFor(`document.querySelector('input[name=name]')?.value === 'linknotes'`, 'MCP review')
    expect(await app.eval("document.querySelector('textarea[name=args]').value")).toBe(draft.args.join('\n'))
    expect(await app.eval("document.querySelector('textarea[name=env]').value")).toBe('LABEL=linked')
    expect(await app.eval("document.querySelector('[role=dialog] [type=submit]').disabled")).toBe(true)
    expect(readFileSync(config, 'utf8')).not.toContain('linknotes')
    const hash = await app.eval<string>('location.hash')
    expect(hash).not.toContain(encoded)
    expect(hash).not.toContain('linknotes')
    await app.click('input[name=consent]')
    await choose(app, 'Add server')
    // Added off, as the link asked for review: its card is on Connections, its switch in its dialog.
    await app.waitFor(`!!document.querySelector('[data-app="linknotes"]')`, 'server card')
    await app.click('[data-app="linknotes"] .conn-app-trigger')
    await app.waitFor(
      `!!document.querySelector('[role=dialog] [role=switch][aria-label="linknotes"][aria-checked=false]')`,
      'server added disabled',
    )
    await app.press('Escape')
    await app.waitFor(`!${dialog}`, 'server dialog closed')
    expect(readFileSync(config, 'utf8')).toContain('linknotes')

    w.openLink('hermes://open/settings?tab=about&connection=other')
    await app.waitFor(`location.hash === '#/settings?tab=about'`, 'ordinary route')
    await app.eval(`location.hash=${JSON.stringify(hash)}`)
    await app.waitFor(`!!document.querySelector('[data-app="linknotes"]')`, 'return to server list')
    expect(await app.eval(`!!${dialog}`)).toBe(false)
  })
}, 120_000)
