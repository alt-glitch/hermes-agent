/**
 * The new terminal UI (`dist/hermes-terminal.js`, OpenTUI, under Node with `--experimental-ffi`) in a
 * pseudo-terminal against the real backend (`python -m hermes.rpc --stdio`) with
 * `tests/e2e/fake_provider.py` as the model. What is asserted is what a user sees on the screen.
 */
import { Database } from 'bun:sqlite'
import { afterEach, describe, expect, test } from 'bun:test'
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { isJsonObject, parseJson } from '@hermes/wire'
import { join } from 'node:path'
import { launchFor, TERMINAL_BUNDLE } from '../../judge/targets'
import { Pty } from '../../judge/terminal'
import { makeWorld, REPO, type World } from '../../judge/world'

const NEW = ['node', '--experimental-ffi', '--no-warnings', TERMINAL_BUNDLE]
const worlds: World[] = []
const ptys: Pty[] = []

test("the bundle carries one Solid runtime (two would never deliver the app's frames to its views)", () => {
  const bundle = readFileSync(NEW[3] ?? '', 'utf8')
  expect(bundle.match(/Symbol\("solid-proxy"\)/g)).toHaveLength(1)
})

afterEach(async () => {
  for (const pty of ptys.splice(0)) await pty.stop()
  for (const world of worlds.splice(0)) await world.close()
})

async function start(
  name: string,
  model: unknown[],
  env: Record<string, string> = {},
  size: [number, number] = [100, 30],
  config = '',
) {
  const world = await makeWorld(`term-${name}`, model, config)
  worlds.push(world)
  const launch = launchFor('new', world, [], size, env)
  const pty = new Pty({ ...launch, argv: NEW })
  ptys.push(pty)
  return { world, pty }
}

async function text(pty: Pty): Promise<string> {
  return (await pty.screen()).text.join('\n')
}

async function waitFor(
  pty: Pty,
  wanted: string | RegExp | ((screen: string) => boolean),
  timeout = 20_000,
): Promise<string> {
  const deadline = Date.now() + timeout
  for (;;) {
    const t = await text(pty)
    if (
      typeof wanted === 'string'
        ? t.includes(wanted)
        : typeof wanted === 'function'
          ? wanted(t)
          : wanted.test(t)
    )
      return t
    if (Date.now() > deadline) throw new Error(`timed out waiting for ${String(wanted)}:\n${t}`)
    await Bun.sleep(50)
  }
}

async function type(pty: Pty, s: string): Promise<void> {
  for (const ch of s) {
    pty.write(ch)
    await Bun.sleep(5)
  }
}

describe('the new terminal UI against the real backend', () => {
  test('a tool turn: the prompt once, one line for the call, the reply once', async () => {
    const { pty } = await start('tool', [
      { tool_calls: [{ name: 'terminal', arguments: { command: 'echo hello-from-tool' } }] },
      { text: 'The tool printed **hello-from-tool**.' },
    ])
    await waitFor(pty, '● ')
    await type(pty, 'Run echo for me\r')
    const t = await waitFor(pty, 'The tool printed hello-from-tool.')
    expect(t.split('❯ Run echo for me').length - 1).toBe(1)
    expect(t).toContain('terminal $ echo hello-from-tool')
    expect(t).toContain('⎿ ')
    expect(t.split('The tool printed').length - 1).toBe(1)
    // The turn's end says how long it ran and what it did (SPEC §7.2), not a bare `done`.
    const end = await waitFor(pty, /✓ [\d.]+s · 1 tool/)
    expect(end).not.toContain('✓ done')
  }, 60_000)

  test('/undo takes the last exchange back and gives the message back to edit, not sent', async () => {
    const { pty, world } = await start('undo', [{ text: 'Noted: kiwi.' }, { text: 'unused' }])
    await waitFor(pty, '● ')
    await type(pty, 'remember the word kiwi\r')
    await waitFor(pty, /✓ [\d.]+s/)
    await type(pty, '/undo\r')
    // main's TUI `_cmd_undo`: the exchange leaves the transcript and the message is the draft again.
    const after = await waitFor(
      pty,
      t => !t.includes('Noted: kiwi.') && /❯ remember the word kiwi\s*$/m.test(t),
    )
    expect(after.split('remember the word kiwi').length - 1).toBe(1)
    // Nothing was sent again: one conversation request (with tools) in the model's log.
    const sent = readFileSync(world.requests, 'utf8')
      .split('\n')
      .map(l => parseJson(l))
      .filter(r => {
        const body = isJsonObject(r) ? r['body'] : null
        return isJsonObject(body) && Array.isArray(body['tools']) && body['tools'].length > 0
      })
    expect(sent).toHaveLength(1)
  }, 60_000)

  test('a clarifying question answered with a number', async () => {
    const { pty } = await start('clarify', [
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
    await waitFor(pty, '● ')
    await type(pty, 'ask me\r')
    await waitFor(pty, 'Which colour?')
    pty.write('2')
    await waitFor(pty, 'Blue it is.')
  }, 60_000)

  test('Esc Esc interrupts a running turn', async () => {
    const { pty } = await start('interrupt', [
      { text: 'one two three four five six seven eight nine ten '.repeat(40), chunk_delay: 0.05 },
      { text: 'after the stop' },
    ])
    await waitFor(pty, '● ')
    await type(pty, 'talk\r')
    await waitFor(pty, 'ctrl+c to interrupt')
    pty.write('\x1b')
    await Bun.sleep(80)
    pty.write('\x1b')
    await waitFor(pty, '■ stopped by you') // the turn's end row
  }, 60_000)

  test('the switcher finds a session by a word inside it and opens it', async () => {
    const { pty } = await start('switch', [{ text: 'Noted: the word is zanzibar.' }, { text: 'second chat' }])
    await waitFor(pty, '● ')
    await type(pty, 'remember the word zanzibar\r')
    await waitFor(pty, 'Noted: the word is zanzibar.')
    // The turn has ended (not just its text arrived): /new on a running turn does not ask.
    await waitFor(pty, /✓ [\d.]+s/)
    await type(pty, '/new\r')
    await waitFor(pty, 'Start a new session?')
    pty.write('y')
    await waitFor(pty, 'new session started')
    pty.write('\x18')
    await waitFor(pty, 'Sessions')
    await type(pty, 'zanz')
    await waitFor(pty, /word is zanz/)
    pty.write('\r')
    await waitFor(pty, 'Noted: the word is zanzibar.')
  }, 60_000)

  test('the switcher pages past a title-only hit outside the recent list', async () => {
    const { world, pty } = await start('switch-page', [{ text: 'Ready to search.' }])
    await waitFor(pty, '● ')
    await type(pty, 'start here\r')
    await waitFor(pty, 'Ready to search.')
    const db = new Database(join(world.home, 'state.db'))
    try {
      // The first reply can paint while its transaction is still committing.
      db.exec(`
        PRAGMA busy_timeout = 5000;
        BEGIN IMMEDIATE;
        WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<251)
        INSERT INTO sessions(id,source,started_at,title,message_count)
        SELECT 'older-'||i,'cli',i,CASE WHEN i<=51 THEN 'Puffin draft ' ELSE 'Other draft ' END||i,1 FROM n;
        INSERT INTO messages(session_id,role,content,timestamp)
        SELECT id,'user','Notebook entry '||id||'.',started_at FROM sessions WHERE id LIKE 'older-%';
        COMMIT;
      `)
    } finally {
      db.close()
    }
    pty.write('\x18')
    // The frame opens at once on the rows last listed (before these were written); wait for the new listing.
    await waitFor(pty, /Sessions[\s\S]*TODAY[\s\S]*Other draft 251/)
    // The ordinary list also continues at its lower edge.
    pty.write('\x1b[A')
    await waitFor(pty, /▌.*Other draft 53\s/, 5000)
    pty.write('\x1b[B')
    await waitFor(pty, /▌.*Other draft 52\s/, 5000)
    pty.write('\x1b')
    await waitFor(pty, 'Ready to search.')
    pty.write('\x18')
    await waitFor(pty, 'Sessions')
    await type(pty, 'puffin')
    await waitFor(pty, 'Puffin draft 51', 5000)
    pty.write('\x1b[A')
    await waitFor(pty, /▌.*Puffin draft 2\s/)
    pty.write('\x1b[B')
    await waitFor(pty, /▌.*Puffin draft 1\s/, 5000)
    pty.write('\r')
    await waitFor(pty, 'Notebook entry older-1.')
  }, 60_000)

  test('the mouse wheel scrolls back; the status line says new text is below', async () => {
    const { pty } = await start('wheel', [
      { text: Array.from({ length: 80 }, (_, i) => `line ${i}`).join('\n\n') },
    ])
    await waitFor(pty, '● ')
    await type(pty, 'long please\r')
    await waitFor(pty, 'line 79')
    for (let i = 0; i < 8; i++) pty.write('\x1b[<64;10;5M')
    await waitFor(pty, '↓ more below · End')
  }, 60_000)

  test('busy_input_mode queue: typing while busy queues; Up takes it back into the draft', async () => {
    const { pty } = await start(
      'queue',
      [{ text: 'slow answer '.repeat(60), chunk_delay: 0.05 }, { text: 'second answer' }],
      {},
      [100, 30],
      'display:\n  busy_input_mode: queue\n',
    )
    await waitFor(pty, '● ')
    await type(pty, 'first\r')
    await waitFor(pty, 'ctrl+c to interrupt')
    await type(pty, 'follow-up text\r')
    await waitFor(pty, 'queued follow-up text')
    pty.write('\x1b[A')
    await waitFor(pty, /❯ follow-up text/)
  }, 60_000)

  // main Ink's TUI_BUSY_DEFAULT: with no display.busy_input_mode in config.yaml a message typed mid-turn waits; the
  // running turn is not cut (config.get answers the table's `interrupt` for an unset key, so only `explicit` counts).
  test('with no busy_input_mode in the profile a message sent while a turn runs queues and the turn runs to its end', async () => {
    const { pty, world } = await start('busy-default', [
      { text: 'slow answer '.repeat(60), chunk_delay: 0.05 },
      { text: 'Queued answer.' },
    ])
    await waitFor(pty, '● fake-model')
    await type(pty, 'first\r')
    await waitFor(pty, /❯ +enter queues/)
    await type(pty, 'and then this\r')
    await waitFor(pty, 'queued and then this')
    await waitFor(pty, 'Queued answer.', 30_000)
    // The queued message went out after the whole first answer: all 60 repeats, nothing cut.
    const ask = readFileSync(world.requests, 'utf8')
      .split('\n')
      .find(line => line.includes('and then this'))
    expect((ask ?? '').split('slow answer').length - 1).toBe(60)
  }, 60_000)

  test('busy_input_mode interrupt: a message sent while a turn runs interrupts it', async () => {
    const { pty, world } = await start(
      'interrupt',
      [{ text: 'slow answer '.repeat(80), chunk_delay: 0.05 }, { text: 'Redirected answer.' }],
      {},
      [100, 30],
      'display:\n  busy_input_mode: interrupt\n',
    )
    await waitFor(pty, '● fake-model')
    await type(pty, 'first\r')
    await waitFor(pty, 'ctrl+c to interrupt')
    await type(pty, 'actually do this instead\r')
    await waitFor(pty, 'Redirected answer.', 30_000)
    // The second request carries the first answer as far as it got: cut short, not the whole of it (queue mode
    // would wait for all 80 repeats).
    const ask = readFileSync(world.requests, 'utf8')
      .split('\n')
      .find(line => line.includes('actually do this instead'))
    const before = (ask ?? '').split('slow answer').length - 1
    expect(before).toBeLessThan(80)
  }, 60_000)

  test("a person's stop holds the queue on the real server; Enter on an empty line runs it (harness 33)", async () => {
    const { pty, world } = await start('stop-holds', [
      { text: 'slow answer '.repeat(200), chunk_delay: 0.05 },
      { text: 'Deployed after all.' },
    ])
    await waitFor(pty, '● fake-model')
    await type(pty, 'first\r')
    await waitFor(pty, 'ctrl+c to interrupt')
    await type(pty, 'and then deploy it\r')
    await waitFor(pty, 'queued and then deploy it')
    pty.write('\x03') // Ctrl+C: the person's stop
    await waitFor(pty, 'on hold and then deploy it')
    await waitFor(pty, 'stopped: enter on an empty line runs them')
    // The held strip is the server's word that nothing started: one request to the model so far.
    const asked = () =>
      readFileSync(world.requests, 'utf8')
        .split('\n')
        .filter(l => l.includes('chat/completions'))
    expect(asked()).toHaveLength(1)
    pty.write('\r')
    await waitFor(pty, 'Deployed after all.', 30_000)
  }, 60_000)

  // What `/terminal-setup`'s VS Code bindings send (main lib/terminalSetup.ts), as raw bytes: Ctrl+Enter and Cmd+Enter
  // a new line, Cmd+Z undo, Shift+Cmd+Z redo, Cmd+C with nothing selected nothing at all (never Ctrl+C's quit).
  test("the IDE bindings' keys edit the draft as main's terminal UI does, and the message sent is what shows", async () => {
    const { world, pty } = await start('ide-keys', [{ text: 'got the lines' }])
    await waitFor(pty, '● ')
    await type(pty, 'one')
    pty.write('\x1b[13;5u') // Ctrl+Enter
    await type(pty, 'two')
    pty.write('\x1b[13;9u') // Cmd+Enter
    await type(pty, 'three')
    pty.write('\x1b[13;2u') // Shift+Enter
    await type(pty, 'four')
    await waitFor(pty, /four/)
    pty.write('\x1b[122;9u') // Cmd+Z: the last word typed goes
    await waitFor(pty, screen => !screen.includes('four') && screen.includes('three'))
    pty.write('\x1b[122;10u') // Shift+Cmd+Z: it comes back
    await waitFor(pty, /four/)
    pty.write('\x1b[99;13u') // Cmd+C, nothing selected
    await type(pty, '!')
    await waitFor(pty, /four!/)
    pty.write('\r')
    await waitFor(pty, 'got the lines')
    const users = readFileSync(world.requests, 'utf8')
      .split('\n')
      .filter(line => line.includes('chat/completions'))
      .flatMap(
        line =>
          (JSON.parse(line) as { body: { messages: { role: string; content: unknown }[] } }).body.messages,
      )
      .filter(m => m.role === 'user')
      .map(m => String(m.content))
    expect(users.at(-1)).toBe('one\ntwo\nthree\nfour!')
  }, 60_000)

  // The old bundle's own input parser proved these with its unit tests; the terminal UI reads keys with OpenTUI's,
  // so they are proved here, through a real terminal, on what the user types reaching the model.
  test('a paste whose end marker arrives in two reads, and a character split across reads, arrive whole', async () => {
    const { world, pty } = await start('split-input', [{ text: 'got it' }])
    await waitFor(pty, '● ')
    pty.write('\x1b[200~one two\x1b[20')
    pty.write('1~ x ')
    const emoji = new TextEncoder().encode('😀')
    pty.write(emoji.slice(0, 2))
    pty.write(emoji.slice(2))
    await waitFor(pty, /❯ one two x 😀/)
    pty.write('\r')
    await waitFor(pty, 'got it')
    const users = readFileSync(world.requests, 'utf8')
      .split('\n')
      .filter(line => line.includes('chat/completions'))
      .flatMap(
        line =>
          (JSON.parse(line) as { body: { messages: { role: string; content: unknown }[] } }).body.messages,
      )
      .filter(m => m.role === 'user')
      .map(m => String(m.content))
    expect(users.at(-1)).toBe('one two x 😀')
  }, 60_000)

  test('a long paste becomes one chip in the draft and is sent whole', async () => {
    const { world, pty } = await start('paste', [{ text: 'got it' }])
    await waitFor(pty, '● ')
    const body = Array.from({ length: 12 }, (_, i) => `pasted line ${i}`).join('\n')
    pty.write(`\x1b[200~${body}\x1b[201~`)
    await waitFor(pty, /\[\[ .*12 lines/)
    pty.write('\r')
    await waitFor(pty, 'got it')
    const sent = await Bun.file(join(world.root, 'requests.jsonl')).text()
    expect(sent).toContain('pasted line 11')
  }, 60_000)

  test('a slash command the server runs shows its output; a bare /help ends with the keys', async () => {
    const { world, pty } = await start('help', [{ text: 'the model answered' }])
    await waitFor(pty, '● ')
    await type(pty, '/help\r')
    // The registry's answer, then this terminal's own section and keys (main's Ink /help: "TUI", "Hotkeys").
    await waitFor(pty, /\{!<cmd>\} +- interpolate shell output inline/)
    const shown = await text(pty)
    expect(shown).toMatch(/── Hotkeys ──\s*\n\s*Ctrl\+C +- clear draft/)
    // Asked-for text is printed in full (into the transcript), never folded behind `… N more lines`.
    expect(shown).not.toContain('more lines')
    // A command is run, never sent to the model as a message (Enter on an open completion list once was): what the
    // model sees starts with the message typed after it (a title request may follow), and /help is in none of it.
    await type(pty, 'hello\r')
    await waitFor(pty, 'the model answered')
    const sent = (await Bun.file(join(world.root, 'requests.jsonl')).text()).trim().split('\n')
    expect(sent[0]).toContain('hello')
    for (const request of sent) expect(request).not.toContain('/help')
  }, 60_000)

  test('Ctrl+R finds an earlier prompt and Enter puts it in the composer', async () => {
    const { pty } = await start('history', [{ text: 'first reply' }, { text: 'second reply' }])
    await waitFor(pty, '● ')
    await type(pty, 'remember the walrus protocol\r')
    await waitFor(pty, 'first reply')
    await type(pty, 'something else\r')
    await waitFor(pty, 'second reply')
    pty.write('\x12')
    await waitFor(pty, 'history')
    await type(pty, 'walrus')
    await waitFor(pty, /▸ remember the walrus protocol/)
    pty.write('\r')
    await waitFor(pty, /❯ remember the walrus protocol\s*\n.*● /s)
  }, 60_000)

  test('Ctrl+O shows tool results whole, then hides them, then folds them again', async () => {
    const { pty } = await start('details', [{ text: 'unused' }])
    await waitFor(pty, '● ')
    pty.write('\x0f')
    await waitFor(pty, 'details: tool results in full')
    pty.write('\x0f')
    await waitFor(pty, 'details: tool results hidden')
    await type(pty, '/verbose details collapsed\r')
    await waitFor(pty, 'details: tool results folded to 3 lines')
  }, 60_000)

  test('Ctrl+G hands the draft to $EDITOR; what it saves is sent and the screen comes back', async () => {
    // main's openEditor submits what the editor saved (ui-tui useComposerState.ts).
    const { pty } = await start('editor', [{ text: 'Edited reply.' }], {
      EDITOR: join(REPO, 'apps', 'tui', 'tests', 'fixtures', 'editor.sh'),
    })
    await waitFor(pty, '● ')
    await type(pty, 'draft before')
    pty.write('\x07')
    const t = await waitFor(pty, 'Edited reply.')
    expect(t).toContain('❯ draft before, then the editor')
    expect(t.split('draft before').length - 1).toBe(1) // sent, and no longer in the composer
  }, 60_000)

  test('low disk on a small screen leaves the editor and explicit snooze usable', async () => {
    // Only the free space is simulated: the real offer, slash handler and durable choice run.
    const script = [
      'import runpy',
      'from hermes.store import prune_advisor',
      'prune_advisor.disk = lambda home: prune_advisor.Disk(0, 2**30, 100 * 2**30)',
      'runpy.run_module("hermes.rpc", run_name="__main__")',
    ].join('\n')
    const { pty } = await start('editor-low', [{ text: 'Edited reply.' }], {
      EDITOR: join(REPO, 'apps', 'tui', 'tests', 'fixtures', 'editor.sh'),
      HERMES_TUI_BACKEND: JSON.stringify([join(REPO, '.venv/bin/python'), '-c', script, '--stdio']),
    })
    pty.resize(74, 16)
    await waitFor(pty, '/autoprune on|off|later')
    await type(pty, 'typed')
    pty.write('\x07')
    const t = await waitFor(pty, 'Edited reply.')
    expect(t).toContain('❯ typed, then the editor')
    expect(t).toContain('/autoprune on|off|later')
    await waitFor(pty, /✓ [0-9.]+s/)
    await type(pty, '/autoprune later\r')
    await waitFor(pty, 'again in a week')
    await waitFor(pty, s => !s.includes('/autoprune on|off|later'))
  }, 60_000)

  test('Ctrl+Z stops the UI as a shell job; fg brings it back', async () => {
    const world = await makeWorld('term-suspend', [{ text: 'unused' }], '')
    worlds.push(world)
    const launch = launchFor('new', world, [], [100, 30])
    // An interactive shell with job control, as a person runs it: the UI is its foreground job.
    const pty = new Pty({ ...launch, argv: ['bash', '--norc', '--noprofile', '-i'] })
    ptys.push(pty)
    await Bun.sleep(300)
    await type(pty, `${NEW.map(a => `'${a}'`).join(' ')}\r`)
    await waitFor(pty, '● ')
    pty.write('\x1a')
    await waitFor(pty, 'Stopped')
    await type(pty, 'fg\r')
    await waitFor(pty, '● ')
    await type(pty, 'back again')
    await waitFor(pty, /❯ back again/)
  }, 60_000)

  test('Esc Esc on an empty composer takes the last message back to edit; its reply leaves', async () => {
    const { pty } = await start('rewind', [{ text: 'an answer to the typo' }])
    await waitFor(pty, '● ')
    await type(pty, 'hello wrold\r')
    await waitFor(pty, 'an answer to the typo')
    await Bun.sleep(300)
    pty.write('\x1b')
    await waitFor(pty, 'esc again to edit your last message')
    pty.write('\x1b')
    // The composer row (just above the status line) holds the message again, and the reply is gone.
    await waitFor(pty, /❯ hello wrold\s*\n● fake-model/)
    const deadline = Date.now() + 10_000
    while ((await text(pty)).includes('an answer to the typo') && Date.now() < deadline) await Bun.sleep(50)
    expect(await text(pty)).not.toContain('an answer to the typo')
  }, 60_000)

  test('after quitting, the last exchange stays on the normal screen', async () => {
    const { pty } = await start('epilogue', [{ text: 'the reply that stays' }])
    await waitFor(pty, '● ')
    await type(pty, 'say something\r')
    await waitFor(pty, 'the reply that stays')
    pty.write('\x04')
    const deadline = Date.now() + 10_000
    while (pty.exitCode === null && Date.now() < deadline) await Bun.sleep(50)
    const after = await text(pty)
    expect(after).toContain('❯ say something')
    expect(after).toContain('the reply that stays')
  }, 60_000)

  test('the backend dies mid-session: the UI says so, restarts it, and the next message is answered', async () => {
    const { pty } = await start('restart', [{ text: 'before the crash' }, { text: 'after the crash' }])
    await waitFor(pty, '● ')
    await type(pty, 'one\r')
    await waitFor(pty, 'before the crash')
    const children = readFileSync(`/proc/${pty.pid}/task/${pty.pid}/children`, 'utf8').trim().split(/\s+/)
    for (const child of children) process.kill(Number(child), 'SIGKILL')
    await waitFor(pty, 'restarting')
    await waitFor(pty, 'Hermes is back')
    await type(pty, 'two\r')
    await waitFor(pty, 'after the crash')
  }, 60_000)

  test('the backend dies mid-turn: the turn says it was lost, and Up then Enter sends the message again', async () => {
    const { pty } = await start('restart-turn', [
      { text: 'A long answer that streams slowly and never finishes here.', chunk_delay: 0.5 },
      { text: 'answered after the restart' },
    ])
    await waitFor(pty, '● ')
    await type(pty, 'tell me slowly\r')
    await waitFor(pty, 'A long')
    const children = readFileSync(`/proc/${pty.pid}/task/${pty.pid}/children`, 'utf8').trim().split(/\s+/)
    for (const child of children) process.kill(Number(child), 'SIGKILL')
    await waitFor(pty, 'the running turn was lost with the backend')
    await waitFor(pty, 'Hermes is back')
    pty.write('\x1b[A')
    await waitFor(pty, /❯ tell me slowly\s*\n[^\n]*●/)
    pty.write('\r')
    await waitFor(pty, 'answered after the restart')
  }, 60_000)

  test('@ completes a path from the working directory; Tab puts it in the draft', async () => {
    const { world, pty } = await start('files', [{ text: 'unused' }])
    writeFileSync(join(world.work, 'notes-alpha.md'), 'x')
    await waitFor(pty, '● ')
    await type(pty, 'look at @notes-a')
    await waitFor(pty, '@notes-alpha.md')
    pty.write('\t')
    await waitFor(pty, /❯ look at @notes-alpha\.md\s*\n● fake-model/)
  }, 60_000)

  test('a dropped image path is attached and sent with the next message', async () => {
    const { world, pty } = await start('image', [{ text: 'a tiny picture' }])
    const png = join(world.work, 'shot one.png')
    const pixel =
      'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=='
    writeFileSync(png, Buffer.from(pixel, 'base64'))
    await waitFor(pty, '● ')
    pty.write(`\x1b[200~'${png}'\x1b[201~`)
    await waitFor(pty, '⧉ shot one.png')
    await type(pty, 'what is this\r')
    await waitFor(pty, 'a tiny picture')
    const sent = await Bun.file(join(world.root, 'requests.jsonl')).text()
    expect(sent).toContain('data:image/png;base64')
  }, 60_000)

  test('taking back a picture and editing the caption keeps the original image', async () => {
    const { world, pty } = await start('image-rewind', [
      { text: 'picture received' },
      { text: 'revised caption' },
    ])
    const png = join(world.work, 'rewound.png')
    const pixel =
      'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=='
    writeFileSync(png, Buffer.from(pixel, 'base64'))
    await waitFor(pty, '● ')
    pty.write(`\x1b[200~'${png}'\x1b[201~`)
    await waitFor(pty, '⧉ rewound.png')
    await type(pty, 'inspect this\r')
    await waitFor(pty, 'picture received')
    await Bun.sleep(300)
    pty.write('\x1b')
    await waitFor(pty, 'esc again to edit your last message')
    pty.write('\x1b')
    const deadline = Date.now() + 10_000
    while ((await text(pty)).includes('picture received') && Date.now() < deadline) await Bun.sleep(50)
    // The transcript rewinds first, then the draft comes back with its picture.
    expect(await waitFor(pty, /⧉ rewound\.png[\s\S]*❯ inspect this/)).toContain('⧉ rewound.png')
    await type(pty, ' again\r')
    await waitFor(pty, 'revised caption')
    const sent = (await Bun.file(join(world.root, 'requests.jsonl')).text()).split('\n')
    expect(sent.filter(line => line.includes('data:image/png;base64'))).toHaveLength(2)
    expect(sent.some(line => line.includes('inspect this again'))).toBe(true)
  }, 60_000)

  test('Ctrl+D twice in the switcher deletes a conversation; once only asks', async () => {
    const { pty } = await start('delete', [{ text: 'first chat reply' }, { text: 'unused' }])
    await waitFor(pty, '● ')
    await type(pty, 'a chat to delete\r')
    await waitFor(pty, 'first chat reply')
    // The turn has ended (not just its text arrived): /new on a running turn does not ask.
    await waitFor(pty, /✓ [\d.]+s/)
    await type(pty, '/new\r')
    await waitFor(pty, 'Start a new session?')
    pty.write('y')
    await waitFor(pty, 'new session started')
    pty.write('\x18')
    await waitFor(pty, '1 conversation ')
    pty.write('\x04')
    await waitFor(pty, 'ctrl+d again deletes it')
    pty.write('\x04')
    await waitFor(pty, '0 conversations')
  }, 60_000)

  test('the line fallback never draws a frame', async () => {
    const world = await makeWorld('term-lines', [{ text: 'plain answer' }], '')
    worlds.push(world)
    const env = launchFor('new', world, [], [80, 24]).env
    const proc = Bun.spawn(NEW, {
      env: { ...env, TERM: 'dumb' },
      cwd: world.work,
      stdin: new Blob(['hello\n']),
      stdout: 'pipe',
      stderr: 'pipe',
    })
    const out = await new Response(proc.stdout).text()
    await proc.exited
    expect(out).toContain('plain answer')
    expect(out).not.toContain('\x1b')
  }, 60_000)
})

test('a background process outlives a backend crash on screen: listed again, said so, and stoppable (#36)', async () => {
  const { pty } = await start('restart-process', [
    { tool_calls: [{ name: 'terminal', arguments: { command: 'sleep 900', background: true } }] },
    { text: 'started it' },
  ])
  await waitFor(pty, '● ')
  await type(pty, 'start a sleeper\r')
  await waitFor(pty, 'running in the background')
  await waitFor(pty, 'started it')
  await waitFor(pty, /✓ [\d.]+s · 1 tool/)
  const children = readFileSync(`/proc/${pty.pid}/task/${pty.pid}/children`, 'utf8').trim().split(/\s+/)
  for (const child of children) process.kill(Number(child), 'SIGKILL')
  await waitFor(pty, 'Hermes is back')
  await type(pty, '/ps\r')
  // Reattached by the new backend: listed running, with words for the restart (never a silent loss).
  await waitFor(pty, /Processes[\s\S]*sleep 900[^\n]*restarted/, 30_000)
  await waitFor(pty, 'what it printed before Hermes restarted is not shown')
  pty.write('x')
  await waitFor(pty, 'stopped by you', 30_000)
}, 90_000)

test('background work: stop the selected process and open the delegated transcript', async () => {
  const { pty, world } = await start('background', [
    {
      tool_calls: [
        {
          name: 'terminal',
          arguments: { command: 'echo short-output; sleep 0.3; exit 3', background: true },
        },
        { name: 'terminal', arguments: { command: 'sleep 60', background: true } },
        { name: 'delegate_task', arguments: { goal: 'Count files in the project' } },
      ],
    },
    { text: 'There are 3 files.' },
    { text: 'There are 3 files.' },
    { text: 'Finished the count.' },
  ])
  await waitFor(pty, '● ')
  await type(pty, 'Please start the work\r')
  await waitFor(pty, 'There are 3 files.')
  await type(pty, '/ps\r')
  // The process rows under the calls say `exit 3 ·` too: wait for the panel's own list.
  const jobs = await waitFor(pty, /Processes[\s\S]*exit 3 ·/)
  // Either command may have launched first. Stop only the highlighted sleeper.
  const first = /▌ .*sleep 60/.test(jobs)
  if (!first) pty.write('\x1b[B')
  await waitFor(pty, /▌ .*sleep 60/)
  pty.write('x')
  await waitFor(pty, 'stopped by you')
  pty.write('\x1b[B')
  const shown = await waitFor(pty, /─── proc_[0-9a-f]+ ·[^\n]*\n\s+short-output/)
  expect(shown).toContain('exit 3')
  await pty.stop()
  const launch = launchFor('new', world, [], [100, 30])
  const fresh = new Pty({ ...launch, argv: [...NEW, '--continue'] })
  ptys.push(fresh)
  await waitFor(fresh, 'Please start the work')
  await type(fresh, '/ps\r')
  const restored = await waitFor(fresh, 'stopped by you')
  expect(restored).toContain('exit 3 ·')
  fresh.write('\t')
  await waitFor(fresh, 'Count files in the project')
  await waitFor(fresh, 'There are 3 files.')
  fresh.write('\r')
  const child = await waitFor(fresh, /❯ .*Count files in the project/)
  expect(child).not.toContain('Please start the work')
  expect(child).toContain('There are 3 files.')
}, 60_000)

for (const action of ['stop', 'steer'] as const) {
  test(`background work: ${action} the selected child without touching the parent draft`, async () => {
    const pause = { tool_calls: [{ name: 'terminal', arguments: { command: 'sleep 3' } }] }
    const { pty, world } = await start('child-' + action, [
      { tool_calls: [{ name: 'delegate_task', arguments: { goal: 'Review the files' } }] },
      pause,
      pause,
      { text: 'Review finished.' },
      { text: 'Review finished.' },
      { text: 'Summary received.' },
    ])
    await waitFor(pty, '● ')
    await type(pty, 'Please delegate the review\r')
    await waitFor(pty, 'Review the files')
    await type(pty, 'parent draft')
    await waitFor(pty, '1 running')
    // Ctrl+B opens on the tab with live work: the agents, while the child runs.
    pty.write('\x02')
    await waitFor(pty, 'Agents')
    await waitFor(pty, 'terminal ·')
    if (action === 'steer') {
      pty.write('s')
      await waitFor(pty, 'steer it: enter sends')
      await type(pty, 'Include the appendix.\r')
      await waitFor(pty, 'Steer queued')
      await waitFor(pty, '1 done')
      expect(readFileSync(world.requests, 'utf8')).toContain('Include the appendix.')
    } else {
      // `k` moves, as in main's overlay; it never stops a child.
      pty.write('k')
      pty.write('x')
      await waitFor(pty, '1 interrupted')
    }
    pty.write('\x02')
    expect(await waitFor(pty, 'Review finished.')).toContain('parent draft')
  }, 60_000)
}

test('Ctrl+F finds a message scrolled out of sight and Enter opens the transcript there', async () => {
  const replies = [
    'Zebras sleep standing up.',
    ...Array.from({ length: 6 }, (_, i) => `Reply number ${i + 1}.`),
  ]
  const { pty } = await start(
    'find',
    replies.map(reply => ({ text: reply })),
    {},
    [90, 16],
  )
  await waitFor(pty, '● ')
  const asks = ['Tell me about zebra habits.', ...Array.from({ length: 6 }, (_, i) => `Question ${i + 1}?`)]
  for (const [i, ask] of asks.entries()) {
    await type(pty, ask + '\r')
    await waitFor(pty, replies[i] ?? '')
  }
  expect(await text(pty)).not.toContain('zebra habits')
  pty.write('\x06')
  await waitFor(pty, 'find in this chat')
  await type(pty, 'zebra')
  const list = await waitFor(pty, '2 matches')
  expect(list).toContain('Zebras sleep standing up.')
  pty.write('\x1b[B')
  await waitFor(pty, /▸ ❯ Tell me about zebra habits/)
  pty.write('\r')
  const opened = await waitFor(pty, /❯ Tell me about zebra habits\.[\s\S]*Zebras sleep standing up\./)
  expect(opened).not.toContain('find in this chat')
  expect(opened).not.toContain('Reply number 6.')
}, 90_000)

test('{!command} in a message is replaced by what it printed; one that cannot run keeps the message', async () => {
  const { pty, world } = await start('interpolate', [{ text: 'Noted the branch.' }])
  await waitFor(pty, '● ')
  await type(pty, 'refuse {!rm -rf build} please\r')
  await waitFor(pty, 'not sent: {!…} could not run (blocked: recursive delete.')
  expect(await text(pty)).toContain('refuse {!rm -rf build} please')
  pty.write('\x15') // Ctrl+U: clear the kept draft
  await type(pty, 'the word is {!echo zebra-out} today\r')
  await waitFor(pty, 'Noted the branch.')
  const sent = readFileSync(world.requests, 'utf8')
  expect(sent).toContain('the word is zebra-out today')
  expect(sent).not.toContain('rm -rf build')
}, 60_000)

test('voice mode: the record key takes one take on the microphone and what was heard is sent', async () => {
  const words = mkdtempSync(join(tmpdir(), 'tui-voice-'))
  writeFileSync(join(words, 'words'), 'turn on the lights')
  // the take speaks; the microphone is quiet after (while it is answered, a barge take listens)
  writeFileSync(join(words, 'mic'), 'speech\nsilence\n')
  const config =
    'voice:\n  beep_enabled: false\n  silence_duration: 0.3\n  max_recording_seconds: 3\n  record_key: ctrl+r\n' +
    `stt:\n  provider: scripted\n  providers:\n    scripted:\n      command: cat '${join(words, 'words')}'\n`
  const fake = join(REPO, 'tests', 'e2e', 'fake_audio')
  const { pty, world } = await start(
    'voice',
    [{ text: 'Lights are on.' }],
    { PYTHONPATH: fake, FAKE_MICROPHONE_SCRIPT: join(words, 'mic') },
    [100, 30],
    config,
  )
  await waitFor(pty, '● fake-model') // the model is named once the profile (its record key) is read
  await type(pty, '/voice\r') // bare: the status, as main's
  await waitFor(pty, /Mode: +OFF/)
  await type(pty, '/voice on\r')
  await waitFor(pty, /Voice mode enabled[\s\S]*Ctrl\+R to start\/stop recording/)
  pty.write('\x12') // Ctrl+R, the configured record key: in voice mode it talks instead of searching history
  await waitFor(pty, 'Lights are on.', 30_000)
  expect(readFileSync(world.requests, 'utf8')).toContain('turn on the lights')
  await type(pty, '/voice status\r')
  await waitFor(pty, /Mode: +ON[\s\S]*Record key: Ctrl\+R/)
  await type(pty, '/voice off\r')
  await waitFor(pty, 'Voice mode disabled.')
  pty.write('\x12')
  await waitFor(pty, 'history')
  rmSync(words, { recursive: true, force: true })
}, 60_000)

test('voice chat: a spoken message is answered aloud, the next take starts itself, a stop phrase ends it', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'tui-voice-'))
  const heard = join(dir, 'heard')
  const said = join(dir, 'said')
  writeFileSync(heard, 'turn on the lights\nThat will do.\n')
  // one script per take: the message, quiet while it is answered and read (the barge take), the stop phrase
  const mic = join(dir, 'mic')
  writeFileSync(mic, 'speech\nsilence\nspeech\n')
  const clip = join(REPO, 'tests', 'e2e', 'fake_audio', 'clip.wav')
  const config =
    'voice:\n  beep_enabled: false\n  silence_duration: 0.3\n  max_recording_seconds: 3\n  record_key: ctrl+r\n' +
    '  auto_tts: true\n  stop_phrases: [that will do]\n' +
    `stt:\n  provider: scripted\n  providers:\n    scripted:\n      command: head -n 1 '${heard}' && sed -i 1d '${heard}'\n` +
    'tts:\n  provider: scripted\n  providers:\n    scripted:\n      type: command\n      format: wav\n' +
    `      command: cat {input_path} >> '${said}' && cp '${clip}' {output_path}\n`
  const fake = join(REPO, 'tests', 'e2e', 'fake_audio')
  const { pty, world } = await start(
    'voice-chat',
    [{ text: 'Lights are on.' }],
    { PYTHONPATH: fake, FAKE_MICROPHONE_SCRIPT: mic },
    [100, 30],
    config,
  )
  await waitFor(pty, '● fake-model')
  await type(pty, '/voice on\r')
  await waitFor(pty, /Voice mode enabled \(TTS enabled\)[\s\S]*Say "that will do" to end the voice chat\./)
  expect(await text(pty)).toContain('voice on [tts]')
  pty.write('\x12')
  await waitFor(pty, 'Lights are on.', 30_000)
  const sent = readFileSync(world.requests, 'utf8')
  expect(sent).toContain('turn on the lights')
  expect(sent).toContain('Voice input. Respond conversationally') // the spoken turn's note to the model
  await waitFor(pty, 'voice: stop phrase — voice chat ended', 30_000) // the next take heard the stop phrase
  expect(readFileSync(said, 'utf8')).toBe('Lights are on.')
  expect(readFileSync(world.requests, 'utf8')).not.toContain('That will do')
  await type(pty, '/voice status\r')
  await waitFor(pty, /Mode: +OFF[\s\S]*TTS: +OFF/)
  rmSync(dir, { recursive: true, force: true })
}, 90_000)

test('voice chat: talking over the answer interrupts it and what was said is the next message', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'tui-voice-'))
  const heard = join(dir, 'heard')
  writeFileSync(heard, 'begin\nA correction\nThat will do.\n')
  // one script per take: the spoken message, the person talking over the answer a moment later, quiet while the
  // correction is answered, then the stop phrase
  const mic = join(dir, 'mic')
  writeFileSync(mic, 'speech\nafter:40\nsilence\nspeech\n')
  const config =
    'voice:\n  beep_enabled: false\n  silence_duration: 0.3\n  max_recording_seconds: 3\n  record_key: ctrl+r\n' +
    '  stop_phrases: [that will do]\n' +
    `stt:\n  provider: scripted\n  providers:\n    scripted:\n      command: head -n 1 '${heard}' && sed -i 1d '${heard}'\n`
  const fake = join(REPO, 'tests', 'e2e', 'fake_audio')
  const { pty, world } = await start(
    'voice-barge',
    [{ text: 'A long first answer.', delay: 20 }, { text: 'Corrected answer.' }],
    { PYTHONPATH: fake, FAKE_MICROPHONE_SCRIPT: mic },
    [100, 30],
    config,
  )
  await waitFor(pty, '● fake-model')
  await type(pty, '/voice on\r')
  await waitFor(pty, 'Voice mode enabled')
  pty.write('\x12')
  await waitFor(pty, '🎤 Voice interjection — interrupting…', 60_000)
  await waitFor(pty, 'Corrected answer.', 60_000)
  const sent = readFileSync(world.requests, 'utf8')
  expect(sent).toContain('begin')
  expect(sent).toContain('A correction')
  expect(await text(pty)).not.toContain('A long first answer.')
  await waitFor(pty, 'voice: stop phrase — voice chat ended', 60_000)
  rmSync(dir, { recursive: true, force: true })
}, 120_000)

test('voice chat: in draft mode what was heard joins the typed draft; a typed stop phrase is not sent', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'tui-voice-'))
  writeFileSync(join(dir, 'words'), 'new text')
  const config =
    'voice:\n  beep_enabled: false\n  silence_duration: 0.3\n  max_recording_seconds: 3\n  record_key: ctrl+r\n' +
    '  submit_mode: draft\n' +
    `stt:\n  provider: scripted\n  providers:\n    scripted:\n      command: cat '${join(dir, 'words')}'\n`
  const fake = join(REPO, 'tests', 'e2e', 'fake_audio')
  const { pty, world } = await start(
    'voice-draft',
    [{ text: 'Never asked.' }],
    { PYTHONPATH: fake, FAKE_MICROPHONE: 'speech' },
    [100, 30],
    config,
  )
  await waitFor(pty, '● fake-model')
  await type(pty, '/voice on\r')
  await waitFor(pty, 'Voice mode enabled')
  await type(pty, 'typed')
  pty.write('\x12')
  await waitFor(pty, '❯ typed new text')
  pty.write('\x15') // Ctrl+U: clear the draft
  await type(pty, 'Stop.\r')
  await waitFor(pty, 'voice: stop phrase — voice chat ended')
  expect(await text(pty)).toContain('voice off')
  expect(existsSync(world.requests) ? readFileSync(world.requests, 'utf8') : '').not.toContain('Stop.')
  rmSync(dir, { recursive: true, force: true })
}, 90_000)

test('wake word: /wake on listens and saves it; the phrase opens a new conversation and a take; /wake off', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'tui-wake-'))
  const heard = join(dir, 'heard')
  writeFileSync(heard, 'turn on the lights\nThat will do.\n')
  const mic = join(dir, 'mic')
  writeFileSync(mic, 'silence')
  const config =
    'voice:\n  beep_enabled: false\n  silence_duration: 0.3\n  max_recording_seconds: 3\n  stop_phrases: [that will do]\n' +
    'wake_word:\n  provider: openwakeword\n' +
    `stt:\n  provider: scripted\n  providers:\n    scripted:\n      command: head -n 1 '${heard}' && sed -i 1d '${heard}'\n`
  const fake = join(REPO, 'tests', 'e2e', 'fake_audio')
  const { pty, world } = await start(
    'wake',
    [{ text: 'Hello there.' }, { text: 'Lights are on.' }],
    { PYTHONPATH: fake, FAKE_MICROPHONE_SCRIPT: mic },
    [100, 30],
    config,
  )
  await waitFor(pty, '● fake-model')
  await type(pty, 'hello\r')
  await waitFor(pty, 'Hello there.')
  await type(pty, '/wake on\r')
  await waitFor(pty, 'wake: listening for “hey hermes” · openwakeword · enabled in config')
  expect(readFileSync(join(world.home, 'config.yaml'), 'utf8')).toMatch(/wake_word:[\s\S]*enabled: true/)
  // the stand-in microphone's voice is the phrase: a new conversation, then a take of what follows, quiet while
  // it is answered (the barge take), then the stop phrase
  // (the listener, open already, hears the first line; each stream opened after takes one off). The first line is
  // `forever`, not `speech`: the listener's stream opened at /wake on, and `speech` is voice only in a stream's first
  // ten blocks (0.2 s), so a host slower than that between /wake on and this write never heard the phrase. The
  // take that pops it then runs to max_recording_seconds (3 s) instead of ending at silence.
  writeFileSync(mic, 'forever\nsilence\nspeech\n')
  await waitFor(pty, 'Lights are on.', 60_000)
  const screen = await text(pty)
  expect(screen).not.toContain('Hello there.')
  expect(readFileSync(world.requests, 'utf8')).toContain('turn on the lights')
  await waitFor(pty, 'voice: stop phrase — voice chat ended', 60_000)
  writeFileSync(mic, 'silence')
  await type(pty, '/wake off\r')
  await waitFor(pty, /wake: (listener off|nothing to stop — not running) · disabled in config/)
  expect(readFileSync(join(world.home, 'config.yaml'), 'utf8')).toMatch(/wake_word:[\s\S]*enabled: false/)
  rmSync(dir, { recursive: true, force: true })
}, 120_000)

test('voice chat: three takes in a row that hear nothing end continuous mode', async () => {
  const config =
    'voice:\n  beep_enabled: false\n  silence_duration: 0.3\n  max_recording_seconds: 1\n  record_key: ctrl+r\n' +
    'stt:\n  provider: scripted\n  providers:\n    scripted:\n      command: echo never-called\n'
  const fake = join(REPO, 'tests', 'e2e', 'fake_audio')
  const { pty } = await start(
    'voice-silent',
    [],
    { PYTHONPATH: fake, FAKE_MICROPHONE: 'silence' },
    [100, 30],
    config,
  )
  await waitFor(pty, '● fake-model')
  await type(pty, '/voice on\r')
  await waitFor(pty, 'Voice mode enabled')
  pty.write('\x12')
  await waitFor(pty, 'voice: no speech detected 3 times, continuous mode stopped', 60_000)
  await type(pty, '/voice status\r')
  await waitFor(pty, /Mode: +OFF/)
}, 90_000)

test("main's retired names point at /verbose; /verbose density switches compact display and keeps it", async () => {
  const { pty, world } = await start('verbose', [])
  await waitFor(pty, '● ')
  await type(pty, '/density\r')
  await waitFor(pty, '`/density` is now `/verbose density`.')
  await type(pty, '/details\r')
  await waitFor(pty, '`/details` is now `/verbose details`.')
  await type(pty, '/verbose density on\r')
  await waitFor(pty, 'density on')
  // Kept for the next launch, as main's `/density` (config.set density -> display.tui_compact).
  const config = join(world.home, 'config.yaml')
  for (const deadline = Date.now() + 10_000; !/tui_compact: true/.test(readFileSync(config, 'utf8'));) {
    if (Date.now() > deadline) throw new Error(readFileSync(config, 'utf8'))
    await Bun.sleep(50)
  }
  await type(pty, '/verbose density sideways\r')
  await waitFor(pty, 'usage: /verbose density [on|off|toggle]')
  await type(pty, '/verbose details expanded\r')
  await waitFor(pty, 'details: tool results in full')
}, 60_000)

test('/statusbar battery says what this machine reads and keeps the read-out on; /battery is a retired name', async () => {
  const { pty, world } = await start('battery', [])
  await waitFor(pty, '● ')
  // what this host reads (a laptop: its battery; a server: none), in main's words either way
  await type(pty, '/statusbar battery status\r')
  const said = await waitFor(
    pty,
    /battery indicator off — (currently (⚡|🔋) \d+%|no battery detected on this machine)/u,
  )
  expect(said).toMatch(/battery indicator off — /)
  await type(pty, '/sb battery on\r')
  await waitFor(pty, 'battery indicator on')
  const config = join(world.home, 'config.yaml')
  for (const deadline = Date.now() + 10_000; !/battery: true/.test(readFileSync(config, 'utf8'));) {
    if (Date.now() > deadline) throw new Error(readFileSync(config, 'utf8'))
    await Bun.sleep(50)
  }
  await type(pty, '/statusbar battery sideways\r')
  await waitFor(pty, 'usage: /statusbar battery [on|off|status]')
  await type(pty, '/battery\r')
  await waitFor(pty, '`/battery` is now `/statusbar battery`.')
  await type(pty, '/statusbar battery\r')
  await waitFor(pty, 'battery indicator off')
}, 60_000)

test("in VS Code's terminal: main's hint at start, and /terminal-setup writes the bindings to the IDE's file", async () => {
  // a scratch HOME (the world's) and only the variable VS Code sets: never the person's own settings
  const { pty, world } = await start('terminal-setup', [], { TERM_PROGRAM: 'vscode' })
  await waitFor(pty, 'Detected vscode terminal · run /terminal-setup for best Cmd+Enter / undo parity')
  await type(pty, '/terminal-setup emacs\r')
  await waitFor(pty, 'usage: /terminal-setup [auto|vscode|cursor|windsurf]')
  await type(pty, '/terminal-setup\r')
  await waitFor(pty, 'restart the IDE terminal for the new keybindings to take effect')
  expect(await text(pty)).toContain('Added 5 VS Code terminal keybindings in')
  const file = join(world.root, 'user', '.config', 'Code', 'User', 'keybindings.json')
  const written = JSON.parse(readFileSync(file, 'utf8')) as { key: string }[]
  expect(written.map(b => b.key)).toEqual(['shift+enter', 'ctrl+enter', 'cmd+enter', 'cmd+z', 'shift+cmd+z'])
  await type(pty, '/terminal-setup vscode\r')
  await waitFor(pty, 'VS Code terminal keybindings already configured.')
}, 60_000)

test("main's Ink-only commands left out: each says so plainly, and nothing runs or is written", async () => {
  const { pty, world } = await start('left-out', [])
  await waitFor(pty, '● ')
  const cases: [string, string][] = [
    [
      '/connectors',
      '`/connectors` is not in this version of the terminal. Manage connector accounts with `hermes connectors` or in the desktop.',
    ],
    [
      '/replay list',
      "`/replay` is not in this version of the terminal. This session's subagents, running and finished: /agents.",
    ],
    ['/replay-diff 1 2', '`/replay-diff` is not in this version of the terminal.'],
    [
      '/widgets-reload',
      '`/widgets-reload` is not in this version of the terminal. Widget apps are not loaded here; nothing in tui-widgets was changed.',
    ],
  ]
  for (const [line, said] of cases) {
    await type(pty, `${line}\r`)
    await waitFor(pty, screen => screen.replace(/\s+/g, ' ').includes(said))
  }
  for (const untouched of ['spawn-trees', 'tui-widgets'])
    expect(existsSync(join(world.home, untouched))).toBe(false)
}, 60_000)

test('a message not typed (`hermes -q`) that `hermes pause` holds stays pending; Alt+K sends it after resume', async () => {
  const { pty, world } = await start('paused-seed', [{ text: 'Sent after resume.' }], {
    HERMES_TUI_QUERY: 'deploy it',
  })
  // paused before the UI is up, so its launch message meets the hold
  const estop = join(world.home, 'ESTOP')
  writeFileSync(
    estop,
    JSON.stringify({ engaged_at: '2026-12-13T00:00:00+00:00', reason: 'maintenance window' }),
  )
  await waitFor(pty, screen =>
    screen.replace(/\s+/g, ' ').includes('run `hermes resume` to pick things back up.'),
  )
  expect(await text(pty)).not.toMatch(/^❯ deploy it/m) // not put in the composer: it waits as an unsent message
  await waitFor(pty, '[unconfirmed · Alt+K retry] deploy it') // and says so, with the key that sends it
  rmSync(estop)
  pty.write('\x1bk') // Alt+K: send the unsent message
  await waitFor(pty, 'Sent after resume.')
  const users = new Database(join(world.home, 'state.db'), { readonly: true })
    .query("SELECT content FROM messages WHERE role = 'user'")
    .all()
  expect(users).toEqual([{ content: 'deploy it' }])
}, 60_000)

test("`hermes pause` holds a new message: main's words say so, the message is back in the composer, nothing ran", async () => {
  const { pty, world } = await start('paused', [{ text: 'After resume.' }])
  await waitFor(pty, '● ')
  // what `hermes pause --reason …` writes (tests/e2e/test_rpc_pause.py)
  const estop = join(world.home, 'ESTOP')
  writeFileSync(
    estop,
    JSON.stringify({ engaged_at: '2026-12-13T00:00:00+00:00', reason: 'maintenance window' }),
  )
  await type(pty, 'deploy it\r')
  const held = await waitFor(pty, screen =>
    screen.replace(/\s+/g, ' ').includes('run `hermes resume` to pick things back up.'),
  )
  expect(held.replace(/\s+/g, ' ')).toContain('Hermes is paused (maintenance window). New work is on hold;')
  expect(held).toMatch(/❯ deploy it/)
  expect(existsSync(world.requests) ? readFileSync(world.requests, 'utf8') : '').not.toContain('deploy it')
  rmSync(estop)
  pty.write('\r') // after `hermes resume`: Enter sends it, once
  await waitFor(pty, 'After resume.')
  // stored once: the held send left nothing behind, and the one after resume ran
  const users = new Database(join(world.home, 'state.db'), { readonly: true })
    .query("SELECT content FROM messages WHERE role = 'user'")
    .all()
  expect(users).toEqual([{ content: 'deploy it' }])
  expect(await text(pty)).not.toContain('Hermes is paused')
}, 60_000)

test('/mouse turns mouse tracking off and on (main: a terminal keeps its own selection with it off)', async () => {
  const { pty } = await start('mouse', [])
  await waitFor(pty, '● ')
  expect(await pty.mouseTracking()).not.toBe('none')
  await type(pty, '/mouse off\r')
  await waitFor(pty, 'mouse tracking off')
  expect(await pty.mouseTracking()).toBe('none')
  await type(pty, '/mouse\r')
  await waitFor(pty, 'mouse tracking on')
  expect(await pty.mouseTracking()).not.toBe('none')
  await type(pty, '/mouse sideways\r')
  await waitFor(pty, 'usage: /mouse [on|off|toggle|wheel|buttons|all]')
}, 60_000)

test('/setup hands the terminal to `hermes setup` and comes back to a new conversation; a failure says its code', async () => {
  const root = mkdtempSync(join(tmpdir(), 'hermes-setup-'))
  const bin = join(root, 'hermes')
  // A stand-in for this install's `hermes` (the launcher passes HERMES_BIN): records its arguments, exits as told.
  writeFileSync(
    bin,
    `#!/bin/sh\necho "$@" >> ${join(root, 'ran')}\necho "wizard ran"\nexit $(cat ${join(root, 'code')})\n`,
    {
      mode: 0o755,
    },
  )
  writeFileSync(join(root, 'code'), '2')
  const { pty } = await start('setup', [], { HERMES_BIN: bin })
  await waitFor(pty, '● ')
  await type(pty, '/setup\r')
  await waitFor(pty, 'hermes setup exited with code 2')
  writeFileSync(join(root, 'code'), '0')
  await type(pty, '/setup --quick\r')
  await waitFor(pty, 'setup complete — starting session…')
  expect(readFileSync(join(root, 'ran'), 'utf8')).toBe('setup\nsetup --quick\n')
  rmSync(root, { recursive: true, force: true })
}, 60_000)

test("display.status_bar.fields from the profile picks the status line's segments (main's key)", async () => {
  const { pty } = await start(
    'status-fields',
    [{ text: 'Counted.' }],
    {},
    [120, 30],
    'display:\n  status_bar:\n    fields: [title]\n',
  )
  await waitFor(pty, '● ')
  await type(pty, 'count me\r')
  await waitFor(pty, 'Counted.')
  const status = (await text(pty)).split('\n').findLast(row => row.includes('● ')) ?? ''
  expect(status).not.toMatch(/\d+%/) // the context gauge is not listed
}, 60_000)

test('/mouse off is kept for the next launch (main saves display.mouse_tracking)', async () => {
  const first = await start('mouse-kept', [])
  await waitFor(first.pty, '● ')
  await type(first.pty, '/mouse off\r')
  await waitFor(first.pty, 'mouse tracking off')
  const config = join(first.world.home, 'config.yaml')
  for (const deadline = Date.now() + 10_000; !/mouse_tracking: '?off'?/.test(readFileSync(config, 'utf8'));) {
    if (Date.now() > deadline) throw new Error(readFileSync(config, 'utf8'))
    await Bun.sleep(50)
  }
  await first.pty.stop()
  const again = new Pty({ ...launchFor('new', first.world, [], [100, 30], {}), argv: NEW })
  ptys.push(again)
  await waitFor(again, '● ')
  // Tracking goes off once the profile is read (just after the first frame).
  for (const deadline = Date.now() + 10_000; (await again.mouseTracking()) !== 'none';) {
    if (Date.now() > deadline) throw new Error('mouse tracking stayed on after a launch with it off')
    await Bun.sleep(50)
  }
}, 60_000)

test("/statusbar indicator says and saves the busy indicator; a running turn shows main's kaomoji by default", async () => {
  const { pty, world } = await start('indicator', [{ text: 'slow answer '.repeat(60), chunk_delay: 0.05 }])
  await waitFor(pty, '● ')
  await type(pty, '/statusbar indicator\r')
  await waitFor(pty, 'indicator: kaomoji')
  await type(pty, 'go\r')
  const busy =
    (await waitFor(pty, 'ctrl+c to interrupt'))
      .split('\n')
      .find(row => row.includes('ctrl+c to interrupt')) ?? ''
  const kaomoji = [
    '(｡•́︿•̀｡)',
    '(◔_◔)',
    '(¬‿¬)',
    '( •_•)>⌐■-■',
    '(⌐■_■)',
    '(´･_･`)',
    '◉_◉',
    '(°ロ°)',
    '( ˘⌣˘)♡',
  ]
  const more = ['ヽ(>∀<☆)☆', '٩(๑❛ᴗ❛๑)۶', '(⊙_⊙)', '(¬_¬)', '( ͡° ͜ʖ ͡°)', 'ಠ_ಠ']
  expect([...kaomoji, ...more].some(face => busy.trimStart().startsWith(face))).toBe(true)
  await type(pty, '/statusbar indicator sparkles\r')
  await waitFor(pty, 'usage: /statusbar indicator [ascii|emoji|kaomoji|unicode]')
  await type(pty, '/indicator ascii\r') // main's retired name: the registry says what replaced it, nothing runs
  await waitFor(pty, '`/indicator` is now `/statusbar indicator`.')
  await type(pty, '/statusbar indicator ascii\r')
  await waitFor(pty, 'indicator → ascii')
  expect(readFileSync(join(world.home, 'config.yaml'), 'utf8')).toMatch(/tui_status_indicator: ascii/)
}, 60_000)

test('/verbose focus shows only the prompts and the answers', async () => {
  const { pty } = await start('focus', [
    { tool_calls: [{ name: 'terminal', arguments: { command: 'echo focus-tool-output' } }] },
    { text: 'The command printed its line.' },
  ])
  await waitFor(pty, '● ')
  await type(pty, 'run the command\r')
  expect(await waitFor(pty, 'The command printed its line.')).toContain('focus-tool-output')
  await type(pty, '/verbose focus\r')
  const focused = await waitFor(pty, 'focus view enabled — just your prompt and the final response')
  expect(focused).not.toContain('focus-tool-output')
  expect(focused).toContain('❯ run the command')
  await type(pty, '/verbose focus off\r')
  expect(await waitFor(pty, 'focus view disabled')).toContain('focus-tool-output')
}, 60_000)

test('a lone ? shows the quick help over the transcript; Backspace takes it away', async () => {
  const { pty } = await start('help', [])
  await waitFor(pty, '● ')
  pty.write('?')
  const help = await waitFor(pty, 'Common commands')
  expect(help).toContain('? quick help')
  expect(help).toMatch(/Ctrl\+F\s+find in this conversation/)
  pty.write('\x7f')
  await waitFor(pty, screen => !screen.includes('Common commands'))
}, 60_000)

test('on a short terminal the quick help keeps off the composer and the status line', async () => {
  const { pty } = await start('help-short', [], {}, [80, 12])
  await waitFor(pty, '● ')
  pty.write('?')
  const help = await waitFor(pty, 'Common commands')
  const rows = help.split('\n')
  // The draft and the status line are still the last rows drawn: the box is cut at the transcript's bottom.
  expect(rows.some(r => /^❯ \?\s*$/.test(r.trimEnd()))).toBe(true)
  expect(rows.some(r => r.startsWith('● '))).toBe(true)
}, 60_000)

test("the quick help speaks the profile's language with main's TUI pack", async () => {
  const { pty } = await start('help-de', [], {}, [100, 30], 'display:\n  language: de\n')
  await waitFor(pty, '● ')
  pty.write('?')
  const help = await waitFor(pty, 'Tastenkürzel')
  expect(help).toContain('? Schnellhilfe')
  expect(help).not.toContain('Common commands')
}, 60_000)

test('!command runs in a shell here and shows what it printed; a dangerous one is refused', async () => {
  const { pty, world } = await start('shell', [])
  await waitFor(pty, '● ')
  await type(pty, '!echo hello-from-the-shell; exit 4\r')
  const ran = await waitFor(pty, /· hello-from-the-shell\s*\n\s+exit 4/)
  expect(ran).toContain('❯ !echo hello-from-the-shell; exit 4')
  mkdirSync(join(world.work, 'build'))
  await type(pty, '!rm -rf build\r')
  await waitFor(pty, 'error: blocked: recursive delete. Use the agent for dangerous commands.')
  expect(existsSync(join(world.work, 'build'))).toBe(true)
  expect(existsSync(world.requests) ? readFileSync(world.requests, 'utf8') : '').not.toContain('hello-from')
}, 60_000)

test('/new asks first (the safe answer selected), a running turn is left running, and /new TITLE names it', async () => {
  const { pty, world } = await start('new-confirm', [
    { text: 'First answer.' },
    { text: 'A long answer that streams slowly.', chunk_delay: 0.5 },
    { text: 'Named answer.' },
  ])
  await waitFor(pty, '● ')
  await type(pty, 'hello\r')
  await waitFor(pty, 'First answer.')
  // The turn has ended (not just its text arrived): /new on a running turn does not ask.
  await waitFor(pty, /✓ [\d.]+s/)
  await type(pty, '/new\r')
  await waitFor(
    pty,
    /⚠ Start a new session\?[\s\S]*This ends the current conversation[\s\S]*▸ No, keep going/,
  )
  pty.write('\r')
  expect(await waitFor(pty, screen => !screen.includes('Start a new session?'))).toContain('First answer.')
  await type(pty, 'stream please\r')
  await waitFor(pty, 'A long')
  // While the turn runs the composer says what Enter does (display.busy_input_mode unset: main Ink queues).
  await waitFor(pty, /❯ +enter queues/)
  await type(pty, '/new\r')
  const kept = await waitFor(pty, 'the previous one keeps running in the background')
  expect(kept).not.toContain('Start a new session?')
  await type(pty, '/new Release notes\r')
  await waitFor(pty, 'Start a new session?')
  pty.write('y')
  await waitFor(pty, 'new session started')
  await type(pty, 'write them\r')
  await waitFor(pty, 'Named answer.')
  // The name is saved when the conversation is stored (its first turn.started), alongside the turn: wait until the
  // status line shows it (the row's `session.updated`), not merely the answer, before reading the row. A loaded
  // host read the row between the two and saw only the title derived from the message.
  await waitFor(pty, /^● fake-model.*Release notes\s*$/m)
  const titles = new Database(join(world.home, 'state.db'), { readonly: true })
    .query('SELECT title FROM sessions WHERE title IS NOT NULL')
    .all()
  expect(titles).toContainEqual({ title: 'Release notes' })
}, 60_000)

test('approvals.destructive_slash_confirm: false starts a new conversation without asking', async () => {
  const config = 'approvals:\n  destructive_slash_confirm: false\n'
  const { pty } = await start('new-noconfirm', [{ text: 'First answer.' }], {}, [100, 30], config)
  await waitFor(pty, '● ')
  await type(pty, 'hello\r')
  await waitFor(pty, 'First answer.')
  await type(pty, '/new\r')
  const fresh = await waitFor(pty, 'new session started')
  expect(fresh).not.toContain('Start a new session?')
  expect(fresh).not.toContain('First answer.')
}, 60_000)

test('/skin switches the look live and saves it; /theme says and sets light or dark', async () => {
  const { pty, world } = await start('skin', [])
  await waitFor(pty, '● ')
  await type(pty, '/skin\r')
  await waitFor(pty, 'skin: default')
  await type(pty, '/skin ares\r')
  await waitFor(pty, 'skin → ares')
  // The skin's prompt symbol and colour (ares: ⚔ in #F1E6CF) replace the default ❯.
  const prompt = async () => (await pty.screen()).styled.findLast(row => row.includes('⚔')) ?? ''
  const deadline = Date.now() + 20_000
  while (!(await prompt()).includes('fg=#f1e6cf')) {
    if (Date.now() > deadline) throw new Error(`no ares prompt: ${(await pty.screen()).styled.join('\n')}`)
    await Bun.sleep(50)
  }
  expect(readFileSync(join(world.home, 'config.yaml'), 'utf8')).toMatch(/skin: ares/)
  await type(pty, '/theme\r')
  await waitFor(pty, 'theme: auto')
  await type(pty, '/theme sepia\r')
  await waitFor(pty, 'usage: /theme [auto|light|dark]')
  await type(pty, '/theme light\r')
  await waitFor(pty, 'theme → light')
  expect(readFileSync(join(world.home, 'config.yaml'), 'utf8')).toMatch(/tui_theme: light/)
}, 60_000)

test("a skin file edited by hand repaints at once, as main's change watcher does; so does config.yaml, unless it does not read", async () => {
  const { pty, world } = await start('skin-edit', [], {}, [100, 30], 'display:\n  skin: mine\n')
  const skin = join(world.home, 'skins', 'mine.yaml')
  mkdirSync(join(world.home, 'skins'), { recursive: true })
  writeFileSync(skin, "name: mine\nbranding:\n  prompt_symbol: '✦'\n")
  await type(pty, '/skin\r') // the profile read once the file is there
  await waitFor(pty, /^✦ /m)
  // a person edits the skin in their editor: no command, no restart
  writeFileSync(skin, "name: mine\nbranding:\n  prompt_symbol: '◆'\n")
  await waitFor(pty, /^◆ /m)
  // and config.yaml: another skin by name
  const config = join(world.home, 'config.yaml')
  const good = readFileSync(config, 'utf8').replace('skin: mine', 'skin: ares')
  writeFileSync(config, good)
  await waitFor(pty, /^⚔ /m)
  // a slip while editing: config.yaml is not YAML for a while. What is on screen stays (the watcher reads it
  // within about two seconds of the edit; for four, the prompt must stay ares's, never fall back to the default ❯)
  writeFileSync(config, `${good}display: [unclosed\n`)
  for (const until = Date.now() + 4000; Date.now() < until; await Bun.sleep(100))
    expect(await text(pty)).toMatch(/^⚔ /m)
  writeFileSync(config, good.replace('skin: ares', 'skin: mine')) // fixed: read again
  await waitFor(pty, /^◆ /m)
}, 60_000)

test("main's Ink-only diagnostics: /fortune daily is stable, /mem, /heapdump writes a snapshot and its sidecar", async () => {
  const dumps = mkdtempSync(join(tmpdir(), 'tui-heapdumps-'))
  const { pty } = await start('ink-only', [], { HERMES_HEAPDUMP_DIR: dumps })
  await waitFor(pty, '● ')
  const told = /(?:🔮|🌟) [^\n]*\S/u
  await type(pty, '/fortune daily\r')
  const first = (await waitFor(pty, told)).match(told)?.[0] ?? ''
  await type(pty, '/fortune sometimes\r')
  await waitFor(pty, 'usage: /fortune [random|daily]')
  await type(pty, '/fortune daily\r')
  expect((await waitFor(pty, told)).match(told)?.[0]).toBe(first)
  await type(pty, '/mem\r')
  await waitFor(pty, /heap used\s+\d/)
  await type(pty, '/theme-info\r')
  await waitFor(pty, /Theme[\s\S]*HERMES_TUI_THEME[\s\S]*detected mode +dark[\s\S]*skin +default/)
  await type(pty, '/heapdump\r')
  expect(await waitFor(pty, `diagnostics: ${dumps}`, 60_000)).toContain(`heapdump: ${dumps}`)
  const written = readdirSync(dumps).toSorted()
  expect(written.map(name => name.replace(/^hermes-.*-manual/, 'X'))).toEqual([
    'X.diagnostics.json',
    'X.heapsnapshot',
  ])
  expect(JSON.parse(readFileSync(join(dumps, written[0] ?? ''), 'utf8')).trigger).toBe('manual')
  rmSync(dumps, { recursive: true, force: true })
}, 90_000)

const delegate = (goal: string) => ({ tool_calls: [{ name: 'delegate_task', arguments: { goal } }] })

test('a delegation three levels deep is drawn under its call and nested in the agents panel', async () => {
  const { pty } = await start(
    'nested',
    [
      { when: 'Map the project', ...delegate('Survey alpha') },
      { when: 'Survey alpha', ...delegate('Survey beta') },
      { when: 'Survey beta', ...delegate('Survey gamma') },
      { when: 'Survey gamma', text: 'Gamma holds 3 files.' },
      { when: 'Survey beta', text: 'Beta is done.' },
      { when: 'Survey alpha', text: 'Alpha is done.' },
      { when: 'Map the project', text: 'The survey runs in the background.' },
    ],
    {},
    [110, 40],
    'delegation:\n  max_spawn_depth: 3\n',
  )
  await waitFor(pty, '● ')
  await type(pty, 'Map the project.\r')
  // Once every child succeeded the tree folds into its call's row (designer SPEC §1.1); Ctrl+O opens it.
  await waitFor(pty, /✓ delegate_task {2}1 agent · all done · background/, 60_000)
  pty.write('\x0f')
  // Under the call: each level indented under the child that made it, every child done with its summary.
  const inline = await waitFor(
    pty,
    /✓ Survey alpha[\s\S]*✓ Survey beta[\s\S]*✓ Survey gamma[^\n]*\n[^\n]*Gamma holds 3/,
    60_000,
  )
  const rows = inline.split('\n')
  const column = (goal: string) => rows.find(r => r.includes(`✓ ${goal}`))?.indexOf('✓') ?? -1
  expect(column('Survey alpha')).toBeGreaterThan(0)
  expect(column('Survey beta')).toBeGreaterThan(column('Survey alpha'))
  expect(column('Survey gamma')).toBeGreaterThan(column('Survey beta'))
  expect(inline).toContain('Alpha is done.')
  await type(pty, '/agents\r')
  const panel = await waitFor(pty, /Agents[\s\S]*Survey alpha[\s\S]*Survey beta[\s\S]*Survey gamma/)
  const lines = panel.split('\n')
  const indent = (goal: string) =>
    lines.find(r => /[✓▌]  ?[^ ]? ?Survey/.test(r) && r.includes(goal))?.search(/[✓▌]/) ?? -1
  expect(indent('Survey beta')).toBeGreaterThan(indent('Survey alpha'))
  expect(indent('Survey gamma')).toBeGreaterThan(indent('Survey beta'))
  // The cursor walks depth first: alpha, then the child it made, then that child's.
  pty.write('\x1b[B')
  await waitFor(pty, /▌[^\n]*Survey beta/)
  pty.write('\x1b[B')
  await waitFor(pty, /▌[^\n]*Survey gamma/)
}, 90_000)

test('a skill credential reaches the profile without appearing on screen or in prompt history', async () => {
  const world = await makeWorld(
    'term-private-prompt',
    [
      { tool_calls: [{ name: 'skill_view', arguments: { name: 'demo-keyed' } }] },
      { text: 'Demo key was stored.' },
    ],
    '',
  )
  worlds.push(world)
  const dir = join(world.home, 'skills', 'demo-keyed')
  mkdirSync(dir, { recursive: true })
  writeFileSync(
    join(dir, 'SKILL.md'),
    [
      '---',
      'name: demo-keyed',
      'description: A test skill.',
      'required_environment_variables:',
      '  - name: DEMO_API_KEY',
      '    prompt: Enter your Demo API key',
      '---',
      '# Demo',
    ].join('\n'),
  )
  const pty = new Pty({ ...launchFor('new', world, [], [100, 30]), argv: NEW })
  ptys.push(pty)
  await waitFor(pty, '● ')
  await type(pty, 'load the demo skill\r')
  await waitFor(pty, 'Enter your Demo API key')
  const value = 'private-fixture'
  await type(pty, value)
  const shown = await waitFor(pty, /private-fixture|\*{15}/)
  pty.write('\r')
  const after = await waitFor(pty, 'Demo key was stored.')
  expect(readFileSync(join(world.home, '.env'), 'utf8')).toContain(value)
  const history = readFileSync(join(world.home, '.hermes_history'), 'utf8')
  expect(history).toContain('load the demo skill')
  expect(history).not.toContain(value)
  expect(shown).toContain('*'.repeat(value.length))
  expect(shown + after).not.toContain(value)
}, 60000)

test('an OpenTUI restart offers an unconfirmed input only to its own chat and waits for Alt+K', async () => {
  const world = await makeWorld('term-recover', [{ text: 'First answer.' }, { text: 'Recovered text.' }], '')
  worlds.push(world)
  const active = join(world.root, 'active.json')
  const launch = launchFor('new', world, [], [100, 30], { HERMES_TUI_ACTIVE_SESSION_FILE: active })
  const initial = new Pty({ ...launch, argv: NEW })
  ptys.push(initial)
  await waitFor(initial, '● ')
  await type(initial, 'store a chat\r')
  await waitFor(initial, 'First answer.')
  const { session_id: sid } = JSON.parse(readFileSync(active, 'utf8')) as { session_id: string }
  await initial.stop()
  ptys.pop()
  const dir = join(world.home, 'tui-pending-inputs')
  mkdirSync(dir, { recursive: true, mode: 0o700 })
  const record = (storedSid: string, words: string) => {
    const submissionId = crypto.randomUUID()
    const file = join(dir, submissionId + '.json')
    writeFileSync(
      file,
      JSON.stringify({
        submissionId,
        destination: { sid: storedSid, storedSid, profileHome: world.home },
        display: words,
        text: words,
        preparedText: words,
        createdAt: Date.now(),
        attempted: true,
      }),
      { mode: 0o600 },
    )
    return file
  }
  const mine = record(sid, 'waiting for review')
  const other = record('other-session', 'another chat')
  const resume = new Pty({ ...launch, argv: [...NEW, '--resume', sid] })
  ptys.push(resume)
  const screen = await waitFor(resume, '[unconfirmed · Alt+K retry] waiting for review')
  expect(screen).not.toContain('another chat')
  expect(screen).not.toContain('Recovered text.')
  await type(resume, 'next draft')
  resume.write('\x1bk')
  const recovered = await waitFor(resume, 'Recovered text.')
  expect(recovered.split('❯ waiting for review').length - 1).toBe(1)
  expect(recovered).toContain('next draft')
  expect(recovered).not.toContain('Alt+K')
  expect(existsSync(mine)).toBe(false)
  expect(existsSync(other)).toBe(true)
}, 60000)

test('typed resume of a compression segment opens its whole conversation', async () => {
  const { world, pty } = await start('resume-compressed', [{ text: 'Ready to switch.' }])
  await waitFor(pty, '● ')
  await type(pty, 'start here\r')
  await waitFor(pty, 'Ready to switch.')
  const db = new Database(join(world.home, 'state.db'))
  try {
    db.exec(`
      PRAGMA busy_timeout = 5000;
      BEGIN IMMEDIATE;
      INSERT INTO sessions(id,source,started_at,message_count,end_reason,parent_session_id)
      VALUES ('base-chat','cli',1,1,'compression',NULL), ('next-chat','cli',2,1,NULL,'base-chat');
      INSERT INTO messages(session_id,role,content,timestamp)
      VALUES ('base-chat','user','alpaca before compression',1), ('next-chat','assistant','otter after compression',2);
      COMMIT;
    `)
  } finally {
    db.close()
  }
  await type(pty, '/resume next-chat\r')
  const frame = await waitFor(pty, 'otter after compression')
  expect(frame).toContain('alpaca before compression')
  expect(frame).toContain('otter after compression')
  expect(frame).not.toContain('Ready to switch.')
}, 60_000)

test('typed model choice reaches a fresh chat before its first turn', async () => {
  const world = await makeWorld('model-typed', [{ text: 'A fresh answer.' }], '')
  worlds.push(world)
  const pty = new Pty(launchFor('new', world, [], [110, 30]))
  ptys.push(pty)
  const profile = join(world.home, 'config.yaml')
  const before = readFileSync(profile, 'utf8')
  await waitFor(pty, '● ')
  await type(pty, '/model trial-model --provider custom --reasoning low --session\r')
  const frame = await waitFor(pty, /from the next turn|no session/)
  expect(frame).toContain('from the next turn')
  await type(pty, 'try this\r')
  await waitFor(pty, 'A fresh answer.')
  const sent = readFileSync(world.requests, 'utf8')
  expect(sent).toMatch(/"model"\s*:\s*"trial-model"/)
  expect(sent).toMatch(/"reasoning_effort"\s*:\s*"low"/)
  expect(readFileSync(profile, 'utf8')).toBe(before)
}, 60000)
