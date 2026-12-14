/**
 * A backend on an SSH host, with the system `ssh` client (so `~/.ssh/config`, the agent, jump
 * hosts and hardware keys all work as they do in a terminal). The host's Hermes owns its backend's
 * lifecycle; the desktop only asks and forwards:
 *
 *   1. `ssh <opts> <host> -- <hermes> [--profile P] gateway attach --start --json`, a child in
 *      the registry, its verdict parsed like a local attach (a single-use ticket);
 *   2. one port forward per remote backend, `ssh -N -L 127.0.0.1:<free>:127.0.0.1:<remote port>`,
 *      a registry child held until the connection is dropped or the app quits;
 *   3. the renderer gets the forwarded address and the ticket for one handshake.
 *
 * ssh runs with BatchMode (it must never wait on a prompt) and trust-on-first-use host keys
 * (`accept-new`, never `no`). A changed host key or refused credentials end in a failure that
 * names the fix; they stay failed until the user retries.
 */

import { connect, createServer } from 'node:net'
import { homedir } from 'node:os'
import type { BackendFailure, ProfileId } from '@hermes/desktop-ipc'
import { parseProfileId } from '@hermes/desktop-ipc'
import type { Endpoint } from '../backend.ts'
import type { Captured } from '../backend.ts'
import { answers, isFailure, lastLine, parseEnsure, runCaptured } from '../backend.ts'
import { LoopbackLeases } from './loopback-reach.ts'
import type { Child, ChildRegistry } from '../children.ts'
import { SpawnRefused } from '../children.ts'
import type { Logger } from '../log.ts'
import type { TerminalTarget } from '../workspace/terminal.ts'
import type { ConnectionId, SshTarget } from './registry.ts'

const ENSURE_BUDGET_MS = 75_000
const VERSION_BUDGET_MS = 30_000
/** main's DEFAULT_REMOTE_UPDATE_TIMEOUT_MS and DEFAULT_REMOTE_UPDATE_POLL_MS. */
const UPDATE_BUDGET_MS = 60 * 60 * 1000
const UPDATE_POLL_MS = 1000

/**
 * Starts `hermes update` on the host outside the ssh session: `$0` names the run, the rest is the
 * command. Its output goes to a log in the host's temp directory and its exit code to `<log>.code`
 * when it ends.
 */
const DETACH_UPDATE =
  'log="${TMPDIR:-/tmp}/hermes-desktop-update-$0.log"; rm -f "$log" "$log.code"; ' +
  'nohup sh -c \'"$@" > "$0" 2>&1; echo $? > "$0.code"\' "$log" "$@" </dev/null >/dev/null 2>&1 & echo started'
/** The run's exit code then its last lines, or exit 3 while it runs. */
const UPDATE_STATUS =
  'log="${TMPDIR:-/tmp}/hermes-desktop-update-$0.log"; [ -f "$log.code" ] || exit 3; ' +
  'cat "$log.code"; tail -n 4 "$log"'

/** One host, whichever saved connection names it. */
const hostKey = (t: SshTarget): string => `${t.user ?? ''}@${t.host}:${t.port ?? 22}`

export interface SshOptions {
  /** The ssh client (`desktop.ssh_path`). */
  readonly command: string
  /** Seconds for the TCP and auth handshake (`desktop.ssh_connect_timeout`), passed as ConnectTimeout. */
  readonly connectTimeoutS: number
  /** Seconds until a new forward answers (`desktop.ssh_forward_timeout`). */
  readonly forwardTimeoutS: number
}

export const SSH_DEFAULTS: SshOptions = { command: 'ssh', connectTimeoutS: 15, forwardTimeoutS: 15 }

export interface SshDeps {
  readonly children: ChildRegistry
  readonly log: Logger
  readonly env: NodeJS.ProcessEnv
  readonly options: SshOptions
}

interface Forward {
  readonly target: SshTarget
  readonly remotePort: number
  readonly lifetime: AbortController
  readonly child: Child
  readonly localPort: number
}

const who = (t: SshTarget): string => (t.user === null ? t.host : `${t.user}@${t.host}`)

/** What ssh's own error output (exit 255) means for the user. */
export function classifySsh(target: SshTarget, stderr: string): BackendFailure {
  const said = stderr.trim()
  const host = who(target)
  if (
    /REMOTE HOST IDENTIFICATION HAS CHANGED|Host key verification failed|Offending (?:key|ECDSA|RSA|ED25519)/i.test(
      said,
    )
  )
    return {
      kind: 'host-key-changed',
      message: `The host key for ${host} has changed since the last connection. This can mean someone is intercepting the connection, or the server was reinstalled. Check with its owner, then remove the old key with \`ssh-keygen -R ${target.host}\` and try again.`,
      retryable: false,
    }
  if (
    /Permission denied|Too many authentication failures|no matching host key|publickey|keyboard-interactive/i.test(
      said,
    )
  )
    return {
      kind: 'ssh-auth',
      message: `SSH refused the credentials for ${host}. Hermes runs ssh without prompts, so a key with a passphrase must be in your ssh-agent (\`ssh-add\`), or set an IdentityFile in ~/.ssh/config. ssh said: ${lastLine(said) ?? ''}`,
      retryable: true,
    }
  if (
    /Could not resolve hostname|Connection refused|Connection timed out|No route to host|Network is unreachable|Operation timed out/i.test(
      said,
    )
  )
    return {
      kind: 'unreachable',
      message: `Could not reach ${host} over SSH: ${lastLine(said) ?? ''}`,
      retryable: true,
    }
  return {
    kind: 'ssh-client',
    message: `ssh to ${host} failed: ${lastLine(said) ?? 'no output'}`,
    retryable: true,
  }
}

/**
 * The words ssh hands the host's shell to run `hermes <args>`. A saved path runs as is (a wrong
 * one fails, never another install). Without one, `ssh host cmd` gets a non-login PATH that
 * misses per-user installs, so the host looks as `main` does (remote-lifecycle.ts locateHermes):
 * its PATH, its login shell's PATH, then the installer's locations; none is exit 127.
 */
export const LOCATE_HERMES =
  'h=$(command -v hermes 2>/dev/null || bash -lc "command -v hermes" 2>/dev/null | tail -n 1); ' +
  'for c in "$h" "$HOME/.local/bin/hermes" /usr/local/bin/hermes "$HOME/.hermes/hermes-agent/venv/bin/hermes"; do ' +
  '[ -n "$c" ] && [ -x "$c" ] && exec "$c" "$@"; done; exit 127'

/** main's words (remote-lifecycle.ts), with the host named. */
const notInstalled = (target: SshTarget): string =>
  target.remoteHermesPath === null
    ? `Hermes is not installed on ${who(target)}. Install it there (curl -fsSL https://hermes-agent.nousresearch.com/install.sh | sh) or set the Hermes path.`
    : `The Hermes path you set is not an executable on ${who(target)}: "${target.remoteHermesPath}". Check the path (the full path to the \`hermes\` binary on the host), or clear it to auto-detect.`

const hermesOn = (target: SshTarget, args: readonly string[]): string[] =>
  target.remoteHermesPath === null
    ? ['sh', '-c', LOCATE_HERMES, 'hermes', ...args]
    : [target.remoteHermesPath, ...args]

const quote = (arg: string): string =>
  /^[\w@%+=:,./-]+$/.test(arg) ? arg : `'${arg.replaceAll("'", `'\\''`)}'`

const freePort = (): Promise<number> =>
  new Promise((resolve, reject) => {
    const server = createServer()
    server.once('error', reject)
    server.listen(0, '127.0.0.1', () => {
      const address = server.address()
      server.close(() => resolve(typeof address === 'object' && address !== null ? address.port : 0))
    })
  })

export class SshTunnels {
  readonly #deps: SshDeps
  readonly #forwards = new Map<string, Forward>()
  /** The browser's loopback forwards, per connection and profile (main's preview-reach). */
  readonly #reach = new Map<string, LoopbackLeases>()
  /** Hosts with a managed update running: their attaches wait it out. */
  readonly #updating = new Set<string>()
  #generation = 0

  constructor(deps: SshDeps) {
    this.#deps = deps
  }

  /** ssh's options and the destination; the command (if any) follows `--`. */
  #base(target: SshTarget, interactive = false): string[] {
    const { connectTimeoutS } = this.#deps.options
    const args = [
      '-o',
      'BatchMode=yes',
      '-o',
      interactive ? 'StrictHostKeyChecking=yes' : 'StrictHostKeyChecking=accept-new',
    ]
    args.push(
      '-o',
      `ConnectTimeout=${connectTimeoutS}`,
      '-o',
      'ServerAliveInterval=15',
      '-o',
      'ServerAliveCountMax=3',
    )
    if (target.port !== null) args.push('-p', String(target.port))
    if (target.keyPath !== null) args.push('-i', target.keyPath.replace(/^~(?=\/|$)/, homedir()))
    if (target.user !== null) args.push('-l', target.user)
    return args
  }

  /** Runs the host's `gateway attach --start`; the endpoint is the host's own (not forwarded). */
  async ensure(target: SshTarget, profile: ProfileId, recover = false): Promise<Endpoint | BackendFailure> {
    // main refuses SSH startup while the remote install is being changed.
    if (this.#updating.has(hostKey(target)))
      return {
        kind: 'start-failed',
        message: `Hermes on ${who(target)} is updating; SSH startup is paused until the update finishes.`,
        retryable: true,
      }
    const remote = target.remoteProfile ?? profile
    const run = await this.#exec(
      target,
      'ssh attach',
      ['--profile', remote, 'gateway', 'attach', recover ? '--recover' : '--start', '--json'],
      ENSURE_BUDGET_MS,
    )
    if (run.kind === 'refused') return { kind: 'start-failed', message: run.message, retryable: false }
    if (run.kind === 'timeout')
      return {
        kind: 'timeout',
        message: `The backend on ${who(target)} took too long to start.`,
        retryable: true,
      }
    if (run.code === null && run.stdout === '' && run.stderr === '')
      return {
        kind: 'ssh-client',
        message: `Could not run the ssh client (${this.#deps.options.command}).`,
        retryable: false,
      }
    if (run.code === 255) return classifySsh(target, run.stderr)
    if (run.code === 127)
      return {
        kind: 'host-not-installed',
        message: notInstalled(target),
        retryable: true,
      }
    if (run.code !== 0 && !run.stdout.includes('{'))
      return {
        kind: 'start-failed',
        message: lastLine(run.stderr) ?? `hermes on ${who(target)} exited with ${run.code}`,
        retryable: true,
      }
    return parseEnsure(run.stdout)
  }

  /** Attach on the host, then forward its backend to a local port; the renderer dials that. */
  async open(
    id: ConnectionId,
    target: SshTarget,
    profile: ProfileId,
    recover = false,
  ): Promise<Endpoint | BackendFailure> {
    const generation = this.#generation
    const switched: BackendFailure = {
      kind: 'unreachable',
      message: 'The active SSH connection has changed.',
      retryable: false,
    }
    const remote = await this.ensure(target, profile, recover)
    if (isFailure(remote)) return remote
    if (generation !== this.#generation) return switched
    const remoteBase = new URL(remote.httpOrigin)
    const key = `${id}\0${profile}`
    const remotePort = Number(remoteBase.port || 80)
    let forward = this.#forwards.get(key)
    if (
      forward === undefined ||
      forward.remotePort !== remotePort ||
      !(await answers({ httpOrigin: `http://127.0.0.1:${forward.localPort}` }))
    ) {
      if (generation !== this.#generation) return switched
      forward?.lifetime.abort()
      forward?.child.process.kill('SIGTERM')
      const opened = await this.#forward(target, remotePort)
      if ('kind' in opened) return opened
      if (generation !== this.#generation) {
        opened.child.process.kill('SIGTERM')
        return switched
      }
      const previous = this.#forwards.get(key)
      if (previous && previous !== forward) {
        previous.lifetime.abort()
        previous.child.process.kill('SIGTERM')
      }
      forward = opened
      this.#forwards.set(key, forward)
      const held = forward
      void held.child.process.exited.then(() => {
        held.lifetime.abort()
        if (this.#forwards.get(key) === held) this.#forwards.delete(key)
        return undefined
      })
    }
    if (generation !== this.#generation || forward.lifetime.signal.aborted) return switched
    const local = `127.0.0.1:${forward.localPort}`
    const ws = new URL(remote.wsUrl)
    return {
      wsUrl: `${ws.protocol}//${local}${ws.pathname}${ws.search}`,
      httpOrigin: `http://${local}${remoteBase.pathname.replace(/\/$/, '')}`,
      token: remote.token,
      ...(remote.singleUse === true ? { singleUse: true } : {}),
    }
  }

  /** An interactive shell uses only the live profile's saved destination. A failed cd must
   * fail the session instead of running future input in another directory. */
  terminal(id: ConnectionId, profile: ProfileId, cwd: string | undefined): TerminalTarget | null {
    const forward = this.#forwards.get(`${id}\0${profile}`)
    if (!forward || forward.lifetime.signal.aborted) return null
    if (cwd !== undefined && (!cwd.startsWith('/') || /\p{Cc}/u.test(cwd))) return null
    const { target } = forward
    const args = [
      ...this.#base(target, true),
      '-tt',
      '-S',
      'none',
      '-o',
      'ClearAllForwardings=yes',
      '-o',
      'ForwardAgent=no',
      '-o',
      'ForwardX11=no',
      '-o',
      'EscapeChar=none',
      '--',
      target.host,
    ]
    if (cwd !== undefined) args.push(`cd ${quote(cwd)} && exec "$SHELL" -l`)
    // Neither provider credentials nor the gateway ticket belong in this PTY.
    const env: Record<string, string> = { TERM: 'xterm-256color', COLORTERM: 'truecolor' }
    for (const key of [
      'PATH',
      'HOME',
      'USERPROFILE',
      'SystemRoot',
      'SSH_AUTH_SOCK',
      'LANG',
      'LC_CTYPE',
      'TMPDIR',
    ]) {
      const value = this.#deps.env[key]
      if (value !== undefined) env[key] = value
    }
    return {
      kind: 'ssh',
      signal: forward.lifetime.signal,
      spec: { file: this.#deps.options.command, name: 'ssh', args },
      env,
    }
  }

  /** `ready` says the new forward is usable: the backend's health by default. */
  async #forward(
    target: SshTarget,
    remotePort: number,
    ready: (localPort: number) => Promise<boolean> = localPort =>
      answers({ httpOrigin: `http://127.0.0.1:${localPort}` }, 1000),
  ): Promise<Forward | BackendFailure> {
    const localPort = await freePort()
    const args = [...this.#base(target), '-o', 'ExitOnForwardFailure=yes', '-N']
    args.push('-L', `127.0.0.1:${localPort}:127.0.0.1:${remotePort}`, target.host)
    let child: Child
    try {
      child = this.#deps.children.spawn(`ssh forward (${who(target)})`, this.#deps.options.command, args, {
        env: this.#deps.env,
        stdio: ['ignore', 'ignore', 'pipe'],
        windowsHide: true,
      })
    } catch (error) {
      if (error instanceof SpawnRefused)
        return { kind: 'start-failed', message: error.message, retryable: false }
      throw error
    }
    let stderr = ''
    child.process.stderr?.on('data', (chunk: Buffer) => {
      if (stderr.length < 65_536) stderr += chunk.toString('utf8')
    })
    const state = { exited: false }
    void child.process.exited.then(() => (state.exited = true))
    const deadline = Date.now() + this.#deps.options.forwardTimeoutS * 1000
    while (Date.now() < deadline && !state.exited) {
      // oxlint-disable-next-line no-await-in-loop -- polling the new forward
      if (await ready(localPort)) {
        this.#deps.log.info('ssh', `forwarding 127.0.0.1:${localPort} to ${who(target)}:${remotePort}`)
        return { child, localPort, remotePort, target, lifetime: new AbortController() }
      }
      // oxlint-disable-next-line no-await-in-loop
      await new Promise(resolve => setTimeout(resolve, 100))
    }
    child.process.kill('SIGTERM')
    if (state.exited)
      return stderr.trim() === ''
        ? { kind: 'ssh-client', message: `The SSH forward to ${who(target)} closed.`, retryable: true }
        : classifySsh(target, stderr)
    return {
      kind: 'timeout',
      message: `The SSH forward to ${who(target)} did not answer in ${this.#deps.options.forwardTimeoutS} s.`,
      retryable: true,
    }
  }

  /** The profiles of connection `id` this app has attached (a live forward each). */
  attached(id: ConnectionId): ProfileId[] {
    return [...this.#forwards]
      .filter(([key, forward]) => key.startsWith(`${id}\0`) && !forward.lifetime.signal.aborted)
      .flatMap(([key]) => parseProfileId(key.slice(id.length + 1)) ?? [])
  }

  /** The host's `hermes --version` (its first line's `v…`), null when it cannot be read. */
  async version(target: SshTarget): Promise<string | null> {
    const run = await this.#exec(target, 'ssh version', ['--version'], VERSION_BUDGET_MS)
    if (run.kind !== 'exited' || run.code !== 0) return null
    return /Hermes Agent (v\S+)/.exec(run.stdout)?.[1] ?? null
  }

  /**
   * Runs `hermes update --yes` on the host, detached from this ssh session (main's managed update
   * runs its launcher outside the session for the same reason): quitting this app or losing the
   * link mid-run never stops an update half way, between moving the checkout and installing it.
   * New attaches to the host wait it out (`ensure` refuses while it runs). Resolves with null when
   * it finished, else what went wrong in words for the person.
   */
  async update(target: SshTarget, run: string): Promise<string | null> {
    const host = hostKey(target)
    this.#updating.add(host)
    try {
      const started = await this.#remote(target, 'ssh update', [
        'sh',
        '-c',
        DETACH_UPDATE,
        run,
        ...hermesOn(target, ['update', '--yes']),
      ])
      if (started.kind === 'refused') return started.message
      if (started.kind === 'timeout' || started.code !== 0 || !started.stdout.includes('started'))
        return started.kind === 'exited' && started.code === 255
          ? classifySsh(target, started.stderr).message
          : `Could not start the update on ${who(target)}.`
      return await this.#awaitUpdate(target, run)
    } finally {
      this.#updating.delete(host)
    }
  }

  /** Polls the detached run's exit file (main's correlated marker) until it lands or an hour passes. */
  async #awaitUpdate(
    target: SshTarget,
    run: string,
    deadline = Date.now() + UPDATE_BUDGET_MS,
  ): Promise<string | null> {
    if (Date.now() >= deadline) return `The update on ${who(target)} did not finish in an hour.`
    const poll = await this.#remote(target, 'ssh update status', ['sh', '-c', UPDATE_STATUS, run])
    if (poll.kind === 'exited' && poll.code === 0) {
      const [first = '', ...rest] = poll.stdout.trim().split('\n')
      const code = Number(first.trim())
      if (code === 0) return null
      if (code === 127) return notInstalled(target)
      // The refusal `hermes update` prints names the fix on its last lines (for example the
      // package manager's own update command): keep those, not only the last one.
      const said = rest.join('\n').trim()
      return said === '' ? `hermes update on ${who(target)} exited with ${first.trim()}` : said
    }
    // Still running (3), or the link dropped for a moment: the run goes on on the host.
    await new Promise(resolve => setTimeout(resolve, UPDATE_POLL_MS))
    return this.#awaitUpdate(target, run, deadline)
  }

  #remote(target: SshTarget, label: string, words: readonly string[]): Promise<Captured> {
    return runCaptured(
      this.#deps.children,
      `${label} (${who(target)})`,
      this.#deps.options.command,
      [...this.#base(target), target.host, '--', ...words.map(quote)],
      { env: this.#deps.env, timeoutMs: this.#deps.options.connectTimeoutS * 1000 + VERSION_BUDGET_MS },
    )
  }

  #exec(target: SshTarget, label: string, command: readonly string[], budgetMs: number): Promise<Captured> {
    return runCaptured(
      this.#deps.children,
      `${label} (${who(target)})`,
      this.#deps.options.command,
      [...this.#base(target), target.host, '--', ...hermesOn(target, command).map(quote)],
      { env: this.#deps.env, timeoutMs: this.#deps.options.connectTimeoutS * 1000 + budgetMs },
    )
  }

  /** Stops the forwards of every connection but `keep`. */
  closeExcept(keep: ConnectionId | null): void {
    this.#generation++
    for (const [key, forward] of this.#forwards) {
      if (keep !== null && key.startsWith(`${keep}\0`)) continue
      forward.lifetime.abort()
      forward.child.process.kill('SIGTERM')
      this.#forwards.delete(key)
    }
    for (const [key, leases] of this.#reach) {
      if (keep !== null && key.startsWith(`${keep}\0`)) continue
      leases.closeAll()
      this.#reach.delete(key)
    }
  }

  /**
   * `url` made loadable here when it names the host's own loopback: a forward over this
   * connection's SSH (one per remote port, a 15-minute lease) and the same URL on its local port.
   * Null when `url` is not loopback or the connection has no live backend forward for `profile`.
   * A forward that fails rejects.
   */
  async reach(id: ConnectionId, profile: ProfileId, url: string): Promise<string | null> {
    const key = `${id}\0${profile}`
    const backend = this.#forwards.get(key)
    if (backend === undefined || backend.lifetime.signal.aborted) return null
    let leases = this.#reach.get(key)
    if (leases === undefined) {
      const created = new LoopbackLeases(remotePort => this.#reachForward(key, backend, remotePort))
      leases = created
      this.#reach.set(key, created)
      // The leases go with the backend's own forward (a switch, a dropped connection).
      backend.lifetime.signal.addEventListener('abort', () => {
        created.closeAll()
        if (this.#reach.get(key) === created) this.#reach.delete(key)
      })
    }
    return leases.resolve(url)
  }

  async #reachForward(key: string, backend: Forward, remotePort: number) {
    if (this.#forwards.get(key) !== backend || backend.lifetime.signal.aborted) return null
    const opened = await this.#forward(backend.target, remotePort, listening)
    if ('kind' in opened) throw new Error(opened.message)
    const stop = () => opened.child.process.kill('SIGTERM')
    // The connection went away while this one opened: never hand out a port into it.
    if (this.#forwards.get(key) !== backend || backend.lifetime.signal.aborted) {
      stop()
      return null
    }
    backend.lifetime.signal.addEventListener('abort', stop)
    return { localPort: opened.localPort, close: stop }
  }
}

/** The local end of a forward accepts connections: ssh is listening (what is behind it is the
 * page's business; a dev server need not answer a health probe). */
const listening = (port: number): Promise<boolean> =>
  new Promise(resolve => {
    const socket = connect({ host: '127.0.0.1', port })
    const done = (ok: boolean) => {
      socket.destroy()
      resolve(ok)
    }
    socket.once('connect', () => done(true))
    socket.once('error', () => done(false))
    socket.setTimeout(1000, () => done(false))
  })
