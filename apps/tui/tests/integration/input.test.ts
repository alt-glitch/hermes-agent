/**
 * Busy input against the real backend (`python -m hermes.rpc --stdio` from this tree), the built
 * UI in a pseudo-terminal, `tests/e2e/fake_provider.py` as the model (its `delay` holds a reply
 * back so the turn stays busy): the queued strip, an edit that keeps its place, `!cmd`, and the
 * pending-input journal brought back after a crash and resent with Alt+K.
 */

import { afterEach, describe, expect, test } from 'bun:test'
import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { launchFor } from '../../judge/targets'
import { Pty } from '../../judge/terminal'
import { makeWorld, REPO, type World } from '../../judge/world'

const READY = '· /help for commands'
const worlds: World[] = []
const ptys: Pty[] = []

afterEach(async () => {
  for (const pty of ptys.splice(0)) await pty.stop()
  for (const world of worlds.splice(0)) await world.close()
})

function launch(world: World, args: string[] = [], env: Record<string, string> = {}): Pty {
  const spec = launchFor('old', world, args, [100, 30])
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
  test('messages typed during a turn wait in the strip; an edit keeps its place; they run in order', async () => {
    const world = await makeWorld(
      'it-queue',
      [{ text: 'First answer.', delay: 5 }, { text: 'Second answer.' }, { text: 'Third answer.' }],
      '',
    )
    worlds.push(world)
    const pty = launch(world)
    await waitFor(pty, READY)
    await type(pty, 'first\r')
    await waitFor(pty, 'Ctrl+C to interrupt')
    await type(pty, 'second\r')
    await type(pty, 'third\r')
    let text = await waitFor(pty, 'queued (2)')
    expect(text).toContain('  1. second')
    expect(text).toContain('  2. third')
    // Queued inputs are not in the transcript until they run.
    expect(text).not.toContain('❯ second')
    pty.write('\x1b[A')
    await waitFor(pty, 'queued (2) · editing 1 · Ctrl+X delete · Esc cancel')
    await type(pty, ' edited\r')
    text = await waitFor(pty, /1\. second edited[\s\S]*2\. third/)
    text = await waitFor(pty, 'Third answer.')
    const order = [
      '❯ first',
      'First answer.',
      '❯ second edited',
      'Second answer.',
      '❯ third',
      'Third answer.',
    ]
    const at = order.map(needle => text.indexOf(needle))
    expect(at.every(i => i >= 0)).toBe(true)
    expect(at).toEqual(at.toSorted((a, b) => a - b))
    expect(text).not.toContain('queued (')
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

  test('Ctrl+G hands the draft to $EDITOR; what it saves is sent and the screen comes back', async () => {
    // This assertion includes the top of a 30-row screen. Keep the optional low-disk
    // notice deterministic here, then exercise the same edit with the notice below.
    const world = await makeWorld(
      'it-editor',
      [{ text: 'Edited reply.' }],
      'sessions:\n  auto_prune: false\n',
    )
    worlds.push(world)
    // An editor that appends a line to the draft it was given.
    const editor = join(world.root, 'editor.sh')
    writeFileSync(editor, '#!/bin/sh\nprintf "%s from the editor" "$(cat "$1")" > "$1"\n', { mode: 0o755 })
    const pty = launch(world, [], { EDITOR: editor })
    await waitFor(pty, READY)
    await type(pty, 'typed')
    pty.write('\x07')
    const text = await waitFor(pty, 'Edited reply.')
    expect(text).toContain('❯ typed from the editor')
    expect(text).toContain('Hermes Agent')
  }, 60_000)

  test('low disk on a small screen leaves the editor and explicit snooze usable', async () => {
    const world = await makeWorld('it-editor-low', [{ text: 'Edited reply.' }], '')
    worlds.push(world)
    const editor = join(world.root, 'editor.sh')
    writeFileSync(editor, '#!/bin/sh\nprintf "%s from the editor" "$(cat "$1")" > "$1"\n', { mode: 0o755 })
    // Only the free space is simulated. Exercise the real offer, slash handler and durable choice.
    const script = [
      'import runpy',
      'from hermes.store import prune_advisor',
      'prune_advisor.disk = lambda home: prune_advisor.Disk(0, 2**30, 100 * 2**30)',
      'runpy.run_module("hermes.rpc", run_name="__main__")',
    ].join('\n')
    const pty = launch(world, [], {
      EDITOR: editor,
      HERMES_TUI_BACKEND: JSON.stringify([join(REPO, '.venv/bin/python'), '-c', script, '--stdio']),
    })
    pty.resize(74, 16)
    await waitFor(pty, '/autoprune on|off|later')
    await type(pty, 'typed')
    pty.write('\x07')
    const text = await waitFor(pty, 'Edited reply.')
    expect(text).toContain('❯ typed from the editor')
    expect(text).toContain('/autoprune on|off|later')
    await waitFor(pty, '─ ready │')
    await type(pty, '/autoprune later\r')
    await waitFor(pty, 'again in a week')
    await waitFor(pty, /^(?![\s\S]*\/autoprune on\|off\|later)/)
  }, 60_000)

  test('an input a crash left in the journal comes back unconfirmed; Alt+K sends it once', async () => {
    const world = await makeWorld('it-journal', [{ text: 'Remembered.' }, { text: 'Picked up.' }], '')
    worlds.push(world)
    let pty = launch(world)
    await waitFor(pty, READY)
    await type(pty, 'remember\r')
    await waitFor(pty, 'Remembered.')
    await waitFor(pty, '─ ready │')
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
    await waitFor(pty, '─ ready │')
    expect(await screenText(pty)).not.toContain('unconfirmed')
    expect(existsSync(dir) ? readdirSync(dir).filter(name => name.endsWith('.json')) : []).toEqual([])
  }, 90_000)
})
