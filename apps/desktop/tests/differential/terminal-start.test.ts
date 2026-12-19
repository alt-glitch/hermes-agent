/**
 * What a local terminal starts (`main/workspace/terminal.ts` with `shell.ts`'s `resolveShell` and
 * `terminalEnv`) against `main`'s own `hermes:terminal:start` handler (electron/terminal-ipc.ts),
 * run here with Electron and node-pty replaced by recorders: the same shell file and flags, the
 * same starting folder and the same environment, over generated environments and folders.
 *
 * Shared on purpose: the PATH lookup (main's `findOnPath` is injected by its main.ts; both sides
 * get this one) and the app version. main reads `process.env` and `process.platform`, so each case
 * sets `process.env` and puts it back. Skipped unless HERMES_MAIN points at a `main` checkout.
 */

import { afterAll, expect, test } from 'bun:test'
import { plugin } from 'bun'
import fc from 'fast-check'
import { mkdirSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { ChildRegistry } from '../../main/children.ts'
import type { FromHost, ToHost } from '../../main/workspace/pty-protocol.ts'
import { onPath, resolveShell, terminalEnv } from '../../main/workspace/shell.ts'
import { Terminals } from '../../main/workspace/terminal.ts'
import { scratch, silent } from '../integration/fixtures/workspace.ts'

const MAIN = process.env['HERMES_MAIN']
const VERSION = '9.8.7'

type Handler = (event: unknown, payload: unknown) => Promise<unknown>
const handlers = new Map<string, Handler>()
interface Spawned {
  readonly file: string
  readonly args: string[]
  readonly cwd: string
  readonly env: Record<string, string>
}
/** What main's handler last handed node-pty. */
const seen: { spawned: Spawned | null } = { spawned: null }
const forget = (): void => {
  seen.spawned = null
}

plugin({
  name: 'main terminal stand-ins',
  setup(build) {
    build.module('electron', () => ({
      loader: 'object',
      exports: {
        app: { getPath: () => home, getVersion: () => VERSION },
        ipcMain: { handle: (channel: string, handler: Handler) => handlers.set(channel, handler) },
      },
    }))
    build.module('node-pty', () => ({
      loader: 'object',
      exports: {
        default: {
          spawn: (file: string, args: string[], options: { cwd: string; env: Record<string, string> }) => {
            seen.spawned = { file, args, cwd: options.cwd, env: options.env }
            return { pid: 1, onData: () => undefined, onExit: () => undefined, kill: () => undefined }
          },
        },
      },
    }))
  },
})

const dir = scratch('terminal-start-diff')
const home = join(dir, 'home')
mkdirSync(join(home, 'project', 'deep'), { recursive: true })
writeFileSync(join(home, 'project', 'notes.md'), 'notes\n')
symlinkSync(join(home, 'project'), join(home, 'linked'))
afterAll(() => rmSync(dir, { recursive: true, force: true }))

const folders = [
  join(home, 'project'),
  join(home, 'project', 'deep'),
  join(home, 'project', 'notes.md'),
  join(home, 'linked'),
  join(home, 'linked', 'deep'),
  join(home, 'project', 'gone'),
  join(home, 'project', '..', 'project', 'deep'),
  home,
]

const value = fc.oneof(
  fc.constant(''),
  fc.constantFrom('en_US.UTF-8', 'de_DE.UTF-8', 'C', 'UTF-8', '1', '0', 'dumb', 'xterm'),
)
const shellName = fc.constantFrom('', 'bash', 'sh', '/bin/bash', '/bin/sh', 'no-such-shell', '/nowhere/zsh')
const env = fc.record(
  {
    LANG: value,
    LC_CTYPE: value,
    SHELL: shellName,
    HERMES_DESKTOP_SHELL: shellName,
    NO_COLOR: value,
    FORCE_COLOR: value,
    COLORFGBG: value,
    TERM: value,
    npm_config_registry: value,
    NPM_CONFIG_REGISTRY: value,
    pnpm_config_store: value,
    MSYS_NO_PATHCONV: value,
  },
  { requiredKeys: [] },
)

const ours = async (vars: NodeJS.ProcessEnv, cwd: string | undefined) => {
  const posted: { start: Extract<ToHost, { type: 'start' }> | null } = { start: null }
  const children = new ChildRegistry(() => ({
    pid: 2,
    exited: new Promise(() => undefined),
    kill: () => undefined,
  }))
  const terminals = new Terminals({
    children,
    log: silent,
    home,
    launch: registry => {
      let receive: ((message: FromHost) => void) | null = null
      return {
        child: registry.spawn('fake host', 'host', [], {}),
        port: {
          onMessage: fn => {
            receive = fn
          },
          post: message => {
            if (message.type === 'kill') receive?.({ type: 'killed', id: message.id })
            if (message.type !== 'start') return
            posted.start = message
            receive?.({ type: 'started', id: message.id, pid: 3 })
          },
        },
      }
    },
    shell: () => resolveShell(vars, process.platform),
    env: () => terminalEnv(vars, process.platform, VERSION),
    output: () => undefined,
    exited: () => undefined,
  })
  await terminals.start(1, { cols: 80, rows: 24, ...(cwd === undefined ? {} : { cwd }) })
  await terminals.close()
  const { start } = posted
  if (start === null) throw new Error('no shell was started')
  const { file, args, cwd: at, env: shellEnv } = start
  return { file, args: [...args], cwd: at, env: { ...shellEnv } }
}

const theirs = async (vars: NodeJS.ProcessEnv, cwd: string | undefined): Promise<Spawned> => {
  const saved = process.env
  process.env = { ...vars }
  try {
    forget()
    const start = handlers.get('hermes:terminal:start')
    if (start === undefined) throw new Error('main registered no terminal start')
    const sender = { id: 1, isDestroyed: () => false, once: () => undefined, send: () => undefined }
    await start({ sender }, cwd === undefined ? {} : { cwd })
    const { spawned } = seen
    if (spawned === null) throw new Error('main spawned nothing')
    return spawned
  } finally {
    process.env = saved
  }
}

/** main's handlers, registered for one platform family. */
const registerMain = async (isWindows: boolean): Promise<void> => {
  const main = (await import(join(MAIN ?? '', 'apps/desktop/electron/terminal-ipc.ts'))) as {
    registerTerminalIpc: (deps: Record<string, unknown>) => unknown
  }
  main.registerTerminalIpc({
    isWindows,
    findOnPath: (name: string) => onPath(name, process.env, false),
    rememberLog: () => undefined,
    activeSshTerminalTarget: () => null,
    sshBinary: () => 'ssh',
    ensureBackend: async () => undefined,
    getSshConnectionState: () => undefined,
    gatewayTarget: () => 'local',
    ensureGatewayBackend: async () => undefined,
  })
}

const PATH = process.env['PATH'] ?? ''

test.skipIf(MAIN === undefined)(
  'a local terminal starts the shell main starts, where main starts it',
  async () => {
    await registerMain(false)
    await fc.assert(
      fc.asyncProperty(env, fc.option(fc.constantFrom(...folders), { nil: undefined }), async (vars, cwd) => {
        const all = { ...vars, PATH, HOME: home }
        expect(await ours(all, cwd)).toEqual(await theirs(all, cwd))
      }),
      { numRuns: 300 },
    )
  },
)

test.skipIf(MAIN === undefined)(
  'on Windows the shell gets main’s environment, MSYS guards included',
  async () => {
    await registerMain(true)
    await fc.assert(
      fc.asyncProperty(
        env,
        fc.option(fc.constantFrom('0', '1', '', '*'), { nil: undefined }),
        async (vars, excl) => {
          const all = {
            ...vars,
            ...(excl === undefined ? {} : { MSYS2_ARG_CONV_EXCL: excl }),
            PATH,
            HOME: home,
          }
          expect(terminalEnv(all, 'win32', VERSION)).toEqual((await theirs(all, undefined)).env)
        },
      ),
      { numRuns: 300 },
    )
  },
)
