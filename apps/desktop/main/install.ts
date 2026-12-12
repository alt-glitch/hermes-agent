/**
 * The first-run install of the Hermes runtime, run with the installer `pm` ships
 * (`packaging/install.sh`; `install.ps1` on Windows) through its stage protocol:
 *
 *   install.sh --manifest                      -> {"protocol_version":1,"stages":[{name,title,category,needs_user_input}]}
 *   install.sh --stage NAME --json --non-interactive ...
 *                                              -> its output, then one line {"ok","stage","skipped","reason"?}
 *
 * Stages that need the user (API keys, the gateway service) are skipped by the installer itself
 * under `--non-interactive`; the onboarding screens take those over. One install runs at a time;
 * each stage is a child in the registry (its own process group), so a quit or a cancel stops it
 * and everything it started.
 *
 *   idle -> running -> done | failed | cancelled, and from failed or cancelled back to running.
 */

import { join } from 'node:path'
import type { Readable } from 'node:stream'
import { stripVTControlCharacters } from 'node:util'
import type { HandlersOf, InstallLine, InstallStage, InstallStatus } from '@hermes/desktop-ipc'
import { s } from '@hermes/desktop-ipc'
import type { JsonRecord } from '@hermes/desktop-ipc'
import type { runtimeChannels } from '../ipc/features/runtime.ts'
import type { ChildRegistry } from './children.ts'
import { SpawnRefused } from './children.ts'
import type { Logger } from './log.ts'

/** How to run the installer: the program and the arguments before the installer's own. */
export interface Installer {
  readonly command: string
  readonly prefix: readonly string[]
}

export interface InstallDeps {
  readonly children: ChildRegistry
  readonly log: Logger
  readonly installer: () => Installer | null
  readonly installDir: string
  readonly hermesHome: string
  /** The commit and branch this build pins the install to (the install stamp), when it does. */
  readonly pin: { readonly commit: string | null; readonly branch: string | null }
  readonly env: NodeJS.ProcessEnv
  readonly onStatus: (status: InstallStatus) => void
  readonly onLine: (line: InstallLine) => void
}

const STAGE_TIMEOUT_MS = 30 * 60_000
const MAX_LINE = 1 << 20

/** A pipe chunk can end inside a UTF-8 character, escape sequence or JSON frame.
 * Bound the unfinished line, not the number of progress lines before the result. */
function readLines(pipe: Readable | null | undefined, accept: (raw: string) => void): void {
  if (!pipe) return
  let pending = ''
  const finish = () => {
    if (pending) accept(pending)
    pending = ''
  }
  pipe.setEncoding('utf8')
  pipe.on('data', (chunk: string) => {
    let start = 0
    for (let end = chunk.indexOf('\n'); end >= 0; end = chunk.indexOf('\n', start)) {
      if (pending.length <= MAX_LINE) pending += chunk.slice(start, end)
      finish()
      start = end + 1
    }
    if (pending.length <= MAX_LINE) pending += chunk.slice(start)
  })
  pipe.once('end', finish)
}

/** Keep the last progress redraw, including when a Windows line ends in CRLF. */
function cleanLine(raw: string): string {
  const frame = raw.split('\r').findLast(part => part !== '') ?? ''
  return stripVTControlCharacters(frame).trimEnd()
}

interface Frame {
  readonly ok: boolean
  readonly skipped: boolean
  readonly reason: string | null
}

/** The installer's stage list from `--manifest` output, or null when it is not one. */
export function parseManifest(stdout: string): readonly InstallStage[] | null {
  const value = lastJson(stdout)
  const stages = value?.['stages']
  if (value?.['protocol_version'] !== 1 || !Array.isArray(stages) || stages.length === 0) return null
  const out: InstallStage[] = []
  for (const r of stages) {
    if (!s.isRecord(r)) return null
    if (typeof r['name'] !== 'string' || !/^[a-z0-9-]{1,64}$/.test(r['name'])) return null
    out.push({
      name: r['name'],
      title: typeof r['title'] === 'string' ? r['title'] : r['name'],
      category: typeof r['category'] === 'string' ? r['category'] : 'runtime',
      needsUserInput: r['needs_user_input'] === true,
      state: 'pending',
      reason: null,
    })
  }
  return out
}

/** The result line a `--stage NAME --json` run ends with, or null when it printed none. */
export function parseFrame(stdout: string, stage: string): Frame | null {
  const value = lastJson(stdout)
  if (value === null || value['stage'] !== stage || typeof value['ok'] !== 'boolean') return null
  return {
    ok: value['ok'],
    skipped: value['skipped'] === true,
    reason: typeof value['reason'] === 'string' ? cleanLine(value['reason']) : null,
  }
}

function lastJson(stdout: string): JsonRecord | null {
  const text = stdout
    .trim()
    .split('\n')
    .map(line => line.trim())
    .findLast(line => line.startsWith('{'))
  if (text === undefined) return null
  const parsed = s.parseJsonText(s.jsonObject, text)
  return parsed.ok ? parsed.value : null
}

export class RuntimeInstaller {
  readonly #deps: InstallDeps
  #status: InstallStatus = { state: 'idle' }
  #run: Promise<InstallStatus> | null = null
  #cancelled = false
  #current: { kill(signal: 'SIGTERM' | 'SIGKILL'): void } | null = null

  constructor(deps: InstallDeps) {
    this.#deps = deps
  }

  get status(): InstallStatus {
    return this.#status
  }

  /** Starts an install, or joins the one running. Resolves with how it ended. */
  install(): Promise<InstallStatus> {
    this.#run ??= this.#install().finally(() => {
      this.#run = null
    })
    return this.#run
  }

  cancel(): void {
    if (this.#run === null) return
    this.#cancelled = true
    this.#current?.kill('SIGTERM')
  }

  async #install(): Promise<InstallStatus> {
    this.#cancelled = false
    const installer = this.#deps.installer()
    if (installer === null) return this.#fail([], null, 'This build has no installer for Hermes Agent.')
    this.#set({ state: 'running', stages: [], current: null })
    const manifest = await this.#exec(installer, ['--manifest'], null)
    if (this.#cancelled) return this.#set({ state: 'cancelled', stages: [] })
    const listed = manifest.ok ? parseManifest(manifest.stdout) : null
    if (listed === null) {
      return this.#fail([], null, manifest.ok ? 'The installer did not list its stages.' : manifest.error)
    }
    let stages = listed
    const mark = (name: string, state: InstallStage['state'], reason: string | null = null): void => {
      stages = stages.map(stage => (stage.name === name ? { ...stage, state, reason } : stage))
    }
    for (const { name } of listed) {
      mark(name, 'running')
      this.#set({ state: 'running', stages, current: name })
      // oxlint-disable-next-line no-await-in-loop -- stages run in order, each after the last
      const result = await this.#exec(installer, this.#stageArgs(name), name)
      if (this.#cancelled) {
        mark(name, 'failed', 'cancelled')
        return this.#set({ state: 'cancelled', stages })
      }
      const frame = result.ok ? parseFrame(result.stdout, name) : null
      if (frame === null || !frame.ok) {
        const reason = frame?.reason ?? (result.ok ? `the ${name} stage reported no result` : result.error)
        mark(name, 'failed', reason)
        return this.#fail(stages, name, reason)
      }
      mark(name, frame.skipped ? 'skipped' : 'succeeded', frame.reason)
    }
    this.#deps.log.info('install', 'Hermes Agent installed', { dir: this.#deps.installDir })
    return this.#set({ state: 'done', stages })
  }

  #stageArgs(name: string): string[] {
    const { installDir, hermesHome, pin } = this.#deps
    const args = ['--stage', name, '--json', '--non-interactive', '--dir', installDir]
    args.push('--hermes-home', hermesHome)
    if (pin.branch !== null) args.push('--branch', pin.branch)
    if (pin.commit !== null) args.push('--commit', pin.commit)
    return args
  }

  async #exec(
    installer: Installer,
    args: readonly string[],
    stage: string | null,
  ): Promise<{ ok: true; stdout: string } | { ok: false; error: string }> {
    let child
    try {
      child = this.#deps.children.spawn(
        `installer ${stage ?? 'manifest'}`,
        installer.command,
        [...installer.prefix, ...args],
        { env: this.#deps.env, stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true, group: true },
      )
    } catch (error) {
      if (error instanceof SpawnRefused) return { ok: false, error: error.message }
      return { ok: false, error: `The installer could not start: ${String(error)}` }
    }
    this.#current = child.process
    let stdout = ''
    let lastErr = ''
    const forward = (stream: 'stdout' | 'stderr') => (raw: string) => {
      // An oversized frame cannot certify a stage or leave an older success in effect.
      if (stream === 'stdout' && raw.length > MAX_LINE) stdout = ''
      const line = raw.length > MAX_LINE ? '…' : cleanLine(raw)
      if (!line) return
      if (stream === 'stdout' && line.trimStart().startsWith('{')) {
        stdout = line
        if (stage !== null && parseFrame(line, stage)) return
      }
      if (stream === 'stderr') lastErr = line
      if (stage !== null) this.#deps.onLine({ stage, stream, line })
    }
    readLines(child.process.stdout, forward('stdout'))
    readLines(child.process.stderr, forward('stderr'))
    // 'exit' can come before the pipes are drained: a fast failing stage's last lines (the ones
    // that say why it failed) would be lost. Wait for both pipes to close as well.
    const drained = Promise.all(
      [child.process.stdout, child.process.stderr].map(
        stream =>
          new Promise<void>(resolve => {
            if (stream === null || stream === undefined || stream.closed) resolve()
            else stream.once('close', () => resolve())
          }),
      ),
    )
    let timer: ReturnType<typeof setTimeout> | undefined
    const timedOut = new Promise<'timeout'>(resolve => {
      timer = setTimeout(() => resolve('timeout'), STAGE_TIMEOUT_MS)
    })
    const code = await Promise.race([child.process.exited, timedOut])
    if (code !== 'timeout') await Promise.race([drained, new Promise(resolve => setTimeout(resolve, 2000))])
    clearTimeout(timer)
    this.#current = null
    if (code === 'timeout') {
      child.process.kill('SIGKILL')
      return { ok: false, error: `The ${stage ?? 'installer'} stage took longer than 30 minutes.` }
    }
    if (code !== 0) {
      const result = stage === null ? null : parseFrame(stdout, stage)
      const reason = result?.ok === false ? result.reason : null
      return { ok: false, error: reason || lastErr || `The installer exited with ${String(code)}.` }
    }
    return { ok: true, stdout }
  }

  #fail(stages: readonly InstallStage[], stage: string | null, reason: string): InstallStatus {
    this.#deps.log.warn('install', 'install failed', { stage, reason })
    return this.#set({ state: 'failed', stages, stage, reason })
  }

  #set(status: InstallStatus): InstallStatus {
    this.#status = status
    this.#deps.onStatus(status)
    return status
  }
}

/** The installer this build runs: an override, the one shipped in resources, or the tree's own. */
export function findInstaller(input: {
  readonly platform: NodeJS.Platform
  readonly override: string | null
  readonly resourcesPath: string | null
  readonly sourceRoot: string | null
  readonly exists: (path: string) => boolean
}): Installer | null {
  const name = input.platform === 'win32' ? 'install.ps1' : 'install.sh'
  const script =
    input.override ??
    [
      input.resourcesPath === null ? null : join(input.resourcesPath, name),
      input.sourceRoot === null ? null : join(input.sourceRoot, 'packaging', name),
    ].find((path): path is string => path !== null && input.exists(path)) ??
    null
  if (script === null) return null
  return input.platform === 'win32'
    ? { command: 'powershell.exe', prefix: ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', script] }
    : { command: '/bin/sh', prefix: [script] }
}

/** The commit a release build pins its first install to: the install stamp's, when it is real. */
export function pinOf(stamp: { readonly commit?: unknown } | null): InstallDeps['pin'] {
  const commit = stamp?.commit
  return typeof commit === 'string' && /^[0-9a-f]{40}$/.test(commit) && !/^0+$/.test(commit)
    ? { commit, branch: 'main' }
    : { commit: null, branch: null }
}

export function runtimeHandlers(
  installer: RuntimeInstaller,
  installed: () => void,
  bundled: () => boolean,
  log: Logger,
): HandlersOf<typeof runtimeChannels> {
  const install = async (): Promise<InstallStatus> => {
    const status = await installer.install()
    if (status.state === 'done') installed()
    return status
  }
  return {
    'runtime.status': () => installer.status,
    'runtime.install': install,
    'runtime.repair': async () => {
      if (bundled()) {
        log.warn('install', 'repair refused on a bundled build; repairing it means reinstalling the app')
        return { ok: false, error: 'bundled-immutable' }
      }
      log.info('install', 'repair requested: running the installer over the existing install')
      return { ok: true, status: await install() }
    },
    'runtime.cancel': () => installer.cancel(),
  }
}
