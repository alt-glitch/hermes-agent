/**
 * The real UI (the built bundle, under Node) in a pseudo-terminal against the real backend
 * (`python -m hermes.rpc --stdio` from this tree) with `tests/e2e/fake_provider.py` as the model:
 * a tool turn, a clarifying question answered from the keyboard, an interrupt, a resumed session,
 * a resize mid-stream, `/new` and deleting a stored session. What is asserted is what a user sees
 * on the screen.
 */

import { afterEach, describe, expect, test } from 'bun:test'
import { join } from 'node:path'
import { launchFor } from '../../judge/targets'
import { Pty } from '../../judge/terminal'
import { makeWorld, type World } from '../../judge/world'

const READY = '· /help for commands'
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
  test('a tool turn: the prompt once, the tool row, the reply once', async () => {
    const { pty } = await start('tool', [
      { tool_calls: [{ name: 'terminal', arguments: { command: 'echo hello-from-tool' } }] },
      { text: 'The tool printed **hello-from-tool**.' },
    ])
    await waitFor(pty, READY)
    await type(pty, 'Run echo for me\r')
    const text = await waitFor(pty, 'The tool printed hello-from-tool.')
    expect(text.split('❯ Run echo for me').length - 1).toBe(1)
    expect(text).toContain('Terminal("echo hello-from-tool")')
    expect(text.split('The tool printed').length - 1).toBe(1)
    await waitFor(pty, '─ ready │')
  }, 60_000)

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
    ])
    await waitFor(pty, READY)
    await type(pty, 'long one\r')
    await waitFor(pty, 'A long')
    pty.write('\x03')
    await waitFor(pty, '[interrupted]')
    await type(pty, 'again\r')
    const text = await waitFor(pty, /┊ {2}done/)
    expect(text).not.toContain('interrupted early')
  }, 60_000)

  test('--continue brings the last conversation back', async () => {
    const { world, pty } = await start('resume', [{ text: 'Remember the word: tangerine.' }])
    await waitFor(pty, READY)
    await type(pty, 'remember a word\r')
    await waitFor(pty, 'tangerine')
    await waitFor(pty, '─ ready │')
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

  test('/new asks first; the ended session is deleted from the switcher with d, d', async () => {
    const { pty } = await start('new-delete', [{ text: 'First answer.' }])
    await waitFor(pty, READY)
    await type(pty, 'hello\r')
    await waitFor(pty, '─ ready │')
    await waitFor(pty, 'First answer.')
    // The initial ready row can still be on screen immediately after Enter.
    // An answer can also be visible before the final turn event clears the busy state.
    await waitFor(pty, '─ ready │')
    await type(pty, '/new\r')
    await waitFor(pty, 'Start a new session?')
    pty.write('n')
    await Bun.sleep(300)
    let text = await screenText(pty)
    expect(text).not.toContain('Start a new session?')
    expect(text).toContain('First answer.')
    await type(pty, '/new\r')
    await waitFor(pty, '▸ No, keep going')
    pty.write('\x1b[B')
    await Bun.sleep(100)
    pty.write('\r')
    text = await waitFor(pty, 'new session started')
    expect(text).not.toContain('First answer.')
    pty.write('\x18') // Ctrl+X: the session switcher
    text = await waitFor(pty, '1 resumable')
    expect(text).toMatch(/today +2 msgs +\S/)
    pty.write('\x1b[B')
    await waitFor(pty, 'd delete')
    // An armed delete is taken back by any other key, which does nothing else.
    pty.write('d')
    await waitFor(pty, 'press d again to delete')
    pty.write('x')
    await Bun.sleep(300)
    text = await screenText(pty)
    expect(text).not.toContain('press d again')
    expect(text).toContain('1 resumable')
    pty.write('d')
    await waitFor(pty, 'press d again to delete')
    pty.write('d')
    await waitFor(pty, '0 resumable')
    // Read again from the store: the session is gone.
    pty.write('\x1b')
    await Bun.sleep(400)
    pty.write('\x18')
    await waitFor(pty, '0 resumable')
  }, 60_000)
})
