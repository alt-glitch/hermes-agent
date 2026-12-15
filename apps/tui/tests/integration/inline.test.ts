/**
 * Inline and native mode (main's `HERMES_TUI_INLINE` / `HERMES_TUI_NATIVE`) in the terminal UI
 * against the real backend: the UI draws in the normal screen, finished messages go to the
 * terminal's own scrollback once each (a redraw never prints a row twice), the composer and status
 * line stay at the bottom, native mode clears the screen at exit.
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
/** Turns ended so far: each draws one `✓ 0.6s · …` row, printed into the scrollback once the turn settles. */
const ended = (pty: Pty, n: number) => async () =>
  (await pty.everything()).lines.filter(line => /^\s*✓ [0-9.]+s/.test(line)).length === n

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
    const pty = new Pty(launchFor('new', world, [], [80, 24], { HERMES_TUI_INLINE: '1' }))
    ptys.push(pty)
    await waitFor(has(pty, '● '), 'ready')
    for (const n of [1, 2, 3]) {
      await send(pty, `question number ${n}`)
      await waitFor(ended(pty, n), `turn ${n} to end`)
    }
    const { lines, alternate } = await pty.everything()
    expect(alternate).toBe(false)
    expect(lines.length).toBeGreaterThan(24) // the conversation went past the screen into scrollback
    for (const n of [1, 2, 3]) {
      expect(count(lines, `❯ question number ${n}`)).toBe(1)
      expect(count(lines, `Reply ${n} line 1 with`)).toBe(1)
      expect(count(lines, `Reply ${n} line 8 with`)).toBe(1)
    }
    // The frame is the composer and the status line at the bottom of the screen.
    const screen = (await pty.screen()).text
    expect(screen.at(-1)).toContain('● fake-model')
    expect(screen.at(-2)?.trimStart().startsWith('❯')).toBe(true)
  }, 90_000)

  test('native mode: no intro, and the frame is cleared at exit', async () => {
    const world = await makeWorld('it-native', [{ text: 'Native answer.' }], '')
    worlds.push(world)
    const pty = new Pty(launchFor('new', world, [], [80, 24], { HERMES_TUI_NATIVE: '1' }))
    ptys.push(pty)
    await waitFor(has(pty, '● '), 'ready')
    await send(pty, 'hello native')
    await waitFor(ended(pty, 1), 'the turn to end')
    const { lines, alternate } = await pty.everything()
    expect(alternate).toBe(false)
    expect(count(lines, 'Hermes Agent')).toBe(0)
    expect(count(lines, '❯ hello native')).toBe(1)
    await send(pty, '/quit')
    await waitFor(async () => pty.exitCode !== null, 'exit')
    expect((await pty.screen()).text.every(row => row.trim() === '')).toBe(true)
  }, 60_000)
})
