/**
 * What this computer looks like to an agent on another machine (`main`'s user-device/descriptor.ts):
 * the OS and its version, the POSIX shell `device.exec` runs (Git Bash on Windows), the start and temp
 * directories in that shell's path form, and whether cua-driver (computer use) is installed. The host's
 * facts come in through `DescriptorHost`, so every platform's branch is testable on any machine.
 */

import { execFileSync } from 'node:child_process'
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { arch, homedir, hostname, release, tmpdir, userInfo, version } from 'node:os'
import { join, win32 } from 'node:path'
import type { UserDeviceFacts } from '@hermes/desktop-ipc'

type DeviceOs = UserDeviceFacts['os']

export interface DescriptorHost {
  readonly platform: NodeJS.Platform
  readonly arch: string
  readonly hostname: string
  readonly username: string
  readonly home: string
  readonly tmpdir: string
  /** `os.release()`: the kernel or NT build. */
  readonly release: string
  /** `os.version()`: on Windows the product name ("Windows 10 Pro"). */
  readonly version: string
  readonly env: NodeJS.ProcessEnv
  readonly appVersion: string
  /** `<hermes home>/tools` (and `%LOCALAPPDATA%\hermes\tools` on Windows): where cua-driver and Git go. */
  readonly toolsDirs: readonly string[]
  readonly isFile: (file: string) => boolean
  readonly readdir: (dir: string) => string[]
  readonly readText: (file: string) => string
  readonly run: (file: string, args: readonly string[]) => string
  readonly findOnPath: (command: string) => string | null
}

/** A regular file is at `file` (false for a directory, a dead link or no access). */
export const isFile = (file: string): boolean => {
  try {
    return statSync(file).isFile()
  } catch {
    return false
  }
}

export function realDescriptorHost(
  partial: Pick<DescriptorHost, 'appVersion' | 'toolsDirs' | 'findOnPath'>,
): DescriptorHost {
  return {
    platform: process.platform,
    arch: arch(),
    hostname: hostname(),
    username: userInfo().username,
    home: homedir(),
    tmpdir: tmpdir(),
    release: release(),
    version: version(),
    env: process.env,
    isFile,
    readdir: dir => readdirSync(dir),
    readText: file => readFileSync(file, 'utf8'),
    run: (file, args) =>
      execFileSync(file, [...args], { encoding: 'utf8', timeout: 5000, windowsHide: true }),
    ...partial,
  }
}

export const deviceOs = (platform: NodeJS.Platform): DeviceOs =>
  platform === 'darwin' ? 'macos' : platform === 'win32' ? 'windows' : 'linux'

/** Windows 11 still names itself "Windows 10"; build 22000 and later is 11. */
function windowsVersion(host: DescriptorHost): string {
  const build = Number(host.release.split('.')[2] ?? 0)
  const product = (host.version || 'Windows').trim()
  const named = build >= 22000 ? product.replace(/^Windows 10\b/, 'Windows 11') : product
  return `${named} (build ${host.release})`
}

function macosVersion(host: DescriptorHost): string {
  try {
    return `macOS ${host.run('sw_vers', ['-productVersion']).trim()}`
  } catch {
    return `macOS (Darwin ${host.release})`
  }
}

function linuxVersion(host: DescriptorHost): string {
  let text: string
  try {
    text = host.readText('/etc/os-release')
  } catch {
    return `Linux ${host.release}`
  }
  const pretty = /^PRETTY_NAME=(.*)$/m.exec(text)?.[1] ?? ''
  return pretty.replace(/^["']|["']$/g, '').trim() || `Linux ${host.release}`
}

const VERSION_OF: Readonly<Record<DeviceOs, (host: DescriptorHost) => string>> = {
  linux: linuxVersion,
  macos: macosVersion,
  windows: windowsVersion,
}

/** Entries of `dir` starting with `prefix`, newest version first; [] when it cannot be read. */
const versioned = (host: DescriptorHost, dir: string, prefix: string): string[] => {
  let entries: string[]
  try {
    entries = host.readdir(dir)
  } catch {
    return []
  }
  return entries
    .filter(entry => entry.startsWith(prefix))
    .toSorted((a, b) => b.localeCompare(a, undefined, { numeric: true }))
}

/**
 * Git for Windows' git.exe in the places main looks (git-binary-candidates.ts): the Hermes-managed
 * copies, PortableGit, UGit's bundled ones, the standard installs; then git.exe on PATH.
 */
export function windowsGitCandidates(host: DescriptorHost): string[] {
  const local = host.env['LOCALAPPDATA'] ?? ''
  const programFiles = host.env['ProgramFiles'] || 'C:\\Program Files'
  const programFilesX86 = host.env['ProgramFiles(x86)'] || 'C:\\Program Files (x86)'
  const candidates: string[] = []
  if (local !== '') {
    const tools = win32.join(local, 'hermes', 'tools')
    candidates.push(...versioned(host, tools, 'git-').map(dir => win32.join(tools, dir, 'cmd', 'git.exe')))
    candidates.push(win32.join(local, 'hermes', 'git', 'cmd', 'git.exe'))
    candidates.push(win32.join(local, 'hermes', 'git', 'bin', 'git.exe'))
    const ugit = win32.join(local, 'UGit')
    candidates.push(
      ...versioned(host, ugit, 'app-').map(dir =>
        win32.join(ugit, dir, 'resources', 'app', 'git', 'cmd', 'git.exe'),
      ),
    )
  }
  candidates.push(win32.join(programFiles, 'Git', 'cmd', 'git.exe'))
  candidates.push(win32.join(programFilesX86, 'Git', 'cmd', 'git.exe'))
  if (local !== '') candidates.push(win32.join(local, 'Programs', 'Git', 'cmd', 'git.exe'))
  const onPath = host.findOnPath('git.exe')
  return onPath === null ? candidates : [...candidates, onPath]
}

/**
 * Git Bash beside the first Git found (`<root>\bin\bash.exe`). A bare `bash.exe` on PATH is never
 * taken: System32's is WSL, not Git Bash.
 */
export const windowsGitBash = (host: DescriptorHost): string | null =>
  windowsGitCandidates(host)
    .map(git => win32.join(win32.dirname(win32.dirname(git)), 'bin', 'bash.exe'))
    .find(bash => host.isFile(bash)) ?? null

/** Bash, never a bare `/bin/sh`: the backend's device scripts use `builtin`, `source` and arrays. */
const posixShell = (host: DescriptorHost): string | null =>
  ['/bin/bash', '/usr/bin/bash'].find(file => host.isFile(file)) ?? host.findOnPath('bash')

/** The executable `device.exec` spawns, or null (Windows without Git for Windows). */
export const deviceShell = (host: DescriptorHost): string | null =>
  deviceOs(host.platform) === 'windows' ? windowsGitBash(host) : posixShell(host)

/** `C:\Users\me` -> `/c/Users/me` on Windows (Git Bash's form); other paths unchanged. */
export function shellPath(nativePath: string, platform: NodeJS.Platform): string {
  if (platform !== 'win32') return nativePath
  const match = /^([A-Za-z]):[\\/]?(.*)$/.exec(nativePath)
  if (match === null) return nativePath.replaceAll('\\', '/')
  const rest = (match[2] ?? '').replaceAll('\\', '/').replace(/\/$/, '')
  return `/${(match[1] ?? '').toLowerCase()}${rest ? `/${rest}` : ''}`
}

const CUA_DRIVER_NAMES = ['cua-driver', 'cua-driver.exe']

/**
 * The newest Hermes-installed cua-driver under a tools dir, else one on PATH: the pinned copy wins, as
 * for the backend's own driver, since a stale one on PATH may predate the contract the backend speaks.
 */
export function findCuaDriver(host: DescriptorHost): string | null {
  for (const root of host.toolsDirs) {
    const found = versioned(host, root, 'cua-driver-')
      .flatMap(entry => CUA_DRIVER_NAMES.map(name => join(root, entry, name)))
      .find(file => host.isFile(file))
    if (found !== undefined) return found
  }
  return CUA_DRIVER_NAMES.map(name => host.findOnPath(name)).find(found => found !== null) ?? null
}

export interface DeviceFacts {
  readonly descriptor: UserDeviceFacts
  /** The shell to spawn (native path); null: commands cannot run. */
  readonly shell: string | null
  /** cua-driver's executable: its directory goes first on the command's PATH. */
  readonly cuaDriver: string | null
}

export function detectDeviceFacts(host: DescriptorHost, deviceId: string): DeviceFacts {
  const os = deviceOs(host.platform)
  const shell = deviceShell(host)
  const cuaDriver = findCuaDriver(host)
  return {
    shell,
    cuaDriver,
    descriptor: {
      device_id: deviceId,
      os,
      os_version: VERSION_OF[os](host),
      arch: host.arch,
      hostname: host.hostname,
      username: host.username,
      home: host.home,
      shell: shell ?? (os === 'windows' ? 'Git Bash (not installed)' : 'bash (not installed)'),
      shell_available: shell !== null,
      cwd: shellPath(host.home, host.platform),
      temp_dir: shellPath(host.tmpdir, host.platform),
      computer_use: cuaDriver !== null,
      app_version: host.appVersion,
    },
  }
}
