/**
 * Every "open this outside the app" from a page (`shell.openExternal`, a guest's link), as `main`'s
 * external-open.ts and local-filesystem-path.ts do it:
 * - a web or mail address goes to the system browser; inside WSL to the Windows browser through
 *   `rundll32 url.dll,FileProtocolHandler` with the address as one argument (main #126939: `cmd
 *   start` split `?a=1&b=2` at the `&`), refused when it holds a quote, a space or a control character,
 *   and handed to the Linux opener when rundll32 cannot start;
 * - `//host/path` is a web address (`https:`), never a path;
 * - a bare local path (`/…`, `~/…`, `C:\…`, `\\server\…`; main hermes-agent 80946, 84361) opens with
 *   its application, except a file the OS would run, install or mount (an agent wrote the link: one
 *   click on `setup.exe` or `run.command` must not launch it), which is shown in its folder, as is any
 *   file the OS cannot open; a `file:` address is always shown in its folder;
 * - a path that does not exist answers false (nothing is asked of the OS), as does any other scheme
 *   (`javascript:`, a custom one).
 */

import { posix, win32 } from 'node:path'
import { fileURLToPath } from 'node:url'
import type { LogFields } from './log.ts'

const LOCAL_PATH = /^(?:\/(?!\/)|\/\/\/|~\/|[a-zA-Z]:[\\/]|\\\\)/
const PROTOCOL_RELATIVE = /^\/\/[^/\s]/
const WEB = new Set(['http:', 'https:', 'mailto:'])
// rundll32 gets the address as one argument: only quotes, spaces and control characters could split it.
// oxlint-disable-next-line no-control-regex -- control characters are exactly what is refused
const WSL_UNSAFE = /["\s\x00-\x1f\x7f]/

/** File types the OS runs, installs, mounts or hands to an interpreter when "opened" (main's list). */
const LAUNCHABLE = new Set(
  [
    '.exe .com .scr .pif .cpl .msc .msi .msp .mst .msix .msixbundle .appx .appxbundle .appinstaller',
    '.application .appref-ms .gadget .bat .cmd .ps1 .psm1 .psd1 .ps1xml .psc1 .vb .vbs .vbe .js .jse',
    '.ws .wsf .wsh .wsc .hta .chm .lnk .url .scf .inf .reg .settingcontent-ms .shs .shb .msu',
    '.app .pkg .mpkg .dmg .command .tool .terminal .workflow .action .scpt .scptd .applescript',
    '.prefpane .kext .saver .screensaver .webloc .term',
    '.desktop .appimage .run .bin .deb .rpm .snap .flatpak .flatpakref',
    '.sh .bash .zsh .fish .csh .ksh .py .pyw .pyz .pl .rb .php .jar .jnlp',
  ].flatMap(group => group.split(' ')),
)

export type OpenTarget =
  | { readonly kind: 'web'; readonly url: string }
  /** A bare path, opened with its application unless launchable. */
  | { readonly kind: 'path'; readonly path: string }
  /** A `file:` address, shown in its folder. */
  | { readonly kind: 'file'; readonly path: string }

/**
 * A path no link may name (main's rejectUnsafePathSyntax, hardening.ts:520): a NUL, or a Windows
 * device path (`\\?\…`, `\\.\…`, `GLOBALROOT\Device\…`) that reaches raw devices past the file system.
 */
export function isUnsafePath(path: string): boolean {
  if (path.includes('\0')) return true
  const normalized = path.replaceAll('\\', '/').toLowerCase()
  return (
    normalized.startsWith('//?/') ||
    normalized.startsWith('//./') ||
    normalized.startsWith('globalroot/device/') ||
    normalized.includes('/globalroot/device/')
  )
}

/** What `raw` names, or null for anything this opener refuses. */
export function openTarget(raw: string, platform: NodeJS.Platform): OpenTarget | null {
  const value = raw.trim()
  if (value === '' || isUnsafePath(value)) return null
  if (LOCAL_PATH.test(value)) return { kind: 'path', path: value }
  const absolute = PROTOCOL_RELATIVE.test(value) ? `https:${value}` : value
  let url: URL
  try {
    url = new URL(absolute)
  } catch {
    return null
  }
  if (url.protocol === 'file:') {
    try {
      const path = fileURLToPath(url, { windows: platform === 'win32' })
      return isUnsafePath(path) ? null : { kind: 'file', path }
    } catch {
      return null
    }
  }
  return WEB.has(url.protocol) ? { kind: 'web', url: url.toString() } : null
}

/** The extension the OS acts on for a name (Windows drops trailing dots and spaces and reads `name:stream` as `name`). */
function extensionOf(path: string, platform: NodeJS.Platform): string {
  const api = platform === 'win32' ? win32 : posix
  const base = api.basename(path.replace(/[\\/]+$/, ''))
  const name = (platform === 'win32' ? (base.split(':')[0] ?? '') : base).replace(/[. ]+$/, '').toLowerCase()
  return api.extname(name)
}

export interface PathFacts {
  /** The path with every link resolved, or null when it cannot be. */
  readonly real: string | null
  /** A regular file with an execute bit (POSIX). */
  readonly executableFile: boolean
}

/**
 * Opening `path` would run, install or mount it (main's isLaunchableLocalPath): a launchable
 * extension on its own name or on what it links to, or on POSIX an extensionless executable file.
 * An executable `.md` stays openable (WSL marks every file under /mnt/c executable).
 */
export function isLaunchable(path: string, platform: NodeJS.Platform, facts: PathFacts): boolean {
  const named = extensionOf(path, platform)
  const target = facts.real !== null && facts.real !== path ? extensionOf(facts.real, platform) : named
  if (LAUNCHABLE.has(named) || LAUNCHABLE.has(target)) return true
  if (platform === 'win32' || target !== '') return false
  return facts.executableFile
}

export const isUnsafeWslArgument = (url: string): boolean => WSL_UNSAFE.test(url)

export interface OpenerDeps {
  readonly platform: NodeJS.Platform
  /** Inside WSL2: web addresses go to the Windows browser. */
  readonly wsl: boolean
  readonly home: string
  readonly openExternal: (url: string) => Promise<void>
  /** Starts a program detached; `failed` runs if it could not start. */
  readonly spawnDetached: (command: string, args: readonly string[], failed: () => void) => void
  /** The OS opener: '' when it opened, else why not. */
  readonly openPath: (path: string) => Promise<string>
  readonly reveal: (path: string) => void
  /** `~` expanded, absolute, links resolved where they exist. */
  readonly resolve: (path: string) => Promise<string>
  /** null when nothing is there; facts otherwise. */
  readonly inspect: (path: string) => Promise<PathFacts | null>
  readonly log: (message: string, fields?: LogFields) => void
}

/** Opens `raw`; false when it was refused, missing or the OS could not take it. */
export async function openOutside(raw: string, deps: OpenerDeps): Promise<boolean> {
  const target = openTarget(raw, deps.platform)
  if (target === null) return false
  if (target.kind === 'web') {
    if (!deps.wsl) {
      try {
        await deps.openExternal(target.url)
        return true
      } catch (error) {
        deps.log('could not open the address', { error: String(error) })
        return false
      }
    }
    if (isUnsafeWslArgument(target.url)) {
      deps.log('refused a WSL hand-off: the address holds a quote, a space or a control character')
      return false
    }
    deps.spawnDetached('rundll32.exe', ['url.dll,FileProtocolHandler', target.url], () => {
      deps.log('rundll32 did not start; opening with the Linux opener')
      void deps
        .openExternal(target.url)
        .catch((error: unknown) => deps.log('could not open the address', { error: String(error) }))
    })
    return true
  }
  const path = await deps.resolve(target.path)
  const facts = await deps.inspect(path)
  if (facts === null) {
    deps.log('nothing to open there', { path })
    return false
  }
  if (target.kind === 'file' || isLaunchable(path, deps.platform, facts)) {
    deps.reveal(path)
    return true
  }
  const error = await deps.openPath(path)
  if (error !== '') {
    // An archive with no application on Windows, say: show it instead (main #53170).
    deps.log('could not open the file; showing it in its folder', { path, error })
    deps.reveal(path)
  }
  return true
}
