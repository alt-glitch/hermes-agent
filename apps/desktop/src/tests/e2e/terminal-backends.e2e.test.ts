/** The terminal toolset's backend picker (main's terminal-backend-panel.tsx) against the real backend: probes shown
 *  with their reasons, a backend that needs setup chosen only after asking, and the choice in config.yaml. */
import { afterEach, expect, test } from 'bun:test'
import { chmodSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { until, World } from './world'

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

const EXECUTION = `[...document.querySelectorAll('.s-row')].find(r=>r.querySelector('.s-row-title')?.innerText.trim()==='Execution Backend')`
const option = (name: string) =>
  `[...document.querySelectorAll('[role=option]')].find(o=>o.innerText.trim()===${JSON.stringify(name)})`

test(`portal: Settings' Execution backend reads the same probes, dimming one this machine cannot run`, async () => {
  const w = await World.create([])
  world = w
  // A container (KUBERNETES_SERVICE_HOST) whose docker answers nothing: main's 447ca80288 case.
  const docker = join(w.dir, 'docker-without-engine')
  writeFileSync(docker, '#!/bin/sh\nexit 1\n')
  chmodSync(docker, 0o755)
  const app = await w.launch({ env: { KUBERNETES_SERVICE_HOST: '10.0.0.1', HERMES_DOCKER_BINARY: docker } })
  await guard(w, app, 'execution-backend', async () => {
    await app.waitFor("!!document.querySelector('.portal-shell')", 'Portal ready', 60_000)
    await app.eval('location.hash="#/settings?tab=config:advanced&page=terminal"')
    await app.waitFor(
      `!!(${EXECUTION})?.querySelector('[data-slot=blocked-backends]')`,
      'the probes answered',
    )
    expect(await app.eval<string>(`(${EXECUTION}).innerText`)).toContain(
      'Docker / Podman: Hermes runs inside a container with no Docker engine attached',
    )
    await app.eval(`(${EXECUTION}).querySelector('[role=combobox]').focus()`)
    await app.press('Enter')
    await app.waitFor(`!!(${option('SSH')})`, 'the options')
    // main's schema list with the probes' labels; singularity is a catalogue plugin in main, not offered.
    expect(
      await app.eval<string[]>(`[...document.querySelectorAll('[role=option]')].map(o=>o.innerText.trim())`),
    ).toEqual(['Local', 'Docker / Podman', 'SSH', 'Modal', 'Daytona', 'Vercel Sandbox'])
    expect(await app.eval(`(${option('Docker / Podman')}).dataset.disabled`)).toBe('')
    expect(await app.eval(`(${option('Local')}).dataset.disabled`)).toBeUndefined()
    await app.eval(`(${option('SSH')}).focus()`)
    await app.press('Enter')
    await until(
      async () => /backend: ssh/.test(readFileSync(join(w.home, 'config.yaml'), 'utf8')) || null,
      15_000,
      'backend: ssh',
    )
  })
})
