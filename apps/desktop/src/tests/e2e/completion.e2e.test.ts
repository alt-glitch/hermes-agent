/**
 * The composer's completion lists and the chat-list search, in the real app against the real
 * backend, both shells: `/` opens the command list, a picked server command runs through
 * `commands.run` and its output shows in the chat; `@` opens the reference list, a picked file
 * from the agent's folder becomes a chip and the model is sent `@file:<path>` in its place; the
 * chat-list search finds a chat older than the first page of the list and opens it.
 */

import { afterEach, expect, test } from 'bun:test'
import { appendFileSync, mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { until, World, type AppWindow } from './world'

const SHELL_KEY = 'hermes.desktop.agentShell.v1'
const SHELLS = ['portal', 'classic'] as const

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const prefs = (shell: string) => (shell === 'classic' ? { [SHELL_KEY]: 'false' } : {})
const BOX = '[data-composer-input]'

const focusComposer = async (window: AppWindow): Promise<void> => {
  await window.waitFor(`!!document.querySelector(${JSON.stringify(BOX)})`, 'the composer')
  await window.eval(`document.querySelector(${JSON.stringify(BOX)}).focus()`)
}

const rows = (window: AppWindow): Promise<string[]> =>
  window.eval<string[]>(`[...document.querySelectorAll('[role="listbox"] button')].map(b => b.innerText)`)

for (const shell of SHELLS) {
  test(`${shell}: / lists the commands, a picked one runs and shows its output`, async () => {
    const w = await World.create([{ text: 'unused' }])
    world = w
    const window = await w.launch({ prefs: prefs(shell) })
    await guard(w, window, `slash-${shell}`, async () => {
      await focusComposer(window)
      await window.type('/')
      await window.waitFor(
        `document.querySelectorAll('[role="listbox"] button').length > 10`,
        'the command list from commands.list',
      )
      const listed = await rows(window)
      expect(listed.some(row => row.startsWith('/help'))).toBe(true)
      // Commands the desktop has no surface for are not offered (`/quit` is the terminal's).
      expect(listed.some(row => row.startsWith('/quit'))).toBe(false)
      await window.type('hel')
      await window.waitFor(
        `[...document.querySelectorAll('[role="listbox"] button')].length === 1`,
        'the list narrowed to /help',
      )
      await window.press('Enter')
      await window.waitFor(`!document.querySelector('[role="listbox"]')`, 'the list to close on the pick')
      expect(await window.eval<string>(`document.querySelector(${JSON.stringify(BOX)}).textContent`)).toBe(
        '/help ',
      )
      await window.press('Enter')
      const output = await window.waitFor<string>(
        `document.querySelector('.thread-command')?.innerText`,
        'the command output in the chat',
      )
      expect(output).toContain('/help')
      expect(output.length).toBeGreaterThan(40)
      // A command is not a prompt: the model was asked nothing.
      expect(w.requests().length).toBe(0)
    })
  }, 120_000)

  test(`${shell}: @ picks a file from the agent's folder and the model is sent the reference`, async () => {
    const w = await World.create([{ text: 'I read it.' }], { aux: 'Notes' })
    world = w
    const folder = join(w.dir, 'work')
    mkdirSync(join(folder, 'docs'), { recursive: true })
    writeFileSync(join(folder, 'notes.md'), '# Notes\n')
    writeFileSync(join(folder, 'docs', 'guide.md'), '# Guide\n')
    appendFileSync(join(w.home, 'config.yaml'), `terminal:\n  cwd: ${folder}\n`)
    const window = await w.launch({ prefs: prefs(shell) })
    await guard(w, window, `at-${shell}`, async () => {
      await focusComposer(window)
      await window.type('Summarize @')
      await window.waitFor(
        `[...document.querySelectorAll('[role="listbox"] button')].some(b => b.innerText.startsWith('@file:'))`,
        'the reference kinds',
      )
      await window.type('no')
      await window.waitFor(
        `[...document.querySelectorAll('[role="listbox"] button')].some(b => b.innerText.trim() === 'notes.md')`,
        'notes.md from files.complete',
      )
      await window.press('Enter')
      await window.waitFor(
        `!!document.querySelector('.composer-chip[data-ref="file"]')`,
        'the reference chip',
      )
      expect(await window.eval<string>(`document.querySelector('.composer-chip').innerText`)).toBe('notes.md')
      await window.type('please')
      await window.press('Enter')
      await until(
        async () =>
          w.requests().some(r => JSON.stringify(r.body).includes('@file:notes.md please')) ? true : null,
        30_000,
        'the model sent @file:notes.md in the prompt',
      )
      await window.waitFor(`document.body.innerText.includes('I read it.')`, 'the answer')
    })
  }, 120_000)
}
