/**
 * Everything the app reads from its command line and environment, parsed once at entry into one
 * frozen value. Nothing else in the main process reads `process.argv` or `process.env`.
 */

import { readFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { posix, resolve, win32 } from 'node:path'
import { isProfileId } from '@hermes/desktop-ipc'
import type { Platform, ProfileId } from '@hermes/desktop-ipc'

export const DEEP_LINK_SCHEMES = ['hermes'] as const

export interface LaunchArgs {
  /** `--profile <name>`: the profile this launch opens. */
  readonly profile: ProfileId | null
  /** `--local`: ignore saved remote connections for this launch. */
  readonly local: boolean
  /** `--fresh-install`: show first-run onboarding as if nothing were set up. */
  readonly freshInstall: boolean
  /** A `hermes://` link the OS launched us with (Windows and Linux put it in argv). */
  readonly deepLink: string | null
}

export interface Startup {
  readonly platform: Platform
  readonly args: LaunchArgs
  readonly hermesHome: string
  /** `HERMES_DESKTOP_USER_DATA_DIR`: a private user-data dir (tests, fresh-install rehearsals). */
  readonly userDataDir: string | null
  /** `HERMES_DATA_DIR_SUFFIX`: appended to the default user-data and home dirs. */
  readonly dataDirSuffix: string
  /** `HERMES_DESKTOP_DEV_SERVER`: load the renderer from this URL instead of the bundle. */
  readonly devServer: string | null
  /** `HERMES_DESKTOP_HERMES`: the `hermes` command to run, overriding the search. */
  readonly hermesCommand: string | null
  /** `HERMES_DESKTOP_HERMES_ROOT`: a checkout whose launcher to run instead of the installed one. */
  readonly hermesRoot: string | null
  /** `HERMES_DESKTOP_DISABLE_GPU`: `1` turns the GPU off, `0` keeps it on whatever happens. */
  readonly gpu: 'off' | 'on' | null
  /** `HERMES_DESKTOP_RENDERER_ACCESSIBILITY`: overrides `desktop.renderer_accessibility`. */
  readonly rendererAccessibility: boolean | null
  /** `HERMES_DESKTOP_IGNORE_EXISTING`: look for Hermes only in this home (see `locate.ts`). */
  readonly ignoreExisting: boolean
  /** `HERMES_DESKTOP_INSTALLER`: the first-run installer script to run instead of the shipped one. */
  readonly installer: string | null
  /** `HERMES_DESKTOP_REMOTE_URL` and `_TOKEN`: dial this backend instead of a local one. */
  readonly remote: { readonly url: string; readonly token: string | null } | null
  readonly skipQuitConfirm: boolean
  readonly skipProtocolRegistration: boolean
  /**
   * The DevTools protocol port, open only on a tree run with a dev server (as in `main`): 9222, or
   * `HERMES_DESKTOP_CDP_PORT` (`off` closes it). A packaged build never opens it from the
   * environment; a packaged smoke test passes Chromium's own `--remote-debugging-port` instead.
   */
  readonly cdpPort: number | null
  /** `HERMES_DESKTOP_UPDATE_FEED`: an update feed directory URL that overrides the build's. */
  readonly updateFeed: string | null
  /** `HERMES_PORTAL_BASE_URL` (or `NOUS_PORTAL_BASE_URL`): where Hermes Cloud sign-in goes. */
  readonly portalUrl: string
  /**
   * Linux: the session bus notifications go over: `DBUS_SESSION_BUS_ADDRESS`, else the socket in
   * `XDG_RUNTIME_DIR` (or `/run/user/<uid>`). `ELECTRON_USE_UBUNTU_NOTIFIER` draws no buttons.
   */
  readonly notifications: { readonly bus: string; readonly buttons: boolean }
  /**
   * Linux inside WSL2 (`WSL_DISTRO_NAME`, `WSL_INTEROP`, or a Microsoft kernel): WSLg bridges clipboard
   * text but not images, so a pasted Windows screenshot is read through PowerShell (main's `IS_WSL`).
   */
  readonly wsl: boolean
}

/** The kernel's release string ('' when it cannot be read). */
const kernelRelease = (): string => {
  try {
    return readFileSync('/proc/sys/kernel/osrelease', 'utf8')
  } catch {
    // Not Linux, or /proc is not mounted: no kernel to name.
    return ''
  }
}

const flag = (value: string | undefined): boolean => value !== undefined && /^(1|true|yes|on)$/i.test(value)
/** `1/true/yes/on`, `0/false/no/off`, or null when unset or anything else. */
const tri = (value: string | undefined): boolean | null =>
  value === undefined
    ? null
    : /^(1|true|yes|on)$/i.test(value)
      ? true
      : /^(0|false|no|off)$/i.test(value)
        ? false
        : null
const text = (value: string | undefined): string | null => {
  const trimmed = value?.trim() ?? ''
  return trimmed === '' ? null : trimmed
}

export function parseArgs(argv: readonly string[]): LaunchArgs {
  let profile: ProfileId | null = null
  let deepLink: string | null = null
  let local = false
  let freshInstall = false
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i] ?? ''
    const value = arg.startsWith('--profile=')
      ? arg.slice('--profile='.length)
      : arg === '--profile'
        ? argv[++i]
        : undefined
    if (value !== undefined) {
      if (isProfileId(value)) profile = value
    } else if (arg === '--local') {
      local = true
    } else if (arg === '--fresh-install') {
      freshInstall = true
    } else if (DEEP_LINK_SCHEMES.some(scheme => arg.toLowerCase().startsWith(`${scheme}://`))) {
      deepLink = arg
    }
  }
  return { profile, local, freshInstall, deepLink }
}

/** The root Hermes home: `HERMES_HOME` (a profile dir names its parent), else the platform default. */
export function hermesHomeOf(env: NodeJS.ProcessEnv, platform: Platform, home: string): string {
  const paths = platform === 'win32' ? win32 : posix
  const explicit = text(env['HERMES_HOME'])
  if (explicit !== null) {
    const resolved = paths.resolve(explicit)
    const parent = paths.dirname(resolved)
    return paths.basename(parent).toLowerCase() === 'profiles' ? paths.dirname(parent) : resolved
  }
  const userData = text(env['HERMES_DESKTOP_USER_DATA_DIR'])
  if (userData !== null) return paths.join(paths.resolve(userData), 'hermes-home')
  const suffix = env['HERMES_DATA_DIR_SUFFIX'] ?? ''
  if (platform === 'win32') {
    const base = text(env['LOCALAPPDATA']) ?? win32.join(home, 'AppData', 'Local')
    return win32.join(base, 'hermes') + suffix
  }
  return posix.join(home, '.hermes') + suffix
}

const CDP_DEFAULT = 9222
const CDP_OFF = new Set(['0', 'off', 'false', 'no'])

export function cdpPortOf(env: NodeJS.ProcessEnv, packaged: boolean): number | null {
  if (packaged || text(env['HERMES_DESKTOP_DEV_SERVER']) === null) return null
  const requested = text(env['HERMES_DESKTOP_CDP_PORT'])
  if (requested === null) return CDP_DEFAULT
  if (CDP_OFF.has(requested.toLowerCase())) return null
  const port = Number(requested)
  return Number.isInteger(port) && port >= 1024 && port <= 65535 ? port : null
}

export function readStartup(
  argv: readonly string[],
  env: NodeJS.ProcessEnv,
  platform: NodeJS.Platform,
  packaged: boolean,
  home = homedir(),
  release: () => string = kernelRelease,
): Startup {
  if (platform !== 'darwin' && platform !== 'linux' && platform !== 'win32') {
    throw new Error(`Hermes desktop does not run on ${platform}`)
  }
  const remoteUrl = text(env['HERMES_DESKTOP_REMOTE_URL'])
  const userDataDir = text(env['HERMES_DESKTOP_USER_DATA_DIR'])
  return Object.freeze({
    platform,
    args: parseArgs(argv),
    hermesHome: hermesHomeOf(env, platform, home),
    userDataDir: userDataDir === null ? null : resolve(userDataDir),
    dataDirSuffix: env['HERMES_DATA_DIR_SUFFIX'] ?? '',
    devServer: text(env['HERMES_DESKTOP_DEV_SERVER']),
    hermesCommand: text(env['HERMES_DESKTOP_HERMES']),
    hermesRoot: text(env['HERMES_DESKTOP_HERMES_ROOT']),
    installer: text(env['HERMES_DESKTOP_INSTALLER']),
    ignoreExisting: flag(env['HERMES_DESKTOP_IGNORE_EXISTING']),
    gpu:
      tri(env['HERMES_DESKTOP_DISABLE_GPU']) === null
        ? null
        : tri(env['HERMES_DESKTOP_DISABLE_GPU'])
          ? 'off'
          : 'on',
    rendererAccessibility: tri(env['HERMES_DESKTOP_RENDERER_ACCESSIBILITY']),
    remote: remoteUrl === null ? null : { url: remoteUrl, token: text(env['HERMES_DESKTOP_REMOTE_TOKEN']) },
    skipQuitConfirm: flag(env['HERMES_DESKTOP_SKIP_QUIT_CONFIRM']),
    skipProtocolRegistration: flag(env['HERMES_DESKTOP_SKIP_PROTOCOL_REGISTRATION']),
    wsl:
      platform === 'linux' &&
      (text(env['WSL_DISTRO_NAME']) !== null ||
        text(env['WSL_INTEROP']) !== null ||
        /microsoft|wsl/i.test(release())),
    cdpPort: cdpPortOf(env, packaged),
    updateFeed: text(env['HERMES_DESKTOP_UPDATE_FEED']),
    portalUrl: (
      text(env['HERMES_PORTAL_BASE_URL']) ??
      text(env['NOUS_PORTAL_BASE_URL']) ??
      'https://portal.nousresearch.com'
    ).replace(/\/+$/, ''),
    notifications: {
      bus:
        text(env['DBUS_SESSION_BUS_ADDRESS']) ??
        `unix:path=${text(env['XDG_RUNTIME_DIR']) ?? `/run/user/${process.getuid?.() ?? 0}`}/bus`,
      buttons: env['ELECTRON_USE_UBUNTU_NOTIFIER'] === undefined,
    },
  })
}
