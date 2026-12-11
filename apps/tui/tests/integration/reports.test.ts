/**
 * What the real UI tells the terminal besides the screen, against the real backend with the fake
 * model: the tab and window titles (`✓`/`⏳` markers, the session's title, the model, the cwd), the
 * OSC 7501 program status through a turn, and the OSC 7577 resume record, signed with the pane's
 * token, naming the stored session and cleared when the user quits.
 */

import { afterEach, describe, expect, test } from 'bun:test'
import { createHash } from 'node:crypto'
import { launchFor } from '../../judge/targets'
import { Pty } from '../../judge/terminal'
import { makeWorld, type World } from '../../judge/world'

const READY = '· /help for commands'
const TOKEN = 'pane-token-for-the-integration-test'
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

const screenHas = (pty: Pty, text: string) => async () => (await pty.screen()).text.join('\n').includes(text)
const statusStates = (pty: Pty): string[] =>
  pty.oscs.filter(o => o.code === 7501).map(o => /state=(\w+)/.exec(o.data)?.[1] ?? '')

function decoded(data: string): { body: string; argv: string[]; mac: string } {
  const mac = /:mac=([0-9a-f]+)$/.exec(data)?.[1] ?? ''
  const body = data.slice(0, data.length - `:mac=${mac}`.length)
  const argv = (/argv=([^:]*)/.exec(body)?.[1] ?? '')
    .split(',')
    .filter(Boolean)
    .map(part => Buffer.from(part, 'base64').toString('utf8'))
  return { body, argv, mac }
}

describe('terminal reports', () => {
  test('titles and program status follow a turn', async () => {
    const world = await makeWorld('it-reports', [{ text: 'Slow reply here.', chunk_delay: 0.3 }], '')
    worlds.push(world)
    const pty = new Pty(launchFor('new', world, [], [100, 30]))
    ptys.push(pty)
    await waitFor(screenHas(pty, READY), 'ready')
    const shortCwd = `…${world.work.slice(-23)}`
    await waitFor(
      () => pty.oscs.some(o => o.code === 2 && o.data === `✓ fake-model · ${shortCwd}`),
      'the idle window title',
    )
    expect(pty.oscs.some(o => o.code === 1 && o.data === '✓')).toBe(true)
    await waitFor(() => statusStates(pty).includes('idle'), 'program status idle')
    for (const char of 'hello\r') pty.write(char)
    await waitFor(() => pty.oscs.some(o => o.code === 2 && o.data.startsWith('⏳ ')), 'the busy title')
    await waitFor(() => statusStates(pty).includes('working'), 'program status working')
    await waitFor(screenHas(pty, 'Slow reply here.'), 'the reply')
    await waitFor(() => statusStates(pty).at(-1) === 'done', 'program status done')
    await waitFor(
      () => pty.oscs.some(o => o.code === 2 && o.data === `✓ Fake title · fake-model · ${shortCwd}`),
      'the titled window title',
    )
    expect(statusStates(pty).every(s => ['idle', 'working', 'done'].includes(s))).toBe(true)
  }, 60_000)

  test('the resume record names the stored session and is cleared when the user quits', async () => {
    const world = await makeWorld('it-resume-record', [{ text: 'Stored now.' }], '')
    worlds.push(world)
    const pty = new Pty(
      launchFor('new', world, [], [100, 30], {
        OSC7577_TOKEN: TOKEN,
        HERMES_TUI_OWNER_PID: '4242',
        HERMES_TUI_RESUME_ARGV: JSON.stringify(['hermes', '--tui']),
      }),
    )
    ptys.push(pty)
    await waitFor(screenHas(pty, READY), 'ready')
    for (const char of 'store me\r') pty.write(char)
    await waitFor(screenHas(pty, 'Stored now.'), 'the reply')
    await waitFor(
      () => pty.oscs.some(o => o.code === 7577 && decoded(o.data).argv.includes('--resume')),
      'a resume record for the session',
    )
    const record = decoded(pty.oscs.findLast(o => o.code === 7577)?.data ?? '')
    expect(record.argv.slice(0, 3)).toEqual(['hermes', '--tui', '--resume'])
    expect(record.argv[3]).toMatch(/\S+/)
    expect(record.body.startsWith('pid=4242:time=')).toBe(true)
    expect(record.mac).toBe(createHash('sha256').update(`${record.body}:${TOKEN}`).digest('hex'))
    await waitFor(() => statusStates(pty).at(-1) === 'done', 'program status done')
    for (const char of '/quit\r') pty.write(char)
    await waitFor(() => pty.exitCode !== null, 'the UI to exit')
    const last = pty.oscs.findLast(o => o.code === 7577)?.data ?? ''
    expect(last).toContain(':clear=1:mac=')
    expect(statusStates(pty).at(-1)).toBe('clear')
  }, 60_000)
})
