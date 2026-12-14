/**
 * Inline and native mode (main's `HERMES_TUI_INLINE` / `HERMES_TUI_NATIVE`) against the real
 * backend: the UI draws in the normal screen, finished rows go to the terminal's own scrollback
 * once each (a redraw never prints a row twice), the composer and status rule stay at the bottom,
 * native mode shows no intro and clears its frame at exit.
 */

import { afterEach, describe, expect, test } from 'bun:test'
import { launchFor } from '../../judge/targets'
import { Pty } from '../../judge/terminal'
import { makeWorld, type World } from '../../judge/world'

const worlds: World[] = []
const ptys: Pty[] = []

afterEach(async () => {
  for (const pty of ptys.splice(0)) await pty.stop()
  for (const world of worlds.splice(0)) await world.close()
})

async function waitFor(check: () => Promise<boolean>, what: string, timeout = 20_000): Promise<void> {
  const deadline = Date.now() + timeout
  while (!(await check())) {
    if (Date.now() > deadline) throw new Error(`timed out waiting for ${what}`)
    await Bun.sleep(50)
  }
}

const has = (pty: Pty, text: string) => async () => (await pty.everything()).lines.join('\n').includes(text)
const count = (lines: readonly string[], text: string): number =>
  lines.filter(line => line.includes(text)).length

async function send(pty: Pty, text: string): Promise<void> {
  for (const char of `${text}\r`) {
    pty.write(char)
    await Bun.sleep(5)
  }
}

const REPLY = (n: number): string =>
  Array.from({ length: 8 }, (_, i) => `Reply ${n} line ${i + 1} with enough words to read.`).join('\n\n')

describe('inline mode', () => {
  test('rows scroll into the terminal scrollback once each; the composer stays at the bottom', async () => {
    const world = await makeWorld(
      'it-inline',
      [1, 2, 3].map(n => ({ text: REPLY(n), chunk_delay: 0.01 })),
      '',
    )
    worlds.push(world)
    const pty = new Pty(launchFor('old', world, [], [80, 24], { HERMES_TUI_INLINE: '1' }))
    ptys.push(pty)
    await waitFor(has(pty, '/help for commands'), 'the intro')
    for (const n of [1, 2, 3]) {
      await send(pty, `question number ${n}`)
      await waitFor(has(pty, `Reply ${n} line 8 with`), `reply ${n}`)
    }
    await waitFor(async () => (await pty.screen()).text.some(row => row.includes('─ ready')), 'idle')
    const { lines, alternate } = await pty.everything()
    expect(alternate).toBe(false)
    expect(lines.length).toBeGreaterThan(24) // the conversation went past the screen into scrollback
    for (const n of [1, 2, 3]) {
      expect(count(lines, `❯ question number ${n}`)).toBe(1)
      expect(count(lines, `Reply ${n} line 1 with`)).toBe(1)
      expect(count(lines, `Reply ${n} line 8 with`)).toBe(1)
    }
    expect(count(lines, 'Hermes Agent')).toBe(1) // the intro printed once
    const screen = (await pty.screen()).text
    const rule = screen.findIndex(row => row.includes('─ ready'))
    expect(rule).toBeGreaterThan(screen.length - 6)
    expect(screen[rule + 1]?.trimStart().startsWith('❯')).toBe(true)
  }, 90_000)

  test('native mode: no intro, and the frame is cleared at exit', async () => {
    const world = await makeWorld('it-native', [{ text: 'Native answer.' }], '')
    worlds.push(world)
    const pty = new Pty(launchFor('old', world, [], [80, 24], { HERMES_TUI_NATIVE: '1' }))
    ptys.push(pty)
    await waitFor(async () => (await pty.screen()).text.some(row => row.includes('─ ready')), 'ready')
    await send(pty, 'hello native')
    await waitFor(has(pty, 'Native answer.'), 'the reply')
    const { lines, alternate } = await pty.everything()
    expect(alternate).toBe(false)
    expect(count(lines, 'Hermes Agent')).toBe(0)
    expect(count(lines, '❯ hello native')).toBe(1)
    await send(pty, '/quit')
    await waitFor(async () => pty.exitCode !== null, 'exit')
    expect((await pty.screen()).text.every(row => row.trim() === '')).toBe(true)
  }, 60_000)
})
