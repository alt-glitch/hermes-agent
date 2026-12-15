/**
 * The terminal UI (`hermes-terminal.js`) in a pseudo-terminal against the real backend
 * (`python -m hermes.rpc --stdio` from this tree) with `tests/e2e/fake_provider.py` as the model:
 * a clarifying question answered from the keyboard, an interrupt, a resumed session, a resize
 * mid-stream, `/new` while a reply streams. What is asserted is what a user sees on the screen.
 * (A tool turn, `/new` asking first and deleting from the switcher are in terminal.test.ts.)
 */

import { afterEach, describe, expect, test } from 'bun:test'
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

async function start(
  name: string,
  model: unknown[],
  args: string[] = [],
  size: [number, number] = [100, 30],
) {
  const world = await makeWorld(`it-${name}`, model, '')
  worlds.push(world)
  const pty = new Pty(launchFor('new', world, args, size))
  ptys.push(pty)
  return { world, pty }
}

async function screenText(pty: Pty): Promise<string> {
  return (await pty.screen()).text.join('\n')
}

async function waitFor(pty: Pty, wanted: string | RegExp, timeout = 20_000): Promise<string> {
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
    await Bun.sleep(5)
  }
}

describe('the terminal UI against the real backend', () => {
  test('a clarifying question answered with Down and Enter', async () => {
    const { world, pty } = await start('clarify', [
      {
        tool_calls: [
          {
            name: 'clarify',
            arguments: { questions: [{ question: 'Which colour?', choices: ['red', 'blue'] }] },
          },
        ],
      },
      { text: 'Blue it is.' },
    ])
    await waitFor(pty, READY)
    await type(pty, 'ask me\r')
    await waitFor(pty, 'Which colour?')
    pty.write('\x1b[B')
    await Bun.sleep(100)
    pty.write('\r')
    await waitFor(pty, 'Blue it is.')
    // The agent's requests carry tools; the backend's title request does not.
    const requests = (await Bun.file(join(world.root, 'requests.jsonl')).text())
      .split('\n')
      .filter(Boolean)
      .map(line => JSON.parse(line) as { body: { tools?: unknown[]; messages: unknown[] } })
      .filter(request => (request.body.tools ?? []).length > 0)
    expect(JSON.stringify(requests.at(-1)?.body.messages)).toContain('blue')
  }, 60_000)

  test('Ctrl+C while a reply streams stops it and the next turn runs', async () => {
    const { pty } = await start('interrupt', [
      { text: 'A long answer that streams slowly and is interrupted early.', chunk_delay: 1.0 },
      { text: 'The second go.' },
    ])
    await waitFor(pty, READY)
    await type(pty, 'long one\r')
    await waitFor(pty, 'A long')
    pty.write('\x03')
    await waitFor(pty, '■ stopped by you')
    await type(pty, 'again\r')
    const text = await waitFor(pty, 'The second go.')
    expect(text).not.toContain('interrupted early')
  }, 60_000)

  test('--continue brings the last conversation back', async () => {
    const { world, pty } = await start('resume', [{ text: 'Remember the word: tangerine.' }])
    await waitFor(pty, READY)
    await type(pty, 'remember a word\r')
    await waitFor(pty, 'tangerine')
    await waitFor(pty, /✓ [0-9.]+s/)
    await pty.stop()
    ptys.pop()
    const again = new Pty(launchFor('new', world, ['--continue'], [100, 30]))
    ptys.push(again)
    const text = await waitFor(again, 'Remember the word: tangerine.')
    expect(text).toContain('❯ remember a word')
  }, 60_000)

  test('a resize mid-stream reflows without losing or repeating text', async () => {
    const words = Array.from({ length: 40 }, (_, i) => `word${i}`).join(' ')
    const { pty } = await start('resize', [{ text: words, chunk_delay: 0.05 }])
    await waitFor(pty, READY)
    await type(pty, 'write\r')
    await waitFor(pty, 'word1 ')
    pty.resize(60, 24)
    const text = await waitFor(pty, 'word39')
    const shown = text
      .replace(/[┃│]/g, ' ')
      .split(/\s+/)
      .filter(w => /^word\d+$/.test(w))
    expect(shown).toEqual(Array.from({ length: 40 }, (_, i) => `word${i}`))
  }, 60_000)

  test('/new during streaming leaves the first session running instead of offering to end it', async () => {
    const { pty } = await start('new-busy', [
      { text: 'A long answer that streams slowly while we open a second session.', chunk_delay: 0.7 },
    ])
    await waitFor(pty, READY)
    await type(pty, 'hello\r')
    await waitFor(pty, 'A long')
    await type(pty, '/new\r')
    const text = await waitFor(pty, 'the previous one keeps running in the background')
    expect(text).not.toContain('Start a new session?')
    expect(text).not.toContain('A long answer')
  }, 60_000)
})
