/**
 * The composer's completion lists and the chat-list search, in the real app against the real
 * backend, both shells: `/` opens the command list, a picked server command runs through
 * `commands.run` and its output shows in the chat; `@` opens the reference list, a picked file
 * from the agent's folder becomes a chip and the model is sent `@file:<path>` in its place; the
 * chat-list search finds a chat older than the first page of the list and opens it.
 */

import { Database } from 'bun:sqlite'
import { afterEach, expect, test } from 'bun:test'
import { spawn } from 'node:child_process'
import { appendFileSync, mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { HERMES, until, World, type AppWindow } from './world'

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

/** Chats stored before the app starts, `prompts` in order, four `hermes chat -q` at a time. */
const seedMany = async (w: World, prompts: readonly string[]): Promise<void> => {
  const one = (prompt: string): Promise<void> =>
    new Promise((resolve, reject) => {
      const child = spawn(HERMES, ['chat', '-Q', '-q', prompt], {
        env: { ...process.env, HERMES_HOME: w.home, TZ: 'UTC' },
        cwd: w.home,
        stdio: 'ignore',
      })
      child.once('error', reject)
      child.once('exit', code => (code === 0 ? resolve() : reject(new Error(`seed ${prompt}: exit ${code}`))))
    })
  const waiting = [...prompts]
  const worker = async (): Promise<void> => {
    const next = waiting.shift()
    if (next === undefined) return
    await one(next)
    await worker()
  }
  await Promise.all([worker(), worker(), worker(), worker()])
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

/** One more than `sessions.list` reads in its first page (`ListSessions.limit`). */
const PAGE = 50

for (const shell of SHELLS) {
  test(`${shell}: search finds a chat older than the first page and opens it`, async () => {
    const w = await World.create(Array.from({ length: PAGE + 2 }, (_, i) => ({ text: `Answer ${i}.` })))
    world = w
    // 49 message hits and two title-only matches put the page break between the titles.
    w.seed('Plan the zebra migration')
    w.seed('A first draft')
    w.seed('A second draft')
    const db = new Database(join(w.home, 'state.db'))
    let oldId: string
    try {
      db.run("UPDATE sessions SET title = 'Filler draft ' || rowid WHERE rowid > 1")
      const old = db.query<{ id: string }, []>('SELECT id FROM sessions WHERE rowid = 1').get()
      if (!old) throw new Error('missing seeded chat')
      oldId = old.id
    } finally {
      db.close()
    }
    await seedMany(
      w,
      Array.from({ length: PAGE - 1 }, (_, i) => `Filler chat number ${i}`),
    )
    const window = await w.launch({ prefs: prefs(shell) })
    await guard(w, window, `search-${shell}`, async () => {
      await window.waitFor(`document.body.innerText.includes('Filler chat number')`, 'the chat list')
      expect(await window.eval<boolean>(`document.body.innerText.includes('Plan the zebra migration')`)).toBe(
        false,
      )
      if (shell === 'portal') await window.click('[aria-label="Search chats"]')
      const field = shell === 'portal' ? '.portal-chat-search input' : '.classic-search input'
      await window.waitFor(`!!document.querySelector(${JSON.stringify(field)})`, 'the search field')
      await window.eval(`document.querySelector(${JSON.stringify(field)}).focus()`)
      await window.type('Filler')
      const titles = `[...document.querySelectorAll('.portal-chat-row-main, .classic-session-title')].map(b => b.innerText.trim()).filter(t => t.startsWith('Filler'))`
      await window.waitFor(`!!document.querySelector('.session-search-more')`, 'a second search page', 8000)
      expect(await window.eval<number>(`${titles}.length`)).toBe(PAGE)
      await window.click('.session-search-more')
      await window.waitFor(`${titles}.length === ${PAGE + 1}`, 'both title hits')
      expect(await window.eval<number>(`new Set(${titles}).size`)).toBe(PAGE + 1)
      await window.eval(`document.querySelector(${JSON.stringify(field)}).select()`)
      await window.type(oldId)
      const oldRow = `[...document.querySelectorAll('button')].find(b => b.innerText.trim() === 'Plan the zebra migration')`
      await window.waitFor(
        `(${oldRow})?.title === ${JSON.stringify(oldId)}`,
        'a pasted ID outside the first page',
      )
      await window.eval(`document.querySelector(${JSON.stringify(field)}).select()`)
      await window.type('zebra')
      await window.waitFor(`(${oldRow})?.title.includes('zebra')`, 'the old chat found by sessions.query')
      await window.eval(`(${oldRow}).click()`)
      await window.waitFor(
        `[...document.querySelectorAll('.prompt-row')].some(e => e.innerText.includes('Plan the zebra migration'))`,
        'the old chat open',
      )
    })
  }, 300_000)
}
