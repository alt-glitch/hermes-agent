/**
 * Where the `hermes` command can be, in the order the app tries the places. The first that
 * exists wins; none means Hermes is not installed and the first-run install is offered.
 *
 * An explicit `HERMES_DESKTOP_HERMES` comes first and is taken as given. The other places follow how `pm` lays an install out (`notes/plans/pm.md`, `src/pm/commands.py`
 * `launcher`, `src/pm/environments/bundle.py`):
 * - a bundle the app ships: `<resources>/agent-payload/bin/hermes` (`hermes.cmd` on Windows);
 * - a checkout pm set up: its launcher `<checkout>/.hermes/bin/hermes` (`hermes.cmd`);
 * - an install `main` made and pm has not yet taken over: `<checkout>/venv/bin/hermes`
 *   (`venv\Scripts\hermes.exe`);
 * - the launcher an installer published: `~/.local/bin/hermes` and `<home>/bin/hermes` (Windows:
 *   `<home>\bin\hermes.exe|.cmd`), which a Finder or Start-menu launch may not have on PATH.
 * PATH itself is never searched: an unrelated `hermes` there must not become the backend.
 */

import { existsSync } from 'node:fs'
import { posix, win32 } from 'node:path'
import type { Platform } from '@hermes/desktop-ipc'

export interface LocateInput {
  readonly platform: Platform
  /** `process.resourcesPath` of a packaged app, else null. */
  readonly resourcesPath: string | null
  /** `HERMES_DESKTOP_HERMES`: an explicit command (a Nix wrapper, the tests' stand-in). */
  readonly override: string | null
  /** `HERMES_DESKTOP_HERMES_ROOT`: a checkout to run instead of the installed one. */
  readonly overrideRoot: string | null
  /** The repository the app runs from when it is not packaged (a developer's tree), else null. */
  readonly sourceRoot: string | null
  /** The root Hermes home. */
  readonly hermesHome: string
  /** The user's home directory. */
  readonly home: string
  /**
   * `HERMES_DESKTOP_IGNORE_EXISTING`: skip installs made outside this Hermes home (the tree's own
   * and published launchers), to rehearse a first run on a machine that has Hermes.
   */
  readonly ignoreExisting?: boolean
  readonly exists?: (path: string) => boolean
}

export interface Located {
  readonly command: string
  /** Which rung found it, for the log and the boot screen. */
  readonly source: 'bundle' | 'override' | 'checkout' | 'source' | 'install' | 'launcher'
}

/** The default checkout an installer makes, and the one the first-run install writes. */
export const installDirOf = (hermesHome: string, platform: Platform): string =>
  (platform === 'win32' ? win32 : posix).join(hermesHome, 'hermes-agent')

export function candidates(input: LocateInput): readonly Located[] {
  const windows = input.platform === 'win32'
  const p = windows ? win32 : posix
  const launcher = windows ? 'hermes.cmd' : 'hermes'
  const inCheckout = (root: string): string[] => [
    p.join(root, '.hermes', 'bin', launcher),
    windows ? p.join(root, '.venv', 'Scripts', 'hermes.exe') : p.join(root, '.venv', 'bin', 'hermes'),
  ]
  const list: Located[] = []
  const add = (source: Located['source'], paths: readonly string[]): void => {
    for (const command of paths) list.push({ command, source })
  }
  if (input.override !== null) add('override', [input.override])
  if (input.resourcesPath !== null)
    add('bundle', [p.join(input.resourcesPath, 'agent-payload', 'bin', launcher)])
  if (input.overrideRoot !== null) add('checkout', inCheckout(input.overrideRoot))
  const outside = input.ignoreExisting !== true
  if (input.sourceRoot !== null && outside) add('source', inCheckout(input.sourceRoot))
  const install = installDirOf(input.hermesHome, input.platform)
  add('install', [
    p.join(install, '.hermes', 'bin', launcher),
    windows ? p.join(install, 'venv', 'Scripts', 'hermes.exe') : p.join(install, 'venv', 'bin', 'hermes'),
  ])
  if (!outside) return list
  add(
    'launcher',
    windows
      ? [p.join(input.hermesHome, 'bin', 'hermes.exe'), p.join(input.hermesHome, 'bin', 'hermes.cmd')]
      : [p.join(input.home, '.local', 'bin', 'hermes'), p.join(input.hermesHome, 'bin', 'hermes')],
  )
  return list
}

export function locateHermes(input: LocateInput): Located | null {
  const exists = input.exists ?? existsSync
  // An explicit command is taken as given: a missing one should fail loudly, not fall through.
  if (input.override !== null) return { command: input.override, source: 'override' }
  return candidates(input).find(candidate => exists(candidate.command)) ?? null
}
