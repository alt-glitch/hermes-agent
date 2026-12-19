/** Install from a disposable package, always review the actual revision and
 * keep one credential out of both config and the next settings form. */
import { afterEach, expect, test } from 'bun:test'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const button = async (app: AppWindow, name: string) => {
  const item = `[...document.querySelectorAll('[role=dialog] button:enabled')].find(b=>b.innerText.trim()===${JSON.stringify(name)})`
  await app.waitFor(`!!(${item})`, name)
  await app.eval(`(${item}).click()`)
}
const fill = async (app: AppWindow, name: string, text: string) => {
  const field = `document.querySelector('[role=dialog] input[name="${name}"]')`
  await app.waitFor(`!!${field}`, name)
  await app.eval(`${field}.focus()`)
  await app.type(text)
}
const selected = '[data-entry-id="trail"]'
const toggle = `${selected} [role=switch]`
/** A Market card's own button: it opens the plugin (about, options and uninstall, or its install review). */
const card = (id: string) => `[data-entry-id="${id}"] button[aria-haspopup=dialog]`
const INSTALL_FROM_GIT = 'button[aria-label="Install from Git"]'

const manifest = `[plugin]
id="trail"
name="Trail notes"
version="1.0"
api=1
skills="skills"
[settings.title]
type="string"
[settings.token]
type="secret"
env="TRAIL_TOKEN"
`

const open = async (window: AppWindow) => {
  await window.eval('location.hash="#/capabilities?tab=plugins"')
  await window.waitFor(`!!document.querySelector('${INSTALL_FROM_GIT}:enabled')`, 'plugin installer')
}

/** The Market's quick filter: only what this agent has installed, as a plain grid. */
const installedOnly = async (window: AppWindow) => {
  const item = `[...document.querySelectorAll('[data-catalog-toolbar] [data-slot="segmented-control"] button')].find(b=>b.innerText.trim().startsWith('Installed'))`
  await window.waitFor(`!!(${item})`, 'Installed filter')
  await window.eval(`(${item}).click()`)
  await window.waitFor(`(${item}).getAttribute('aria-pressed')==='true'`, 'Installed filter on')
}

const search = async (window: AppWindow, text: string) => {
  const field = `document.querySelector('[data-catalog-toolbar] input')`
  await window.waitFor(`!!${field}`, 'catalog search')
  await window.eval(`${field}.focus()`)
  await window.type(text)
}

test(`portal: plugin catalog searches the release and installs a reviewed port offline`, async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  const root = join(w.home, 'plugins', 'hermes-tern')
  const pick = '[data-entry-id="hermes-tern"]'
  await guard(w, app, 'plugin-catalog-portal', async () => {
    await open(app)
    // The release's catalogue shelves by tier on the discovery page (a curated pick sits in the
    // featured slider instead, so the shelf is checked on an official plugin main does not feature).
    await app.waitFor(
      `!!document.querySelector('[data-catalog-tier="official"] [data-entry-id="singularity"]')`,
      'official catalogue shelf',
    )
    // A plugin this version leaves out says so plainly on its card and offers no install.
    const leftOut = '[data-entry-id="accent-picker"]'
    await app.waitFor(`!!document.querySelector('${leftOut} [data-unavailable]')`, 'left-out plugin card')
    expect(
      await app.eval<string>(`document.querySelector('${leftOut} [data-unavailable]').innerText`),
    ).toContain('not available in this version of Hermes')
    expect(await app.eval(`!!document.querySelector('${leftOut} button[aria-label^="Add "]')`)).toBe(false)
    await app.click(card('singularity'))
    await app.waitFor(`document.querySelector('[role=dialog]')?.innerText.includes('Reviewed commit')`, 'pin')
    await app.press('Escape')
    await app.waitFor("!document.querySelector('[role=dialog]')", 'review closed')
    await search(app, 'link_pull_request')
    await app.waitFor(
      `!!document.querySelector('${pick}') && !document.querySelector('[data-entry-id="spotify"]')`,
      'catalog search by tool name',
    )
    await app.click(card('hermes-tern'))
    await button(app, 'Review repository')
    await app.waitFor(
      `document.querySelector('[role=dialog]')?.innerText.includes('write_review_guide')`,
      'reviewed manifest',
    )
    expect(existsSync(root)).toBe(false)
    await button(app, 'Install')
    await app.waitFor(
      `!!document.querySelector('${pick} [role=switch][aria-checked=false]')`,
      'disabled until activated',
    )
    expect(existsSync(join(root, 'frontend', 'dist', 'entry.js'))).toBe(true)
    // Installed now: its card carries the switch, and the Installed filter lists it.
    expect(await app.eval(`!!document.querySelector('${pick} button[aria-label^="Add "]')`)).toBe(false)
    await installedOnly(app)
    await app.waitFor(`!!document.querySelector('${pick}')`, 'installed plugin under Installed')
  })
}, 120_000)

test(`portal: plugin review rejects changed files, settings survive restart and removal keeps data`, async () => {
  const w = await World.create([])
  world = w
  const source = join(w.dir, 'package')
  const installed = join(w.home, 'plugins', 'trail')
  mkdirSync(source)
  const file = join(source, 'plugin.toml')
  writeFileSync(file, manifest)
  const skill = join(source, 'skills', 'map')
  mkdirSync(skill, { recursive: true })
  writeFileSync(
    join(skill, 'SKILL.md'),
    '---\nname: map\ndescription: Map a trail\n---\nPlot the route on paper.',
  )
  const app = await w.launch()
  const configured = 'River walk'
  const secret = 'synthetic-test-credential'
  await guard(w, app, 'plugin-portal', async () => {
    await open(app)
    await app.click(INSTALL_FROM_GIT)
    await fill(app, 'source', source)
    await button(app, 'Review repository')
    await app.waitFor(
      "document.querySelector('[role=dialog]')?.innerText.includes('TRAIL_TOKEN')",
      'credential disclosure',
    )
    writeFileSync(file, manifest.replace('1.0', '2.0'))
    await button(app, 'Install')
    await app.waitFor("!!document.querySelector('[role=dialog] [role=alert]')", 'stale review')
    expect(existsSync(installed)).toBe(false)
    await button(app, 'Back')
    await button(app, 'Review repository')
    await app.waitFor("document.querySelector('[role=dialog]')?.innerText.includes('2.0')", 'new review')
    await button(app, 'Install')
    await installedOnly(app)
    await app.waitFor(`!!document.querySelector('${toggle}[aria-checked=false]:enabled')`, 'disabled install')
    await app.click(toggle)
    await button(app, 'Confirm')
    await app.waitFor(`!!document.querySelector('${toggle}[aria-checked=true]:enabled')`, 'enabled')
    await app.click(card('trail'))
    await button(app, 'Plugin options')
    await fill(app, 'title', configured)
    await fill(app, 'token', secret)
    await button(app, 'Save settings')
    await app.waitFor("!document.querySelector('[role=dialog]')", 'settings saved')
    expect(readFileSync(join(w.home, '.env'), 'utf8')).toContain(secret)
    const config = readFileSync(join(w.home, 'config.yaml'), 'utf8')
    expect(config).toContain(configured)
    expect(config).not.toContain(secret)
    // Settings > Plugins lists the plugins that declare settings and opens the same saved form.
    await app.eval('location.hash="#/settings?tab=plugins"')
    const row = '[data-testid="plugin-settings-row-trail"]'
    await app.waitFor(`!!document.querySelector('${row}')`, 'plugin settings row')
    await app.click(row)
    await app.waitFor(
      `document.querySelector('[role=dialog] input[name=title]')?.value===${JSON.stringify(configured)}`,
      'saved value in Settings > Plugins',
    )
    await app.press('Escape')
    await app.waitFor("!document.querySelector('[role=dialog]')", 'settings form closed')
    await app.eval('location.hash="#/capabilities?tab=skills"')
    await installedOnly(app)
    await app.waitFor(`!!document.querySelector('[data-entry-id="installed:trail:map"]')`, 'plugin skill')
    await app.click(card('installed:trail:map'))
    await app.waitFor(
      `document.querySelector('.cap-doc')?.innerText.includes('Plot the route')`,
      'skill content',
    )
    expect(await app.eval("!!document.querySelector('[role=dialog] .codicon-edit')")).toBe(false)
    await app.press('Escape')
  })
  const data = join(w.home, 'plugin-data', 'trail')
  mkdirSync(data, { recursive: true })
  writeFileSync(join(data, 'notes'), 'Retained')
  const next = await w.launch()
  await guard(w, next, 'plugin-reopen-portal', async () => {
    await open(next)
    await installedOnly(next)
    await next.click(card('trail'))
    await button(next, 'Plugin options')
    await next.waitFor(
      `document.querySelector('input[name=title]')?.value===${JSON.stringify(configured)}`,
      'settings restored',
    )
    expect(await next.eval("document.querySelector('input[name=token]').value")).toBe('')
    await next.press('Escape')
    await next.waitFor("!document.querySelector('[role=dialog]')", 'close')
    await next.click(toggle)
    await next.waitFor(`!!document.querySelector('${toggle}[aria-checked=false]:enabled')`, 'disabled')
    await next.click(card('trail'))
    await button(next, 'Uninstall')
    await button(next, 'Uninstall')
    await next.waitFor(`!document.querySelector('${selected}')`, 'removed')
    expect(existsSync(installed)).toBe(false)
    expect(readFileSync(join(data, 'notes'), 'utf8')).toBe('Retained')
  })
}, 120_000)
