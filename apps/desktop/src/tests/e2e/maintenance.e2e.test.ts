/** Maintenance is profile-scoped and public sharing requires explicit confirmation. */
import { expect, test } from 'bun:test'
import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { World, type AppWindow } from './world'

const press = async (window: AppWindow, label: string): Promise<void> => {
  const button = `[...document.querySelectorAll('button')].find(button => button.innerText.trim() === ${JSON.stringify(label)} && !button.disabled)`
  await window.waitFor(`!!${button}`, label)
  await window.eval(`${button}.click()`)
}

for (const shell of ['classic', 'portal'] as const) {
  const prefs = { 'hermes.desktop.agentShell.v1': String(shell === 'portal') }
  test(`${shell}: maintenance backs up the profile, pauses curation and resets selected files`, async () => {
    const world = await World.create([{ text: 'unused' }])
    try {
      const notes = join(world.home, 'memories/MEMORY.md')
      const user = join(world.home, 'memories/USER.md')
      const state = join(world.home, 'skills/.curator_state')
      mkdirSync(join(world.home, 'memories'), { recursive: true })
      writeFileSync(notes, 'fixture')
      writeFileSync(user, 'retained')
      const window = await world.launch({ prefs, env: { HOME: world.dir } })
      await window.eval("location.hash='#/command-center?section=maintenance'")
      await window.waitFor(
        "!!document.querySelector('.s-op-run[data-action=backup]')",
        'maintenance controls',
      )
      await window.click('.s-op-run[data-action=backup]')
      await window.waitFor(
        "document.querySelector('.s-operation-result')?.innerText.includes('.zip')",
        'backup location',
      )
      expect(readdirSync(join(world.home, 'backups')).filter(name => name.endsWith('.zip'))).toHaveLength(1)

      const cancel = async (): Promise<void> => {
        await window.waitFor("!!document.querySelector('.app-dialog-footer')", 'the confirmation prompt')
        await window.click('.app-dialog-footer button:first-child')
        await window.waitFor("!document.querySelector('.app-dialog-footer')", 'the prompt closed')
      }
      await window.click('.s-op-run[data-action=debug_share]')
      await cancel()
      expect(existsSync(join(world.home, 'pastes/pending.json'))).toBe(false)

      await press(window, 'Pause')
      await window.waitFor(
        "[...document.querySelectorAll('.s-pill')].some(pill => pill.innerText.trim() === 'Paused')",
        'curator paused',
      )
      expect(JSON.parse(readFileSync(state, 'utf8')).paused).toBe(true)
      await press(window, 'Resume')
      await window.waitFor(
        "[...document.querySelectorAll('.s-pill')].some(pill => pill.innerText.trim() === 'Active')",
        'curator resumed',
      )
      expect(JSON.parse(readFileSync(state, 'utf8')).paused).toBe(false)

      await press(window, 'Reset memory')
      await cancel()
      expect(readFileSync(notes, 'utf8')).toBe('fixture')
      await press(window, 'Reset memory')
      await window.waitFor(
        "!!document.querySelector('.app-dialog-button[data-variant=danger]')",
        'reset confirmation',
      )
      await window.click('.app-dialog-button[data-variant=danger]')
      await window.waitFor("!document.querySelector('.app-dialog-footer')", 'memory reset')
      expect(existsSync(notes)).toBe(false)
      expect(readFileSync(user, 'utf8')).toBe('retained')
      window.close()
    } finally {
      world.close()
    }
  }, 120_000)
}
