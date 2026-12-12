/**
 * Running `git` and `gh`: every process through the child registry as the leader of its own
 * process group (so a hook's or an ssh transport's children stop with it), with a deadline after
 * which the group is killed, and its output capped. At quit the registry stops whatever is left.
 *
 * Two kinds of git run. A *read* (status, diffs, branches) happens on whatever project is open
 * without the user asking, so the repository's own programs are pinned off: hooks, fsmonitor,
 * pager and editor by `-c`, network transports refused, optional locks skipped, and the filter
 * drivers and configured hooks its local config names are discovered first and each pinned off
 * through `GIT_CONFIG_*`; when that discovery fails, the read does not run. A *change* (stage,
 * commit, push) is a user's click and keeps the repository's hooks, as a terminal git would.
 */

import { devNull } from 'node:os'
import type { ChildRegistry } from '../../children.ts'

export interface Ran {
  readonly code: number | null
  readonly stdout: string
  readonly stderr: string
  /** Killed at its deadline, or its output passed the cap. */
  readonly cut: boolean
}

export interface RunOptions {
  readonly cwd: string
  readonly env: NodeJS.ProcessEnv
  readonly timeoutMs: number
  readonly maxBytes: number
  readonly input?: string
}

const KILL_GRACE_MS = 2000

const closed = (stream: NodeJS.ReadableStream | null | undefined): Promise<void> =>
  stream === null || stream === undefined
    ? Promise.resolve()
    : new Promise(resolve => {
        stream.once('close', resolve)
        stream.once('end', resolve)
      })

/** Runs one tool to completion (or to its deadline); rejects only when it could not start. */
export async function run(
  children: ChildRegistry,
  label: string,
  command: string,
  args: readonly string[],
  options: RunOptions,
): Promise<Ran> {
  const child = children.spawn(label, command, args, {
    cwd: options.cwd,
    env: options.env,
    group: true,
    stdio: [options.input === undefined ? 'ignore' : 'pipe', 'pipe', 'pipe'],
    windowsHide: true,
  })
  const { process: proc } = child
  const out: Buffer[] = []
  const err: Buffer[] = []
  let bytes = 0
  let cut = false
  const stop = (): void => {
    cut = true
    proc.kill('SIGTERM')
    setTimeout(() => proc.kill('SIGKILL'), KILL_GRACE_MS).unref()
  }
  const collect = (into: Buffer[]) => (chunk: Buffer) => {
    if (cut) return
    bytes += chunk.length
    if (bytes > options.maxBytes) stop()
    else into.push(chunk)
  }
  proc.stdout?.on('data', collect(out))
  proc.stderr?.on('data', collect(err))
  if (options.input !== undefined) {
    // A failed read can exit before consuming a large listing. Discard
    // partial results, including EPIPE when the process has already exited.
    proc.stdin?.on('error', () => {
      cut = true
    })
    proc.stdin?.end(options.input)
  }
  const drained = Promise.all([closed(proc.stdout), closed(proc.stderr)])
  const deadline = setTimeout(stop, options.timeoutMs)
  const code = await proc.exited
  clearTimeout(deadline)
  // A grandchild that kept the pipes open must not hold the answer: give them a moment only.
  await Promise.race([drained, sleep(500)])
  proc.stdout?.destroy()
  proc.stderr?.destroy()
  if (proc.pid === undefined) throw new Error(`${command} could not be started.`)
  return {
    code,
    stdout: Buffer.concat(out).toString('utf8'),
    stderr: Buffer.concat(err).toString('utf8'),
    cut,
  }
}

const sleep = (ms: number): Promise<void> => new Promise(resolve => setTimeout(resolve, ms).unref())

/** The message of a failed change: git's own words, without its `fatal: ` / `error: ` prefix. */
export class GitError extends Error {}

export interface GitDeps {
  readonly children: ChildRegistry
  /** The environment children get (the app's, with the login shell's PATH once known). */
  readonly env: () => NodeJS.ProcessEnv
  readonly git: string
  readonly gh: string
}

// Every git run: plain output whatever the user's config, no pager, no editor waiting for input.
const PLAIN = [
  'color.ui=false',
  'core.quotePath=false',
  'core.pager=cat',
  'core.editor=true',
  'diff.suppressBlankEmpty=false',
]
// Automatic reads also run none of the repository's programs and never touch the network.
const READ = [
  ...PLAIN,
  'core.fsmonitor=false',
  'core.untrackedCache=false',
  `core.hooksPath=${devNull}`,
  'sequence.editor=true',
  'core.alternateRefsCommand=true',
  'diff.submodule=short',
  'protocol.allow=never',
]
const DISCOVER = String.raw`^(filter\..*\.(clean|smudge|process)|hook\..*\..*)$`
// Keys that would point git at another repository or carry config we did not choose.
const INHERITED =
  /^GIT_(DIR|WORK_TREE|INDEX_FILE|OBJECT_DIRECTORY|ALTERNATE_OBJECT_DIRECTORIES|NAMESPACE|CONFIG_COUNT|CONFIG_KEY_\d+|CONFIG_VALUE_\d+|CONFIG_PARAMETERS|EXTERNAL_DIFF|DIFF_OPTS|PAGER|EDITOR|SEQUENCE_EDITOR)$/

export const READ_TIMEOUT_MS = 30_000
export const WRITE_TIMEOUT_MS = 120_000
const MAX_BYTES = 32 * 1024 * 1024

export class Git {
  readonly #deps: GitDeps
  #version: Promise<boolean> | null = null

  constructor(deps: GitDeps) {
    this.#deps = deps
  }

  #env(extra: Readonly<Record<string, string>>): NodeJS.ProcessEnv {
    const env: NodeJS.ProcessEnv = { GIT_TERMINAL_PROMPT: '0', GCM_INTERACTIVE: 'never' }
    for (const [key, value] of Object.entries(this.#deps.env())) if (!INHERITED.test(key)) env[key] = value
    return { ...env, ...extra }
  }

  #run(
    cwd: string,
    config: readonly string[],
    args: readonly string[],
    env: NodeJS.ProcessEnv,
    timeoutMs: number,
    input?: string,
  ): Promise<Ran> {
    return run(
      this.#deps.children,
      `git ${args[0] ?? ''}`,
      this.#deps.git,
      [...config.flatMap(c => ['-c', c]), ...args],
      {
        cwd,
        env,
        timeoutMs,
        maxBytes: MAX_BYTES,
        ...(input === undefined ? {} : { input }),
      },
    )
  }

  /** GIT_CONFIG_COUNT, which carries the discovered pins, is read from git 2.31 on. */
  #supported(cwd: string): Promise<boolean> {
    this.#version ??= this.#run(cwd, [], ['--version'], this.#env({}), READ_TIMEOUT_MS).then(
      ran => {
        const match = /git version (\d+)\.(\d+)/.exec(ran.stdout)
        const ok =
          match !== null && (Number(match[1]) > 2 || (Number(match[1]) === 2 && Number(match[2]) >= 31))
        if (!ok) this.#version = null
        return ok
      },
      () => {
        this.#version = null
        return false
      },
    )
    return this.#version
  }

  /** The pins for the filter drivers and configured hooks this repository's own config names. */
  async #pins(cwd: string, base: NodeJS.ProcessEnv): Promise<Record<string, string> | null> {
    const found = await this.#run(
      cwd,
      READ,
      ['config', '--show-scope', '--name-only', '-z', '--includes', '--get-regexp', DISCOVER],
      { ...base, LC_ALL: 'C' },
      READ_TIMEOUT_MS,
    ).catch(() => null)
    if (found === null || found.cut || (found.code !== 0 && found.code !== 1)) return null
    const fields = found.stdout.split('\0')
    const pins: [string, string][] = []
    for (let i = 0; i + 1 < fields.length; i += 2) {
      const scope = fields[i] ?? ''
      const key = fields[i + 1] ?? ''
      if (scope !== 'local' && scope !== 'worktree') continue
      const filter = /^filter\.(.*)\.(?:clean|smudge|process)$/is.exec(key)
      if (filter !== null) {
        const name = filter[1] ?? ''
        for (const part of ['clean', 'smudge', 'process']) pins.push([`filter.${name}.${part}`, ''])
        pins.push([`filter.${name}.required`, 'false'])
      }
      const hook = /^hook\.(.*)\.[^.]*$/is.exec(key)
      if (hook !== null) pins.push([`hook.${hook[1] ?? ''}.enabled`, 'false'])
    }
    const env: Record<string, string> = { GIT_CONFIG_COUNT: String(pins.length) }
    for (const [index, [key, value]] of pins.entries()) {
      env[`GIT_CONFIG_KEY_${index}`] = key
      env[`GIT_CONFIG_VALUE_${index}`] = value
    }
    return env
  }

  /** An automatic read, with the repository's programs pinned off; null when it cannot be made safe or fails to start. */
  async read(
    cwd: string,
    args: readonly string[],
    timeoutMs = READ_TIMEOUT_MS,
    input?: string,
  ): Promise<Ran | null> {
    try {
      if (!(await this.#supported(cwd))) return null
      // check-ignore rejects literal pathspec mode. Its caller prefixes every
      // directory entry with ./ so even a leading colon is ordinary text.
      const base = this.#env({
        GIT_OPTIONAL_LOCKS: '0',
        GIT_NO_LAZY_FETCH: '1',
        GIT_LITERAL_PATHSPECS: args[0] === 'check-ignore' ? '0' : '1',
      })
      const pins = await this.#pins(cwd, base)
      if (pins === null) return null
      return await this.#run(cwd, READ, args, { ...base, ...pins }, timeoutMs, input)
    } catch {
      return null
    }
  }

  /** The output of a read that exited 0, or null. */
  async readOk(cwd: string, args: readonly string[]): Promise<string | null> {
    const ran = await this.read(cwd, args)
    return ran !== null && ran.code === 0 && !ran.cut ? ran.stdout : null
  }

  /** A change the user asked for; rejects with git's message when it fails. */
  async change(
    cwd: string,
    args: readonly string[],
    timeoutMs = WRITE_TIMEOUT_MS,
    input?: string,
  ): Promise<string> {
    const ran = await this.#run(cwd, PLAIN, args, this.#env({ GIT_LITERAL_PATHSPECS: '1' }), timeoutMs, input)
    if (ran.code === 0 && !ran.cut) return ran.stdout
    const said = (ran.stderr.trim() || ran.stdout.trim()).replace(/^(fatal|error): /gm, '')
    throw new GitError(
      ran.cut ? `git ${args[0]} took too long and was stopped.` : said || `git ${args[0]} failed.`,
    )
  }

  /** `gh` in the repository, with the usual install folders on PATH (a GUI launch has few). */
  async gh(cwd: string, args: readonly string[]): Promise<Ran> {
    const env = this.#env({ GH_PROMPT_DISABLED: '1', GH_NO_UPDATE_NOTIFIER: '1' })
    if (process.platform !== 'win32')
      env['PATH'] = ['/opt/homebrew/bin', '/usr/local/bin', '/usr/bin', env['PATH']].filter(Boolean).join(':')
    return run(this.#deps.children, `gh ${args[0] ?? ''}`, this.#deps.gh, args, {
      cwd,
      env,
      timeoutMs: WRITE_TIMEOUT_MS,
      maxBytes: MAX_BYTES,
    })
  }
}
