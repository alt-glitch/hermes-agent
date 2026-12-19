/** An actual stdio MCP child and profile YAML, reached from the two inventory routes. */
import { afterEach, expect, test } from 'bun:test'
import { appendFileSync, existsSync, readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'

import { guard, sendPrompt } from './conversation.e2e.test'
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

/** The server's card on Connections, and the switch in its dialog that makes it available to agents. */
const opener = '[data-app="notes"] .conn-app-trigger'
const echo = '[role=dialog] [role=switch][aria-label="echo"]'
const toggle = '[role=dialog] [role=switch][aria-label="notes"]'
const python = join(dirname(HERMES), 'python')
const fixture = join(dirname(HERMES), '../../tests/integration/mcp_servers/server.py')

const closeDialog = async (app: AppWindow) => {
  await app.press('Escape')
  await app.waitFor("!document.querySelector('[role=dialog]')", 'dialog closed')
}

test(`portal: MCP server probe lists real tools, persists one exclusion and removes only the server`, async () => {
  const w = await World.create([])
  world = w
  const path = join(w.home, 'config.yaml')
  const app = await w.launch()
  const route = '#/connections'
  await guard(w, app, 'mcp-portal', async () => {
    await app.eval(`location.hash=${JSON.stringify(route)}`)
    const add = 'button.conn-add-btn:enabled'
    await app.waitFor(`!!document.querySelector('${add}')`, 'MCP installer')
    await app.click(add)
    await fill(app, 'name', 'notes')
    await fill(app, 'command', python)
    await fill(app, 'args', fixture)
    await button(app, 'Add server')
    // A configured local server is a connected app: it leads the directory.
    await app.waitFor(`!!document.querySelector('${opener}')`, 'server card')
    await app.click(opener)
    await app.waitFor(`!!document.querySelector('${toggle}[aria-checked=true]:enabled')`, 'enabled')
    await button(app, 'Test connection')
    await app.waitFor(`!!document.querySelector('${echo}[aria-checked=true]:enabled')`, 'tools received')
    await app.click(echo)
    await button(app, 'Save changes')
    await app.waitFor("!document.querySelector('[role=dialog]')", 'filter saved')
    expect(readFileSync(path, 'utf8')).toContain('echo')
    await app.click(opener)
    await app.click(toggle)
    await app.waitFor(`!!document.querySelector('${toggle}[aria-checked=false]:enabled')`, 'disabled')
    await closeDialog(app)
  })
  const next = await w.launch()
  await guard(w, next, 'mcp-reopen-portal', async () => {
    await next.eval(`location.hash=${JSON.stringify(route)}`)
    await next.waitFor(`!!document.querySelector('${opener}')`, 'server card')
    await next.click(opener)
    await next.waitFor(`!!document.querySelector('${toggle}[aria-checked=false]:enabled')`, 'still disabled')
    await next.click(toggle)
    await next.waitFor(`!!document.querySelector('${toggle}[aria-checked=true]:enabled')`, 'enabled again')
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

test(`portal: a bearer token typed on Add server reaches only the agent's .env; config keeps a reference`, async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  await guard(w, app, 'mcp-bearer-portal', async () => {
    await app.eval(`location.hash='#/connections'`)
    const add = 'button.conn-add-btn:enabled'
    await app.waitFor(`!!document.querySelector('${add}')`, 'MCP installer')
    await app.click(add)
    await fill(app, 'name', 'remote')
    await app.eval(`(() => {
      const s = document.querySelector('[role=dialog] select[name=transport]')
      Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(s, 'http')
      s.dispatchEvent(new Event('change', { bubbles: true }))
    })()`)
    await fill(app, 'url', 'https://example.org/mcp')
    await button(app, 'Bearer token')
    await fill(app, 'bearer', 'Bearer sk-e2e-1')
    await button(app, 'Add server')
    await app.waitFor("!document.querySelector('[role=dialog]')", 'added')
    await app.waitFor(`!!document.querySelector('[data-app="remote"] .conn-app-trigger')`, 'server card')
  })
  const yaml = readFileSync(join(w.home, 'config.yaml'), 'utf8')
  // The YAML writer may quote the value or use flow style: compare the value, not the layout.
  expect(yaml).toMatch(/Authorization: '?Bearer \$\{MCP_REMOTE_API_KEY\}'?/)
  expect(yaml).not.toContain('sk-e2e-1')
  expect(readFileSync(join(w.home, '.env'), 'utf8')).toContain('MCP_REMOTE_API_KEY=sk-e2e-1')
})

test(`portal: a server an open chat holds shows its tools without connecting again; Test connects`, async () => {
  const w = await World.create([{ text: 'Ready.' }])
  world = w
  // Each start of the server leaves a line: the chat's connection is one, the dialog must add none.
  const starts = join(w.dir, 'starts')
  const script = `echo start >> ${JSON.stringify(starts)}; exec ${JSON.stringify(python)} ${JSON.stringify(fixture)}`
  appendFileSync(
    join(w.home, 'config.yaml'),
    `mcp_servers:\n  notes:\n    command: /bin/sh\n    args: [-c, ${JSON.stringify(script)}]\n`,
  )
  const count = () => (existsSync(starts) ? readFileSync(starts, 'utf8').trim().split('\n').length : 0)
  const app = await w.launch()
  await guard(w, app, 'mcp-live-tools', async () => {
    await sendPrompt(app, 'Hello')
    await app.waitFor(`document.body.innerText.includes('Ready.')`, 'the reply')
    await app.eval(`location.hash='#/connections'`)
    await app.waitFor(`!!document.querySelector('${opener}')`, 'server card')
    await app.click(opener)
    await app.waitFor(`!!document.querySelector('[data-mcp-runtime=connected]')`, 'the chat holds it live')
    const held = count()
    expect(held).toBeGreaterThan(0)
    // The chat's own connection answers: the tools show without pressing Test, and nothing new starts.
    await app.waitFor(`!!document.querySelector('${echo}')`, 'tools from the live connection')
    expect(count()).toBe(held)
    expect(await app.eval<string>(`document.querySelector('[role=dialog]').innerText`)).not.toMatch(/\d+ ms/)
    await button(app, 'Test connection')
    await app.waitFor(
      `document.querySelector('[role=dialog]').innerText.match(/\\d+ ms/) !== null`,
      'a fresh test',
    )
    expect(count()).toBe(held + 1)
  })
})
