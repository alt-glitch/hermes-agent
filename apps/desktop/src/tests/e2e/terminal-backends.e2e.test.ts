/** The terminal toolset's backend picker (main's terminal-backend-panel.tsx) against the real backend: probes shown
 *  with their reasons, a backend that needs setup chosen only after asking, and the choice in config.yaml. */
import { afterEach, expect, test } from 'bun:test'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const row = (name: string) => `[role=dialog] button.terminal-backend[data-backend="${name}"]`

test(`portal: the terminal toolset picks where commands run, asking first when setup is missing`, async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  await guard(w, app, 'terminal-backends', async () => {
    await app.eval('location.hash="#/capabilities?tab=toolsets"')
    await app.waitFor(`!!document.querySelector('[data-toolset="terminal"] .cap-open')`, 'terminal toolset')
    await app.click('[data-toolset="terminal"] .cap-open')
    await app.waitFor(`!!document.querySelector('${row('local')}[aria-pressed=true]')`, 'local in use')
    // No ssh host or user in this home: the row says what is missing.
    expect(await app.eval(`document.querySelector('${row('ssh')}').dataset.status`)).toBe('needs_setup')
    expect(await app.eval(`document.querySelector('${row('ssh')}').innerText`)).toContain('terminal.ssh_host')
    await app.click(row('ssh'))
    await app.waitFor(`!!document.querySelector('[role=alertdialog]')`, 'asks first')
    expect(readFileSync(join(w.home, 'config.yaml'), 'utf8')).not.toContain('backend: ssh')
    const anyway = `[...document.querySelectorAll('[role=alertdialog] button')].find(b=>b.innerText.trim()==='Select anyway')`
    await app.eval(`(${anyway}).click()`)
    await app.waitFor(`!!document.querySelector('${row('ssh')}[aria-pressed=true]')`, 'ssh in use')
  })
  expect(readFileSync(join(w.home, 'config.yaml'), 'utf8')).toContain('backend: ssh')
})
