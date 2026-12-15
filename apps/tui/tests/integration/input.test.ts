/**
 * Busy input against the real backend (`python -m hermes.rpc --stdio` from this tree), the terminal
 * UI (`hermes-terminal.js`) in a pseudo-terminal, `tests/e2e/fake_provider.py` as the model (its `delay`
 * holds a reply back so the turn stays busy): queued messages and editing one, `!cmd`, and the
 * pending-input journal brought back after a crash and resent with Alt+K.
 */

import { afterEach, describe, expect, test } from 'bun:test'
import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { launchFor } from '../../judge/targets'
import { Pty } from '../../judge/terminal'
import { makeWorld, type World } from '../../judge/world'

const READY = '● '
const worlds: World[] = []
const ptys: Pty[] = []

afterEach(async () => {
  for (const pty of ptys.splice(0)) await pty.stop()
  for (const world of worlds.splice(0)) await world.close()
})

function launch(world: World, args: string[] = [], env: Record<string, string> = {}): Pty {
  const spec = launchFor('new', world, args, [100, 30])
  const pty = new Pty({
    ...spec,
    env: { ...spec.env, HERMES_TUI_ACTIVE_SESSION_FILE: join(world.root, 'active.json'), ...env },
  })
  ptys.push(pty)
  return pty
}

async function screenText(pty: Pty): Promise<string> {
  return (await pty.screen()).text.join('\n')
}

async function waitFor(pty: Pty, wanted: string | RegExp, timeout = 25_000): Promise<string> {
  const deadline = Date.now() + timeout
  for (;;) {
    const text = await screenText(pty)
    if (typeof wanted === 'string' ? text.includes(wanted) : wanted.test(text)) return text
    if (Date.now() > deadline) throw new Error(`timed out waiting for ${String(wanted)}:\n${text}`)
    await Bun.sleep(50)
  }
}

async function type(pty: Pty, text: string): Promise<void> {
  for (const char of text) {
    pty.write(char)
    await Bun.sleep(15)
  }
}

describe('busy input against the real backend', () => {
  test('messages typed during a turn wait queued; Up takes the newest back to edit; they run in order', async () => {
    // main Ink: Up on an empty composer edits the newest queued message (useInputHandlers cycleQueue), Enter sends
    // it back to its place; nothing queued is in the transcript until it runs.
    const world = await makeWorld(
      'it-queue',
      [{ text: 'First answer.', delay: 5 }, { text: 'Second answer.' }, { text: 'Third answer.' }],
      'display:\n  busy_input_mode: queue\n',
    )
    worlds.push(world)
    const pty = launch(world)
    await waitFor(pty, READY)
    await type(pty, 'first\r')
    await waitFor(pty, 'ctrl+c to interrupt')
    await type(pty, 'second\r')
    await type(pty, 'third\r')
    // The strip: `queued` heads the first row, the rest line up under it.
    let text = await waitFor(pty, /queued second *\n +third *\n/)
    expect(text).not.toContain('❯ second')
    pty.write('\x1b[A')
    await waitFor(pty, /❯ third/)
    await type(pty, ' edited\r')
    await waitFor(pty, /queued second *\n +third edited *\n/)
    text = await waitFor(pty, 'Third answer.')
    const order = [
      '❯ first',
      'First answer.',
      '❯ second',
      'Second answer.',
      '❯ third edited',
      'Third answer.',
    ]
    const at = order.map(needle => text.indexOf(needle))
    expect(at.every(i => i >= 0)).toBe(true)
    expect(at).toEqual(at.toSorted((a, b) => a - b))
    expect(text).not.toContain('queued second')
  }, 90_000)

  test('!cmd runs in the session directory and prints its output', async () => {
    const world = await makeWorld('it-shell', [], '')
    worlds.push(world)
    writeFileSync(join(world.work, 'marker.txt'), 'here')
    const pty = launch(world)
    await waitFor(pty, READY)
    await type(pty, '!ls\r')
    const text = await waitFor(pty, 'marker.txt')
    expect(text).toContain('❯ !ls')
  }, 60_000)

  test('an input a crash left in the journal comes back unconfirmed; Alt+K sends it once', async () => {
    const world = await makeWorld('it-journal', [{ text: 'Remembered.' }, { text: 'Picked up.' }], '')
    worlds.push(world)
    let pty = launch(world)
    await waitFor(pty, READY)
    await type(pty, 'remember\r')
    await waitFor(pty, 'Remembered.')
    await waitFor(pty, /✓ [0-9.]+s/)
    await pty.stop()
    ptys.pop()
    const session = (
      JSON.parse(readFileSync(join(world.root, 'active.json'), 'utf8')) as { session_id: string }
    ).session_id
    // What a process that died after clearing the composer, before the receipt, leaves behind.
    const dir = join(world.home, 'tui-pending-inputs')
    mkdirSync(dir, { recursive: true, mode: 0o700 })
    const request = crypto.randomUUID()
    writeFileSync(
      join(dir, `${request}.json`),
      JSON.stringify({
        submissionId: request,
        destination: { sid: session, storedSid: session, profileHome: world.home },
        display: 'left behind',
        text: 'left behind',
        createdAt: Date.now(),
        attempted: true,
      }),
      { mode: 0o600 },
    )
    pty = launch(world, ['--continue'])
    await waitFor(pty, '[unconfirmed · Alt+K retry] left behind')
    // Alt+K: Esc and the key in one write, as a terminal sends it.
    pty.write('\x1bk')
    const text = await waitFor(pty, 'Picked up.')
    expect(text.split('❯ left behind').length - 1).toBe(1)
    await waitFor(pty, /✓ [0-9.]+s/)
    expect(await screenText(pty)).not.toContain('unconfirmed')
    expect(existsSync(dir) ? readdirSync(dir).filter(name => name.endsWith('.json')) : []).toEqual([])
  }, 90_000)
})
