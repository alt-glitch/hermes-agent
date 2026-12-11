/**
 * The update hold end to end in the real app, both shells: with `hermes update`'s marker in the
 * home and its owner alive, the window shows main's hold screen instead of starting a backend;
 * "Start anyway…" asks first; once the update's marker is gone, Hermes starts by itself.
 */

import { afterEach, expect, test } from 'bun:test'
import { rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { World } from './world'

const SHELL_KEY = 'hermes.desktop.agentShell.v1'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`
const button = (text: string): string =>
  `[...document.querySelectorAll('button')].find(b => b.innerText.trim() === ${JSON.stringify(text)})`

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: an update holding the install shows the hold screen, then Hermes starts`, async () => {
    const w = await World.create([{ text: 'Hello.' }])
    world = w
    const marker = join(w.home, '.hermes-update-in-progress')
    // This test's own process stands in for the update that is still running.
    writeFileSync(marker, `${process.pid}\n${new Date().toISOString()}\n`)
    const window = await w.launch({ prefs: shell === 'classic' ? { [SHELL_KEY]: 'false' } : {} })
    await guard(w, window, `hold-${shell}`, async () => {
      await window.waitFor(has('An earlier update still holds Hermes'), 'the hold screen', 60_000)
      expect(await window.eval<boolean>(has(`process ${process.pid}`))).toBe(true)
      await window.eval(`${button('Start anyway…')}.click()`)
      await window.waitFor(has('Start Hermes while the update still holds it?'), 'the confirmation')
      await window.eval(`${button('Keep waiting')}.click()`)
      await window.waitFor(has('An earlier update still holds Hermes'), 'back to waiting')
      rmSync(marker)
      await window.waitFor(
        `!${has('An earlier update still holds Hermes')} && !!document.querySelector('[data-composer-input]')`,
        'Hermes to start by itself',
        60_000,
      )
    })
  })
}
