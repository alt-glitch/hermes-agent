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
const selected = '[data-plugin="trail"]'
const toggle = `${selected} [role=switch]`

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
  await window.waitFor(
    "!!document.querySelector('.cap-filters button:has(.codicon-add):enabled')",
    'plugin installer',
  )
}

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: plugin catalog searches the release and installs a reviewed port offline`, async () => {
    const w = await World.create([])
    world = w
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    const root = join(w.home, 'plugins', 'hermes-tern')
    const pick = '[data-catalog-plugin="hermes-tern"]'
    const explore = '.cap-filters button:has(.codicon-search)'
    await guard(w, app, 'plugin-catalog-' + shell, async () => {
      await open(app)
      await app.click(explore)
      await app.waitFor(`!!document.querySelector('${pick}')`, 'included catalog rows')
      await app.click('[data-catalog-plugin="accent-picker"]')
      await app.waitFor(
        `document.querySelector('[role=dialog]')?.innerText.includes('Reviewed commit')`,
        'pin',
      )
      await button(app, 'Back to results')
      await fill(app, 'plugin-query', 'link_pull_request')
      await button(app, 'Search')
      await app.waitFor(
        `!!document.querySelector('${pick}') && !document.querySelector('[data-catalog-plugin="spotify"]')`,
        'catalog search by tool name',
      )
      await app.click(pick)
      await button(app, 'Review repository')
      await app.waitFor(
        `document.querySelector('[role=dialog]')?.innerText.includes('write_review_guide')`,
        'reviewed manifest',
      )
      expect(existsSync(root)).toBe(false)
      await button(app, 'Install')
      await app.waitFor(
        `!!document.querySelector('[data-plugin="hermes-tern"] [role=switch][aria-checked=false]')`,
        'disabled until activated',
      )
      expect(existsSync(join(root, 'frontend', 'dist', 'entry.js'))).toBe(true)
      await app.click(explore)
      await app.waitFor(`!!document.querySelector('${pick}:disabled')`, 'installed plugin marked in catalog')
      await app.press('Escape')
    })
  }, 120_000)

  test(`${shell}: plugin review rejects changed files, settings survive restart and removal keeps data`, async () => {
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
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    const configured = 'River walk'
    const secret = 'synthetic-test-credential'
    await guard(w, app, 'plugin-' + shell, async () => {
      await open(app)
      await app.click('.cap-filters button:has(.codicon-add)')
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
      await app.waitFor(
        `!!document.querySelector('${toggle}[aria-checked=false]:enabled')`,
        'disabled install',
      )
      await app.click(toggle)
      await button(app, 'Confirm')
      await app.waitFor(`!!document.querySelector('${toggle}[aria-checked=true]:enabled')`, 'enabled')
      await app.click(selected + ' .cap-open')
      await button(app, 'Plugin options')
      await fill(app, 'title', configured)
      await fill(app, 'token', secret)
      await button(app, 'Save settings')
      await app.waitFor("!document.querySelector('[role=dialog]')", 'settings saved')
      expect(readFileSync(join(w.home, '.env'), 'utf8')).toContain(secret)
      const config = readFileSync(join(w.home, 'config.yaml'), 'utf8')
      expect(config).toContain(configured)
      expect(config).not.toContain(secret)
      await app.eval('location.hash="#/capabilities?tab=skills"')
      await app.waitFor(`!!document.querySelector('[data-skill="trail:map"]')`, 'plugin skill')
      await app.click('[data-skill="trail:map"] .cap-open')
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
    await guard(w, next, 'plugin-reopen-' + shell, async () => {
      await open(next)
      await next.click(selected + ' .cap-open')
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
      await next.click(selected + ' .cap-open')
      await button(next, 'Uninstall')
      await button(next, 'Uninstall')
      await next.waitFor(`!document.querySelector('${selected}')`, 'removed')
      expect(existsSync(installed)).toBe(false)
      expect(readFileSync(join(data, 'notes'), 'utf8')).toBe('Retained')
    })
  }, 120_000)
}
