/** A real Claude Code log, the connected server's index and preview, then a real turn in its copy. */

import { afterEach, expect, test } from 'bun:test'
import { mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard, sendPrompt } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const openImport = async (window: AppWindow, shell: string) => {
  await window.waitFor(`!!document.querySelector('[data-composer-input]')`, 'the composer')
  const keys = { key: 'k', code: 'KeyK', windowsVirtualKeyCode: 75, modifiers: 2 }
  await window.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...keys })
  await window.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...keys })
  await window.waitFor(`document.activeElement?.getAttribute('role') === 'combobox'`, 'the palette')
  const label = shell === 'portal' ? 'Import chat' : 'Import session'
  await window.type(label)
  await window.waitFor(
    `document.querySelector('[aria-selected="true"][role="option"]')?.innerText.startsWith('${label}')`,
    label,
  )
  await window.press('Enter')
  await window.waitFor(
    `document.querySelectorAll('.session-import-row').length === 2`,
    'the two logs on this computer',
  )
}

for (const shell of ['classic', 'portal'] as const) {
  test(`${shell}: import a coding conversation, recover a moved log and resume the same copy`, async () => {
    const w = await World.create([{ text: 'New Hermes answer.' }])
    world = w
    const env = { CLAUDE_CONFIG_DIR: join(w.dir, 'claude'), CODEX_HOME: join(w.dir, 'codex') }
    const project = join(env.CLAUDE_CONFIG_DIR, 'projects', 'a')
    const day = join(env.CODEX_HOME, 'sessions', 'day')
    mkdirSync(project, { recursive: true })
    mkdirSync(day, { recursive: true })
    const path = join(project, 'one.jsonl')
    const original = [
      { type: 'user', sessionId: 'one', cwd: w.dir, message: { role: 'user', content: 'Where was I?' } },
      {
        type: 'assistant',
        message: { role: 'assistant', content: 'At the bridge. [Read notes](./notes.md)' },
      },
      { type: 'user', message: { role: 'user', content: [{ type: 'tool_result', content: 'not public' }] } },
    ]
      .map(row => JSON.stringify(row))
      .join('\n')
    writeFileSync(path, original)
    writeFileSync(
      join(day, 'rollout-two.jsonl'),
      JSON.stringify({
        type: 'response_item',
        payload: { type: 'message', role: 'user', content: 'Second log' },
      }),
    )
    const prefs = shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {}
    const first = await w.launch({ prefs, env })
    let route = ''
    await guard(w, first, `import-${shell}`, async () => {
      await openImport(first, shell)
      await first.click('.session-import-filter .segmented button:nth-child(2)')
      await first.waitFor(`document.querySelectorAll('.session-import-row').length === 1`, 'Claude Code only')
      await first.eval(`document.querySelector('.session-import-filter input').focus()`)
      await first.type('unmatched')
      await first.waitFor(`document.body.innerText.includes('No matching conversations')`, 'empty results')
      await first.eval(`document.querySelector('.session-import-filter input').select()`)
      await first.type('where')
      await first.waitFor(
        `document.querySelector('.session-import-row')?.innerText.includes('Where was I?')`,
        'matched by title',
      )
      const moved = join(project, 'two.jsonl')
      renameSync(path, moved)
      await first.click('.session-import-row')
      await first.waitFor(`!!document.querySelector('.session-import-history [role="alert"]')`, 'missing log')
      await first.click('.overlay-tool[aria-label="Refresh"]')
      await first.waitFor(
        `!document.querySelector('.session-import-preview footer') && !!document.querySelector('.session-import-row')`,
        'recovered after refresh',
      )
      await first.click('.session-import-row')
      await first.waitFor(
        `document.querySelector('.session-import-history')?.innerText.includes('At the bridge.')`,
        'the original messages',
      )
      expect(await first.eval<boolean>(`!!document.querySelector('.session-import-history a')`)).toBe(false)
      await first.click('.session-import-preview footer button')
      await first.waitFor(
        `document.querySelector('.thread-scroll')?.innerText.includes('At the bridge.')`,
        'the imported conversation',
      )
      route = await first.eval<string>('location.hash')
      await sendPrompt(first, shell, 'Continue our walk')
      await first.waitFor(`document.body.innerText.includes('New Hermes answer.')`, 'reply in copy')
      await first.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'turn committed')
      const requests = JSON.stringify(w.requests())
      expect(requests).toContain('At the bridge.')
      expect(requests).toContain('Where was I?')
      expect(requests).not.toContain('not public')
      expect(readFileSync(moved, 'utf8')).toBe(original)
    })
    const second = await w.launch({ prefs, env })
    await guard(w, second, `reopen-import-${shell}`, async () => {
      await openImport(second, shell)
      await second.eval(
        `[...document.querySelectorAll('.session-import-row')].find(row => row.innerText.includes('Where was I?')).click()`,
      )
      await second.waitFor(
        `document.querySelector('.session-import-preview footer button')?.innerText.includes('Open in Hermes')`,
        'open the existing copy',
      )
      await second.click('.session-import-preview footer button')
      await second.waitFor(
        `document.querySelector('.thread-scroll')?.innerText.includes('New Hermes answer.')`,
        'continuation preserved',
      )
      expect(await second.eval<string>('location.hash')).toBe(route)
    })
  }, 120_000)
}
