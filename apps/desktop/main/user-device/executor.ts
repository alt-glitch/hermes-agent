/**
 * Runs one `device.exec` script on this computer (`main`'s user-device/executor.ts): `bash -c` (`-lc`
 * for a login shell), stdin piped in, stdout and stderr combined into one buffer that keeps the last
 * megabyte, a hard timeout, and a cancel that ends the whole process tree (POSIX: the child's process
 * group; Windows: `taskkill /T /F`). The tree is killed only on timeout or cancel: a script that
 * backgrounds a job (`server &`) returns when the shell exits, and the job keeps running.
 */

import { execFile, spawn } from 'node:child_process'

/** The last this many bytes of output are kept; earlier output is dropped and `truncated` set. */
export const DEVICE_EXEC_OUTPUT_CAP = 1024 * 1024
export const DEVICE_EXEC_TIMEOUT_EXIT = 124
export const DEVICE_EXEC_CANCEL_EXIT = 130
/**
 * After the shell exits, how long output is still collected before the answer goes back: a
 * backgrounded job inherits the stdout pipe, so waiting for it to close would wait for the job.
 */
export const DEVICE_EXEC_DRAIN_MS = 250

export interface DeviceExecSpec {
  readonly shell: string
  readonly command: string
  readonly login: boolean
  /** Shell-form directory to `cd` into first (Git Bash form on Windows). */
  readonly cwd: string | null
  readonly stdin: string | null
  readonly timeoutMs: number
  readonly env: NodeJS.ProcessEnv
  /** Native directory the child starts in, before any `cd`. */
  readonly spawnCwd: string
  readonly isWindows: boolean
  readonly outputCap?: number
}

export interface DeviceExecOutcome {
  readonly output: string
  readonly exit_code: number
  readonly truncated: boolean
}

export interface RunningDeviceExec {
  readonly done: Promise<DeviceExecOutcome>
  readonly cancel: () => void
}

const quote = (value: string): string => `'${value.replaceAll("'", `'\\''`)}'`

/** The script with its `cd` first: a missing directory fails the command (126) instead of running elsewhere. */
export const scriptFor = (spec: Pick<DeviceExecSpec, 'command' | 'cwd'>): string =>
  spec.cwd ? `cd -- ${quote(spec.cwd)} || exit 126\n${spec.command}` : spec.command

/** Keeps the most recent `cap` bytes of a stream. */
export class TailBuffer {
  readonly #cap: number
  #chunks: Buffer[] = []
  #size = 0
  truncated = false

  constructor(cap: number) {
    this.#cap = cap
  }

  push(chunk: Buffer): void {
    this.#chunks.push(chunk)
    this.#size += chunk.length
    while (this.#size > this.#cap && this.#chunks.length > 0) {
      const excess = this.#size - this.#cap
      const head = this.#chunks[0]
      if (head === undefined) break
      this.truncated = true
      if (head.length <= excess) {
        this.#chunks.shift()
        this.#size -= head.length
      } else {
        this.#chunks[0] = head.subarray(excess)
        this.#size -= excess
      }
    }
  }

  text(): string {
    const joined = Buffer.concat(this.#chunks)
    // A cut can land inside a UTF-8 sequence: skip its continuation bytes.
    let start = 0
    while (this.truncated && start < joined.length && start < 4 && ((joined[start] ?? 0) & 0xc0) === 0x80)
      start++
    return joined.subarray(start).toString('utf8')
  }
}

function killTree(pid: number | undefined, isWindows: boolean): void {
  if (pid === undefined) return
  if (isWindows) {
    execFile('taskkill', ['/PID', String(pid), '/T', '/F'], { windowsHide: true }, () => undefined)
    return
  }
  try {
    process.kill(-pid, 'SIGKILL')
  } catch {
    // The group is already gone.
  }
}

export function runDeviceExec(spec: DeviceExecSpec): RunningDeviceExec {
  const output = new TailBuffer(spec.outputCap ?? DEVICE_EXEC_OUTPUT_CAP)
  const child = spawn(spec.shell, [spec.login ? '-lc' : '-c', scriptFor(spec)], {
    cwd: spec.spawnCwd,
    detached: !spec.isWindows,
    env: spec.env,
    stdio: ['pipe', 'pipe', 'pipe'],
    windowsHide: true,
  })
  let ended: { readonly code: number; readonly note: string } | null = null
  let settled = false
  const stop = (code: number, note: string): void => {
    if (ended !== null || settled) return
    ended = { code, note }
    killTree(child.pid, spec.isWindows)
  }
  const done = new Promise<DeviceExecOutcome>(resolve => {
    const timer = setTimeout(
      () =>
        stop(DEVICE_EXEC_TIMEOUT_EXIT, `\n[Command timed out after ${Math.round(spec.timeoutMs / 1000)}s]`),
      spec.timeoutMs,
    )
    let collecting = true
    const settle = (outcome: DeviceExecOutcome): void => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      // A background job may still write to the inherited pipe: keep draining it (so it never blocks
      // on a full pipe or dies of SIGPIPE) but drop what it says.
      collecting = false
      resolve(outcome)
    }
    const finish = (code: number | null): void => {
      const stopped: { readonly code: number; readonly note: string } | null = ended
      settle({
        exit_code: stopped === null ? (code ?? 1) : stopped.code,
        output: stopped === null ? output.text() : `${output.text()}${stopped.note}`,
        truncated: output.truncated,
      })
    }
    const collect = (chunk: Buffer): void => {
      if (collecting) output.push(chunk)
    }
    child.stdout.on('data', collect)
    child.stderr.on('data', collect)
    child.on('error', error =>
      settle({ exit_code: 127, output: `${output.text()}${error.message}`, truncated: output.truncated }),
    )
    child.on('exit', code => {
      const drain = setTimeout(() => finish(code), DEVICE_EXEC_DRAIN_MS)
      child.once('close', () => {
        clearTimeout(drain)
        finish(code)
      })
    })
  })
  // A script that never reads stdin closes the pipe early; that EPIPE is not an error.
  child.stdin.on('error', () => undefined)
  child.stdin.end(spec.stdin ?? '')
  return { done, cancel: () => stop(DEVICE_EXEC_CANCEL_EXIT, '\n[Command cancelled]') }
}

/**
 * Never hand an agent the app's secrets or the package manager's state: anything named like a
 * credential, the app's own HERMES_* settings (the remote connection token among them), npm/pnpm/
 * Electron launch state. PATH, HOME and the locale stay. The chosen cua-driver goes first on PATH;
 * on Windows Git Bash gets MSYS's no-path-conversion defaults (main deviceExecEnv).
 */
const STRIPPED_ENV = [
  /TOKEN/i,
  /SECRET/i,
  /PASSWORD/i,
  /PASSWD/i,
  /CREDENTIAL/i,
  /_KEY$/i,
  /^HERMES_/i,
  /^npm_config_/i,
  /^npm_package_/i,
  /^pnpm_config_/i,
  /^ELECTRON_/i,
]

export function deviceExecEnv(
  base: NodeJS.ProcessEnv,
  isWindows: boolean,
  cuaDriverDir: string | null,
  delimiter: string,
): NodeJS.ProcessEnv {
  const env: NodeJS.ProcessEnv = Object.fromEntries(
    Object.entries(base).filter(([key]) => !STRIPPED_ENV.some(pattern => pattern.test(key))),
  )
  if (cuaDriverDir !== null) {
    const pathKey = Object.keys(env).find(key => key.toUpperCase() === 'PATH') ?? 'PATH'
    env[pathKey] = [cuaDriverDir, env[pathKey]].filter(Boolean).join(delimiter)
  }
  if (isWindows) {
    if (!Object.hasOwn(env, 'MSYS_NO_PATHCONV')) env['MSYS_NO_PATHCONV'] = '1'
    if (!Object.hasOwn(env, 'MSYS2_ARG_CONV_EXCL')) env['MSYS2_ARG_CONV_EXCL'] = '*'
  }
  return env
}
