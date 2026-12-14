/** Agents and Kanban in the Market (main's bundled desktop plugins): their switches write main's decision record and
 *  the choice survives a relaunch. */
import { afterEach, expect, test } from 'bun:test'
import { once } from 'node:events'

import { guard } from './conversation.e2e.test'
import { World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const KEY = 'hermes.desktop.pluginDecisions.v2'
const card = (name: string) => `[data-catalog-card][data-entry-id="${name}"]`

test(`portal: the Market's Agents and Kanban switches keep main's choices across a relaunch`, async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  await guard(w, app, 'built-in-features', async () => {
    await app.eval('location.hash="#/capabilities"')
    await app.waitFor(
      `!!document.querySelector('${card('hermes-bots')} [role=switch][aria-checked=true]')`,
      'Agents on',
    )
    await app.waitFor(
      `!!document.querySelector('${card('kanban')} [role=switch][aria-checked=false]')`,
      'Kanban off',
    )
    await app.click(`${card('hermes-bots')} [role=switch]`)
    await app.click(`${card('kanban')} [role=switch]`)
    await app.waitFor(
      `!!document.querySelector('${card('kanban')} [role=switch][aria-checked=true]')`,
      'Kanban on',
    )
    expect(JSON.parse(String(await app.eval(`localStorage.getItem(${JSON.stringify(KEY)})`)))).toEqual({
      'hermes-bots': false,
      kanban: true,
    })
    // Quit for real: the renderer's storage reaches disk on a clean exit, not on a kill.
    if (!app.process) throw new Error('Missing Electron process')
    const exited = once(app.process, 'exit')
    app.requestQuit()
    expect((await exited)[0]).toBe(0)
  })
  const next = await w.launch()
  await guard(w, next, 'built-in-features-relaunch', async () => {
    await next.eval('location.hash="#/capabilities"')
    await next.waitFor(
      `!!document.querySelector('${card('hermes-bots')} [role=switch][aria-checked=false]')`,
      'Agents still off',
    )
    await next.waitFor(
      `!!document.querySelector('${card('kanban')} [role=switch][aria-checked=true]')`,
      'Kanban still on',
    )
  })
})
