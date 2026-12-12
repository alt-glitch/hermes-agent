/** An actual stdio MCP child and profile YAML, reached from the two inventory routes. */
import { afterEach, expect, test } from 'bun:test'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { HERMES, World, type AppWindow } from './world'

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
  const field = `document.querySelector('[role=dialog] [name="${name}"]')`
  await app.waitFor(`!!${field}`, name)
  await app.eval(`${field}.focus()`)
  await app.type(text)
}

const opener = '[data-server="notes"] .cap-open'
const echo = '[role=dialog] [role=switch][aria-label="echo"]'
const toggle = '[data-server="notes"] [role=switch]'
const python = join(dirname(HERMES), 'python')
const fixture = join(dirname(HERMES), '../../tests/integration/mcp_servers/server.py')

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: MCP server probe lists real tools, persists one exclusion and removes only the server`, async () => {
    const w = await World.create([])
    world = w
    const path = join(w.home, 'config.yaml')
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    const route = shell === 'portal' ? '#/connections' : '#/capabilities?tab=connectors'
    await guard(w, app, 'mcp-' + shell, async () => {
      await app.eval(`location.hash=${JSON.stringify(route)}`)
      const add = '.cap-filters button:has(.codicon-add):enabled'
      await app.waitFor(`!!document.querySelector('${add}')`, 'MCP installer')
      await app.click(add)
      await fill(app, 'name', 'notes')
      await fill(app, 'command', python)
      await fill(app, 'args', fixture)
      await button(app, 'Add server')
      await app.waitFor(`!!document.querySelector('${toggle}[aria-checked=true]:enabled')`, 'enabled')
      await app.click(opener)
      await button(app, 'Test connection')
      await app.waitFor(`!!document.querySelector('${echo}[aria-checked=true]:enabled')`, 'tools received')
      await app.click(echo)
      await button(app, 'Save changes')
      await app.waitFor("!document.querySelector('[role=dialog]')", 'filter saved')
      expect(readFileSync(path, 'utf8')).toContain('echo')
      await app.click(toggle)
      await app.waitFor(`!!document.querySelector('${toggle}[aria-checked=false]:enabled')`, 'disabled')
    })
    const next = await w.launch()
    await guard(w, next, 'mcp-reopen-' + shell, async () => {
      await next.eval(`location.hash=${JSON.stringify(route)}`)
      await next.waitFor(
        `!!document.querySelector('${toggle}[aria-checked=false]:enabled')`,
        'still disabled',
      )
      await next.click(toggle)
      await next.waitFor(`!!document.querySelector('${toggle}[aria-checked=true]:enabled')`, 'enabled again')
      await next.click(opener)
      await button(next, 'Test connection')
      await next.waitFor(`!!document.querySelector('${echo}[aria-checked=false]:enabled')`, 'disabled tool')
      expect(
        await next.eval(
          `document.querySelector('[role=dialog] [aria-label="add"]')?.getAttribute('aria-checked')`,
        ),
      ).toBe('true')
      await button(next, 'Remove')
      await button(next, 'Confirm')
      await next.waitFor(
        `!document.querySelector('${opener}') && !document.querySelector('[role=dialog]')`,
        'removed',
      )
      const yaml = readFileSync(path, 'utf8')
      expect(yaml).not.toContain('mcp_servers')
      expect(yaml).toContain(w.baseUrl)
    })
  })
}
