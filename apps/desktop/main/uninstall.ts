/**
 * Settings > About > Uninstall (`ipc/features/uninstall.ts`), as `main`'s desktop-uninstall.ts and
 * main.ts `runDesktopUninstall` do it.
 *
 * The summary asks `hermes uninstall --gui-summary` (its last line is JSON; 8 s at most) and names
 * the bundle this running app would remove. Running an uninstall writes a cleanup script and starts
 * it detached: it waits (30 s at most) for this app's process to exit, since the app's backends run
 * from the code being removed and a running bundle cannot be deleted on macOS or Windows, then runs
 * `hermes uninstall <mode flags> --yes`, removes the bundle when there is one, and deletes itself.
 * The app quits 800 ms later, after the page has shown "Uninstalling…"; quitting stops every backend.
 *
 * What `main`'s fix history asks of this, each kept here:
 * - who owns removal comes from the build's install stamp, never from the backend or the page; only
 *   a self-managed install may run the cleanup, in any mode (32db27d63f);
 * - an install the OS, Nix or a package manager owns shows how to remove it, not an empty page; on
 *   Windows a fixed-URL button opens Apps settings (3d8ce003a4);
 * - an install another package manager owns is removed with that package manager (6aef8dfe87);
 * - macOS names the running bundle and its folder (73133c88c0);
 * - `APPIMAGE` inherited from another AppImage (a terminal, an editor) is never removed: only one this
 *   executable runs from (3b5c6eaf4f, `ownAppImage`).
 */

import { posix, win32 } from 'node:path'
import type { UninstallMode, UninstallResult, UninstallSummary } from '@hermes/desktop-ipc'
import { s } from '@hermes/desktop-ipc'
import type { JsonRecord } from '@hermes/desktop-ipc'
import { ownAppImage } from './appimage.ts'
import type { FeatureHandlers } from './handlers.ts'
import type { Located } from './locate.ts'
import type { Logger } from './log.ts'

/** Who owns removal (`main`'s `resolveInstallKind`); only `standard` may run the cleanup. */
export type InstallKind = 'nix' | 'bundled' | 'external' | 'standard'

export function installKind(stamp: JsonRecord | null): InstallKind {
  const { distribution, source, payload, updateMechanism } = stamp ?? {}
  if (distribution === 'nix' || source === 'nix') return 'nix'
  if (payload === 'bundled' || payload === 'light') return 'bundled'
  if (updateMechanism === 'external') return 'external'
  return 'standard'
}

/** How to remove an app this one may not remove itself (`main`'s `nativeRemovalInstructions`). */
export function nativeRemovalInstructions(
  kind: InstallKind,
  platform: string,
  appPath: string | null,
): string {
  if (kind === 'nix')
    return (
      'This Hermes desktop app was installed by Nix. Uninstall it the same way you installed it: ' +
      'remove hermes-agent from your flake or profile, then rebuild.'
    )
  if (kind === 'external')
    return (
      'Another package manager installed this Hermes desktop app. ' +
      'Uninstall it with that package manager, the same way you installed it.'
    )
  if (platform === 'win32') return 'To uninstall, go to Windows Settings → Apps → Installed apps.'
  if (platform === 'darwin') {
    const bundle = appPath === null ? 'the Hermes app' : posix.basename(appPath)
    const folder = appPath === null ? 'Applications' : posix.dirname(appPath)
    return `Quit the app and drag ${bundle} from ${folder} to the Trash.`
  }
  if (appPath !== null && /\.appimage$/i.test(appPath)) return `Delete the AppImage file at ${appPath}.`
  if (appPath !== null) return `Delete the app directory at ${appPath}.`
  return 'Delete the Hermes AppImage (or app directory) from wherever you saved it.'
}

/**
 * The bundle or folder of the running app (`main`'s `resolveRemovableAppPath`): the `.app` on macOS,
 * the install folder on Windows, on Linux the AppImage this executable runs from or an unpacked
 * `*-unpacked` folder. Null when none can be named with confidence (a tree run, a system package).
 */
export function removableAppPath(
  execPath: string,
  platform: string,
  env: Readonly<Record<string, string | undefined>>,
): string | null {
  if (execPath === '') return null
  const p = platform === 'win32' ? win32 : posix
  if (platform === 'darwin') {
    const bundle = p.dirname(p.dirname(p.dirname(execPath)))
    return bundle.endsWith('.app') ? bundle : null
  }
  const dir = p.dirname(execPath)
  if (platform === 'win32') return /[\\/](Hermes|hermes-desktop)$/i.test(dir) ? dir : null
  return ownAppImage(execPath, env) ?? (dir.endsWith('-unpacked') ? dir : null)
}

/** `hermes uninstall` for a mode (`main`'s `python -m hermes_cli.uninstall --mode`). */
export function uninstallArgs(mode: UninstallMode): readonly string[] {
  return mode === 'gui'
    ? ['uninstall', '--gui', '--yes']
    : mode === 'full'
      ? ['uninstall', '--full', '--yes']
      : ['uninstall', '--yes']
}

export interface ScriptInput {
  readonly pid: number
  readonly hermes: string
  readonly args: readonly string[]
  readonly hermesHome: string
  /** The bundle to remove after the uninstall, or null. */
  readonly appPath: string | null
}

/** One shell word: single quotes, an embedded one closed, escaped and reopened. */
const shellWord = (value: string): string => `'${value.replaceAll("'", `'\\''`)}'`
// cmd.exe has no escaping inside quotes; install paths never hold a quote.
const bare = (value: string): string => value.replaceAll('"', '')
const cmdWord = (value: string): string => `"${bare(value)}"`

/** The POSIX cleanup (`main`'s `buildPosixCleanupScript`). */
export function posixScript(input: ScriptInput): string {
  const q = shellWord
  return [
    '#!/usr/bin/env bash',
    'set -u',
    '# Wait (30 s at most) for the desktop app to exit: its backends run from the code being removed.',
    `pid=${Math.max(0, Math.trunc(input.pid))}`,
    'if [ "$pid" -gt 0 ]; then',
    '  for _ in $(seq 1 60); do',
    '    kill -0 "$pid" 2>/dev/null || break',
    '    sleep 0.5',
    '  done',
    'fi',
    `export HERMES_HOME=${q(input.hermesHome)}`,
    `${[input.hermes, ...input.args].map(q).join(' ')} || true`,
    ...(input.appPath === null ? [] : [`rm -rf ${q(input.appPath)} || true`]),
    'rm -f "$0" 2>/dev/null || true',
    '',
  ].join('\n')
}

/**
 * The Windows cleanup (`main`'s `buildWindowsCleanupScript`): `tasklist`'s exact PID filter with the
 * PID matched as a whole token (99 never matches 990), and a removal retried for ten seconds since
 * Windows lets go of a folder's handles lazily.
 */
export function windowsScript(input: ScriptInput): string {
  const q = cmdWord
  const lines = [
    '@echo off',
    'setlocal enableextensions',
    `set "HERMES_HOME=${bare(input.hermesHome)}"`,
    `set "PID=${Math.max(0, Math.trunc(input.pid))}"`,
    'set /a waited=0',
    ':waitloop',
    'tasklist /NH /FI "PID eq %PID%" 2>nul | findstr /r /c:" %PID% " >nul',
    'if %ERRORLEVEL% neq 0 goto waited_done',
    'set /a waited+=1',
    'if %waited% geq 60 goto waited_done',
    'timeout /t 1 /nobreak >nul',
    'goto waitloop',
    ':waited_done',
    `call ${[input.hermes, ...input.args].map(q).join(' ')}`,
  ]
  if (input.appPath !== null) {
    const app = q(input.appPath)
    lines.push(
      'set /a tries=0',
      ':rmloop',
      `if not exist ${app} goto rmdone`,
      `rmdir /s /q ${app} >nul 2>&1`,
      `if not exist ${app} goto rmdone`,
      'set /a tries+=1',
      'if %tries% geq 10 goto rmdone',
      'timeout /t 1 /nobreak >nul',
      'goto rmloop',
      ':rmdone',
    )
  }
  lines.push('del "%~f0"', '')
  return lines.join('\r\n')
}

const PROBE = s.looseObject({
  hermes_home: s.string(),
  agent_installed: s.boolean,
  gui_installed: s.boolean,
  source_built_artifacts: s.array(s.string()),
  packaged_app_paths: s.array(s.string()),
  userdata_dir: s.string(),
  userdata_exists: s.boolean,
  platform: s.string(),
})

type Details = Omit<UninstallSummary, 'codeRemovalAllowed' | 'nativeRemovalInstructions'>

/** The last line of `hermes uninstall --gui-summary`, or null when it is not the summary. */
export function parseProbe(stdout: string, runningAppPath: string | null): Details | null {
  const line =
    stdout
      .trim()
      .split('\n')
      .findLast(text => text.trim() !== '') ?? ''
  const parsed = s.parseJsonText(PROBE, line)
  if (!parsed.ok) return null
  const v = parsed.value
  return {
    hermesHome: v.hermes_home,
    agentInstalled: v.agent_installed,
    guiInstalled: v.gui_installed,
    sourceBuiltArtifacts: v.source_built_artifacts,
    packagedAppPaths: v.packaged_app_paths,
    userdataDir: v.userdata_dir,
    userdataExists: v.userdata_exists,
    platform: v.platform,
    runningAppPath,
    probe: 'cli',
  }
}

export interface UninstallDeps {
  readonly platform: NodeJS.Platform
  readonly packaged: boolean
  /** The build's `install-stamp.json`, or null (a tree run). */
  readonly stamp: JsonRecord | null
  readonly execPath: string
  readonly env: Readonly<Record<string, string | undefined>>
  readonly hermesHome: string
  readonly userData: string
  /** This app's process: the cleanup waits for it to exit. */
  readonly pid: number
  readonly locate: () => Located | null
  /** Runs `hermes` to the end (or until `timeoutMs`), with HERMES_HOME set; its stdout. */
  readonly run: (
    command: string,
    args: readonly string[],
    timeoutMs: number,
  ) => Promise<{ code: number | null; stdout: string }>
  /** Writes the cleanup script into the temp folder; its path. */
  readonly writeScript: (name: string, text: string) => string
  /** Starts the script detached from the app (it outlives it). */
  readonly spawnDetached: (command: string, args: readonly string[]) => void
  /** True when a window holds unsaved edits (it is shown and asked to review them). */
  readonly protectEdits: () => boolean
  readonly quit: () => void
  readonly openAppsSettings: () => Promise<void>
  readonly log: Logger
  readonly now?: () => number
  readonly setTimeout?: (fn: () => void, ms: number) => void
}

const SUMMARY_TIMEOUT_MS = 8000
const QUIT_DELAY_MS = 800

export class Uninstaller {
  readonly #deps: UninstallDeps
  readonly #kind: InstallKind

  constructor(deps: UninstallDeps) {
    this.#deps = deps
    this.#kind = installKind(deps.stamp)
  }

  get codeRemovalAllowed(): boolean {
    return this.#kind === 'standard'
  }

  handlers(): Pick<FeatureHandlers, 'uninstall.summary' | 'uninstall.run' | 'uninstall.openAppsSettings'> {
    return {
      'uninstall.summary': () => this.summary(),
      'uninstall.run': ({ mode }) => this.run(mode),
      'uninstall.openAppsSettings': async () => {
        if (!this.codeRemovalAllowed && this.#deps.platform === 'win32') await this.#deps.openAppsSettings()
        return null
      },
    }
  }

  #appPath(): string | null {
    return removableAppPath(this.#deps.execPath, this.#deps.platform, this.#deps.env)
  }

  #fallback(): Details {
    const located = this.#deps.locate()
    return {
      hermesHome: this.#deps.hermesHome,
      agentInstalled: located !== null && located.source !== 'bundle',
      guiInstalled: true,
      sourceBuiltArtifacts: [],
      packagedAppPaths: [],
      userdataDir: this.#deps.userData,
      userdataExists: true,
      platform: this.#deps.platform,
      runningAppPath: this.#appPath(),
      probe: 'fallback',
    }
  }

  async #probe(): Promise<Details> {
    const hermes = this.#deps.locate()?.command ?? null
    if (hermes === null) return this.#fallback()
    try {
      const { code, stdout } = await this.#deps.run(
        hermes,
        ['uninstall', '--gui-summary'],
        SUMMARY_TIMEOUT_MS,
      )
      return (code === 0 ? parseProbe(stdout, this.#appPath()) : null) ?? this.#fallback()
    } catch (error) {
      this.#deps.log.warn('uninstall', 'the uninstall summary did not run', { error: String(error) })
      return this.#fallback()
    }
  }

  async summary(): Promise<UninstallSummary> {
    const allowed = this.codeRemovalAllowed
    const details = allowed ? await this.#probe() : this.#fallback()
    return {
      ...details,
      codeRemovalAllowed: allowed,
      nativeRemovalInstructions: allowed
        ? null
        : nativeRemovalInstructions(this.#kind, details.platform, this.#appPath()),
    }
  }

  run(mode: UninstallMode): UninstallResult {
    const deps = this.#deps
    if (!this.codeRemovalAllowed)
      return {
        ok: false,
        error: 'externally-managed',
        message: 'This desktop install must be removed through its installer or package manager.',
      }
    const hermes = deps.locate()?.command ?? null
    if (hermes === null)
      return {
        ok: false,
        error: 'agent-missing',
        message: "Can't run the uninstaller: Hermes is not installed on this computer.",
      }
    // The app must be able to quit, or the cleanup would remove it while it runs.
    if (deps.protectEdits())
      return {
        ok: false,
        error: 'unsaved-edits',
        message: 'Save or discard your unsaved edits, then uninstall again.',
      }
    const found = this.#appPath()
    const appPath = deps.packaged ? found : null
    const input: ScriptInput = {
      pid: deps.pid,
      hermes,
      args: uninstallArgs(mode),
      hermesHome: deps.hermesHome,
      appPath,
    }
    const windows = deps.platform === 'win32'
    const stamp = (deps.now ?? Date.now)()
    let scriptPath: string
    try {
      scriptPath = windows
        ? deps.writeScript(`hermes-uninstall-${stamp}.cmd`, windowsScript(input))
        : deps.writeScript(`hermes-uninstall-${stamp}.sh`, posixScript(input))
    } catch (error) {
      return { ok: false, error: 'script-write-failed', message: String(error) }
    }
    try {
      if (windows) deps.spawnDetached(deps.env['ComSpec'] ?? 'cmd.exe', ['/c', scriptPath])
      else deps.spawnDetached('/bin/bash', [scriptPath])
    } catch (error) {
      return { ok: false, error: 'spawn-failed', message: String(error) }
    }
    deps.log.info('uninstall', 'handed the uninstall to a detached cleanup', {
      mode,
      script: scriptPath,
      bundle: appPath ?? 'none',
    })
    // The page shows "Uninstalling…" for a moment; quitting then stops the backends and exits.
    ;(deps.setTimeout ?? ((fn, ms) => void setTimeout(fn, ms)))(() => deps.quit(), QUIT_DELAY_MS)
    return { ok: true, mode, willRemoveAppBundle: appPath !== null, scriptPath }
  }
}
