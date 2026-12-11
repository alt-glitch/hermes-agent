/**
 * SOUL.md in the classic profile manager, in the real app against the real backend: the editor
 * shows the profile's file as it is on disk, an edit is saved (Mod+S, then the button for a second
 * edit) and lands in the file, and a fresh visit to the page reads the saved text back.
 */

import { afterEach, test } from 'bun:test'
import { readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { until, World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const EDITOR = `document.querySelector('.profile-soul .cm-content')`
const SAVE = `document.querySelector('.profile-soul .panel-action')`

test('classic: SOUL.md is edited in the profile page and saved to the file', async () => {
  const w = await World.create([{ text: 'unused' }])
  world = w
  const soul = join(w.home, 'SOUL.md')
  writeFileSync(soul, 'You are terse.\n')
  const window = await w.launch({ prefs: { 'hermes.desktop.agentShell.v1': 'false' } })
  const onDisk = (text: string, what: string) =>
    until(async () => (readFileSync(soul, 'utf8').includes(text) ? true : null), 15_000, what)
  await guard(w, window, 'soul', async () => {
    await window.waitFor(`!!document.querySelector('[data-composer-input]')`, 'the app')
    await window.eval('location.hash = "#/profiles"')
    await window.waitFor(`${EDITOR}?.innerText.includes('You are terse.')`, 'SOUL.md from disk in the editor')
    await window.waitFor(`${SAVE}.disabled`, 'Save waiting for an edit')

    await window.eval(`${EDITOR}.focus()`)
    await window.type('Always cite. ')
    await window.waitFor(`!${SAVE}.disabled`, 'Save enabled by the edit')
    const save = { key: 's', code: 'KeyS', windowsVirtualKeyCode: 83, modifiers: 2 }
    await window.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...save })
    await window.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...save })
    await onDisk('Always cite. You are terse.', 'the Mod+S save in SOUL.md')
    await window.waitFor(`${SAVE}.disabled`, 'Save waiting again after the save')

    // The caret stays where the first edit left it.
    await window.eval(`${EDITOR}.focus()`)
    await window.type('Be kind. ')
    await window.click('.profile-soul .panel-action')
    await onDisk('Always cite. Be kind. You are terse.', 'the button save in SOUL.md')

    await window.eval('location.hash = "#/"')
    await window.waitFor(`!document.querySelector('.profile-soul')`, 'the page left')
    await window.eval('location.hash = "#/profiles"')
    await window.waitFor(
      `${EDITOR}?.innerText.includes('Always cite. Be kind. You are terse.')`,
      'the saved text read back',
    )
  })
}, 120_000)
