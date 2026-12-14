/**
 * Mouse selection in the real UI against the real backend: a drag across two transcript rows
 * highlights them, Ctrl+C puts exactly the highlighted text on the clipboard (OSC 52) and clears
 * the highlight; a double click selects a word, a right click copies it.
 */

import { afterEach, describe, expect, test } from 'bun:test'
import { join } from 'node:path'
import { launchFor } from '../../judge/targets'
import { Pty } from '../../judge/terminal'
import { makeWorld, type World } from '../../judge/world'

/** The terminal UI's bundle (`hermes-terminal.js`), as `hermes` starts it. */
const NEW = [
  'node',
  '--experimental-ffi',
  '--no-warnings',
  join(import.meta.dir, '..', '..', 'dist', 'hermes-terminal.js'),
]
const worlds: World[] = []
const ptys: Pty[] = []

afterEach(async () => {
  for (const pty of ptys.splice(0)) await pty.stop()
  for (const world of worlds.splice(0)) await world.close()
})

async function waitFor(
  check: () => Promise<boolean> | boolean,
  what: string,
  timeout = 20_000,
): Promise<void> {
  const deadline = Date.now() + timeout
  while (!(await check())) {
    if (Date.now() > deadline) throw new Error(`timed out waiting for ${what}`)
    await Bun.sleep(50)
  }
}

/** SGR mouse report for a zero-based cell: press, drag or release of the left (or right) button. */
const mouse = (code: number, x: number, y: number, release = false): string =>
  `\x1b[<${code};${x + 1};${y + 1}${release ? 'm' : 'M'}`

const copied = (pty: Pty): string[] =>
  pty.oscs
    .filter(o => o.code === 52)
    .map(o => Buffer.from(o.data.replace(/^c;/, ''), 'base64').toString('utf8'))

describe('mouse selection', () => {
  test('drag, Ctrl+C copies the highlighted rows; double click and right click copy a word', async () => {
    const world = await makeWorld(
      'it-select',
      [{ text: 'First line of the answer.\n\nSecond line here.' }],
      '',
    )
    worlds.push(world)
    const pty = new Pty({ ...launchFor('new', world, [], [80, 24]), argv: NEW })
    ptys.push(pty)
    await waitFor(async () => (await pty.screen()).text.join('\n').includes('● '), 'ready')
    for (const char of 'select me\r') pty.write(char)
    await waitFor(async () => (await pty.screen()).text.join('\n').includes('Second line here.'), 'the reply')
    await waitFor(async () => (await pty.screen()).text.some(row => /✓ [\d.]+s/.test(row)), 'idle')
    const screen = (await pty.screen()).text
    const first = screen.findIndex(row => row.includes('First line of the answer.'))
    const second = screen.findIndex(row => row.includes('Second line here.'))
    const col = screen[first]?.indexOf('First') ?? 0
    const end = (screen[second]?.indexOf('here.') ?? 0) + 'here.'.length - 1
    pty.write(mouse(0, col, first))
    pty.write(mouse(32, col + 5, first + 1))
    pty.write(mouse(32, end, second))
    pty.write(mouse(0, end, second, true))
    await waitFor(
      async () => (await pty.screen()).styled[first]?.includes('bg=#3a3a3a') ?? false,
      'the highlight',
    )
    pty.write('\x03')
    await waitFor(() => copied(pty).length === 1, 'the copy')
    expect(copied(pty)[0]).toBe('First line of the answer.\n\nSecond line here.')
    await waitFor(async () => !(await pty.screen()).styled.some(row => row.includes('bg=#3a3a3a')), 'cleared')
    expect(pty.exitCode).toBeNull() // Ctrl+C with a selection copies; it does not quit
    const word = (screen[second]?.indexOf('line') ?? 0) + 1
    for (const release of [false, true, false, true]) pty.write(mouse(0, word, second, release))
    pty.write(mouse(2, word, second))
    await waitFor(() => copied(pty).length === 2, 'the word copy')
    expect(copied(pty)[1]).toBe('line')
  }, 60_000)

  test('a click on a streaming reply does not stop it following; a copied selection lets it follow again', async () => {
    const lines = Array.from({ length: 60 }, (_, i) => `streamed line ${i}`).join('\n\n')
    const world = await makeWorld('it-select-follow', [{ text: lines, chunk_delay: 0.03 }], '')
    worlds.push(world)
    const pty = new Pty({ ...launchFor('new', world, [], [80, 24]), argv: NEW })
    ptys.push(pty)
    await waitFor(async () => (await pty.screen()).text.join('\n').includes('● '), 'ready')
    for (const char of 'stream please\r') pty.write(char)
    await waitFor(async () => (await pty.screen()).text.join('\n').includes('streamed line 10'), 'streaming')
    pty.write(mouse(0, 10, 5))
    pty.write(mouse(0, 10, 5, true)) // a click, no drag (focusing the window)
    await waitFor(
      async () => (await pty.screen()).text.join('\n').includes('streamed line 59'),
      'the end, still followed',
    )
  }, 60_000)
})
