/**
 * `/terminal-setup` writes the IDE's keybindings.json as main's does (ui-tui lib/terminalSetup.ts): every case
 * below runs against a scratch home through this terminal's code and, when main's TUI source is on this host
 * (HERMES_TUI_MAIN_DIR, the judge's copy), through main's own, and the two must agree on the answer, the words,
 * the file written and its backup. The same holds for which IDE a terminal is, the start-up hint, and the JSON
 * with comments reader over any text.
 */

import { expect, test } from 'bun:test'
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import fc from 'fast-check'
import { Strings } from '../../src/strings'
import {
  configure,
  configureDetected,
  detectIde,
  type Ide,
  settingsDir,
  setupHint,
  stripJsonComments,
  type Where,
} from '../../src/run/terminal-setup'

const MAIN_DIR = process.env['HERMES_TUI_MAIN_DIR'] ?? '/home/dev/workspaces/_refs/tmp/tui/main-copy/ui-tui'
const MAIN_FILE = join(MAIN_DIR, 'src', 'lib', 'terminalSetup.ts')

interface MainSetup {
  configureTerminalKeybindings(
    ide: Ide,
    o: { env: Where['env']; homeDir: string; platform: NodeJS.Platform },
  ): Promise<{ success: boolean; message: string; requiresRestart?: boolean }>
  configureDetectedTerminalKeybindings(o: {
    env: Where['env']
    homeDir: string
    platform: NodeJS.Platform
  }): Promise<{ success: boolean; message: string; requiresRestart?: boolean }>
  detectVSCodeLikeTerminal(env: Where['env']): Ide | null
  shouldPromptForTerminalSetup(o: {
    env: Where['env']
    homeDir: string
    platform: NodeJS.Platform
  }): Promise<boolean>
  stripJsonComments(content: string): string
}

const main: MainSetup | null = existsSync(MAIN_FILE) ? ((await import(MAIN_FILE)) as MainSetup) : null
const s = new Strings()
const scratch = mkdtempSync(join(tmpdir(), 'terminal-setup-'))
process.on('exit', () => rmSync(scratch, { recursive: true, force: true }))

const LEGACY = '\\\r\n'
const legacy = (key: string) => ({
  key,
  command: 'workbench.action.terminal.sendSequence',
  when: 'terminalFocus',
  args: { text: LEGACY },
})

/** A case: what keybindings.json holds first (null: no file), the platform, the environment, the IDE asked for. */
interface Case {
  readonly name: string
  readonly file: string | null
  readonly platform: NodeJS.Platform
  readonly env?: Where['env']
  readonly ide?: Ide
  readonly twice?: boolean
}

const CASES: readonly Case[] = [
  { name: 'no file yet', file: null, platform: 'linux' },
  { name: 'no file yet on a Mac (and Cmd+C copy)', file: null, platform: 'darwin' },
  {
    name: 'comments, trailing commas and a // inside a string survive as data',
    file: `// my bindings\n[\n  /* tabs */ { "key": "ctrl+tab", "command": "workbench.action.next", "args": { "text": "a // b" } },\n]\n`,
    platform: 'linux',
  },
  {
    name: "main's pre-CSI-u bindings are rewritten",
    file: JSON.stringify([legacy('shift+enter'), legacy('ctrl+enter'), legacy('cmd+enter')]),
    platform: 'linux',
  },
  {
    name: 'one legacy binding, the rest added',
    file: JSON.stringify([legacy('shift+enter')]),
    platform: 'darwin',
  },
  {
    name: 'a binding of the person on the same key and context is a conflict',
    file: JSON.stringify([{ key: 'cmd+z', command: 'undo', when: 'terminalFocus' }]),
    platform: 'linux',
  },
  {
    name: 'a global binding on the same key is a conflict',
    file: JSON.stringify([{ key: 'shift+enter', command: 'editor.action.insertLineAfter' }]),
    platform: 'linux',
  },
  {
    name: 'the same key outside the terminal is no conflict',
    file: JSON.stringify([{ key: 'cmd+z', command: 'undo', when: '!terminalFocus' }]),
    platform: 'linux',
  },
  {
    name: "Mac Cmd+C over a terminal selection: the person's own copy in the terminal conflicts",
    file: JSON.stringify([
      { key: 'cmd+c', command: 'workbench.action.terminal.copySelection', when: 'terminalFocus' },
    ]),
    platform: 'darwin',
  },
  { name: 'set up already', file: null, platform: 'linux', twice: true },
  { name: 'not a list', file: '{"key": "x"}', platform: 'linux' },
  { name: 'not JSON at all', file: '[ { "key": ', platform: 'linux' },
  { name: 'over SSH it refuses', file: null, platform: 'linux', env: { SSH_CONNECTION: '1 2 3 4' } },
  { name: 'Windows without APPDATA has no settings folder', file: null, platform: 'win32' },
  { name: 'Cursor by name', file: null, platform: 'linux', ide: 'cursor' },
  {
    name: 'auto finds Windsurf',
    file: null,
    platform: 'linux',
    env: { VSCODE_GIT_ASKPASS_MAIN: '/x/Windsurf/askpass' },
  },
  {
    name: 'auto finds nothing outside an IDE',
    file: null,
    platform: 'linux',
    env: { TERM_PROGRAM: 'ghostty' },
  },
]

const NOW = new Date('2026-12-19T10:00:00.000Z')

/** Run one case in a fresh home: the answer (home as `$HOME`), the file after, and its backups' contents. */
async function run(c: Case, side: 'ours' | 'main', n: number) {
  const home = join(scratch, `${side}-${n}`)
  mkdirSync(home, { recursive: true })
  const env = { TERM_PROGRAM: 'vscode', ...c.env }
  const where: Where = { env, platform: c.platform, home }
  const dir = c.platform === 'win32' ? null : settingsDir(c.ide ?? detectIde(env) ?? 'vscode', where)
  if (dir !== null && c.file !== null) {
    mkdirSync(dir, { recursive: true })
    writeFileSync(join(dir, 'keybindings.json'), c.file)
  }
  const once = async () => {
    if (side === 'ours') {
      const done = c.ide ? await configure(c.ide, where, s, NOW) : await configureDetected(where, s, NOW)
      return { ok: done.ok, message: done.message, restart: done.restart }
    }
    if (main === null) throw new Error('no main')
    const o = { env, homeDir: home, platform: c.platform }
    const done = c.ide
      ? await main.configureTerminalKeybindings(c.ide, o)
      : await main.configureDetectedTerminalKeybindings(o)
    return { ok: done.success, message: done.message, restart: done.requiresRestart === true }
  }
  let answer = await once()
  if (c.twice) answer = await once()
  const file = dir === null ? null : join(dir, 'keybindings.json')
  const backups =
    dir === null || !existsSync(dir)
      ? []
      : readdirSync(dir)
          .filter(name => name.startsWith('keybindings.json.backup.'))
          .map(name => readFileSync(join(dir, name), 'utf8'))
  return {
    answer: { ...answer, message: answer.message.replaceAll(home, '$HOME') },
    written: file !== null && existsSync(file) ? readFileSync(file, 'utf8') : null,
    backups,
  }
}

test.each(CASES.map((c, i) => [c.name, c, i] as const))('%s', async (_name, c, i) => {
  const ours = await run(c, 'ours', i)
  // the backup holds the file as it was, and only a file that changed is backed up
  if (ours.backups.length > 0) expect(ours.backups).toEqual([c.file ?? ''])
  if (ours.written !== null && ours.answer.ok && ours.answer.restart)
    expect(Array.isArray(JSON.parse(ours.written))).toBe(true)
  if (main !== null) expect(ours).toEqual(await run(c, 'main', i))
})

test("main's words for the common cases, spelled out (so a host without main's copy still checks them)", async () => {
  const fresh = await run({ name: 'fresh', file: null, platform: 'linux' }, 'ours', 900)
  expect(fresh.answer).toEqual({
    ok: true,
    message: 'Added 5 VS Code terminal keybindings in $HOME/.config/Code/User/keybindings.json',
    restart: true,
  })
  expect(JSON.parse(fresh.written ?? '[]')).toContainEqual({
    key: 'cmd+enter',
    command: 'workbench.action.terminal.sendSequence',
    when: 'terminalFocus',
    args: { text: '\x1b[13;9u' },
  })
  const migrated = await run(CASES[3] as Case, 'ours', 901)
  expect(migrated.answer.message).toBe(
    'Added 2 VS Code terminal keybindings, migrated 3 legacy bindings to CSI u encoding in $HOME/.config/Code/User/keybindings.json',
  )
  const again = await run(CASES[9] as Case, 'ours', 902)
  expect(again.answer).toEqual({
    ok: true,
    message: 'VS Code terminal keybindings already configured.',
    restart: false,
  })
  const clash = await run(CASES[5] as Case, 'ours', 903)
  expect(clash.answer.message).toBe(
    'Existing terminal keybindings would conflict in $HOME/.config/Code/User/keybindings.json: cmd+z',
  )
  expect(clash.written).toBe(CASES[5]?.file ?? '')
  const ssh = await run(CASES[12] as Case, 'ours', 904)
  expect(ssh.answer.message).toBe(
    'VS Code terminal setup must be run on the local machine, not inside an SSH session.',
  )
})

test('with no home folder known, nothing is written anywhere relative to where this runs', async () => {
  const where: Where = { env: { TERM_PROGRAM: 'vscode' }, platform: 'linux', home: '' }
  expect(settingsDir('vscode', where)).toBeNull()
  const done = await configure('vscode', where, s, NOW)
  expect(done).toEqual({
    ok: false,
    message: 'Could not determine VS Code settings path on this platform.',
    restart: false,
  })
  expect(existsSync('.config')).toBe(false)
})

const ENVS: readonly Where['env'][] = [
  {},
  { TERM_PROGRAM: 'vscode' },
  { VSCODE_GIT_IPC_HANDLE: '/run/x.sock' },
  { CURSOR_TRACE_ID: 'abc', TERM_PROGRAM: 'vscode' },
  { VSCODE_GIT_ASKPASS_MAIN: '/Applications/Cursor.app/askpass.sh' },
  { VSCODE_GIT_ASKPASS_MAIN: '/opt/Windsurf/askpass.sh', TERM_PROGRAM: 'vscode' },
  { TERM_PROGRAM: 'vscode', SSH_TTY: '/dev/pts/1' },
  { TERM_PROGRAM: 'iTerm.app' },
]

test('which IDE a terminal is, and whether the start-up hint shows, as main decides', async () => {
  expect(ENVS.map(detectIde)).toEqual([
    null,
    'vscode',
    'vscode',
    'cursor',
    'cursor',
    'windsurf',
    'vscode',
    null,
  ])
  for (const [n, env] of ENVS.entries()) {
    const home = join(scratch, `hint-${n}`)
    const where: Where = { env, platform: 'linux', home }
    const before = await setupHint(where)
    if (main !== null) {
      expect(detectIde(env)).toBe(main.detectVSCodeLikeTerminal(env))
      expect(before !== null).toBe(
        await main.shouldPromptForTerminalSetup({ env, homeDir: home, platform: 'linux' }),
      )
    }
    const ide = detectIde(env)
    if (ide === null || env['SSH_TTY']) {
      expect(before).toBeNull()
      continue
    }
    expect(before).toBe(ide)
    await configure(ide, where, s, NOW)
    expect(await setupHint(where)).toBeNull() // set up: no hint
  }
})

test('the JSON-with-comments reader reads any text as main does', () => {
  const pieces = ['"', '\\', '/', '*', '//', '/*', '*/', ',', ']', '}', '\n', ' ', 'a', '[', '{', ':', '1']
  fc.assert(
    fc.property(fc.array(fc.constantFrom(...pieces), { maxLength: 40 }), parts => {
      const text = parts.join('')
      if (main !== null) expect(stripJsonComments(text)).toBe(main.stripJsonComments(text))
      else expect(stripJsonComments(text).length).toBeLessThanOrEqual(text.length)
    }),
    { numRuns: 2000 },
  )
})
