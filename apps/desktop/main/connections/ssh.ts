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

import { createServer } from 'node:net'
import { homedir } from 'node:os'
import type { BackendFailure, ProfileId } from '@hermes/desktop-ipc'
import type { Endpoint } from '../backend.ts'
import { answers, isFailure, lastLine, parseEnsure, runCaptured } from '../backend.ts'
import type { Child, ChildRegistry } from '../children.ts'
import { SpawnRefused } from '../children.ts'
import type { Logger } from '../log.ts'
import type { TerminalTarget } from '../workspace/terminal.ts'
import type { ConnectionId, SshTarget } from './registry.ts'

const ENSURE_BUDGET_MS = 75_000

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
    const remote = target.remoteProfile ?? profile
    const command = [
      target.remoteHermesPath ?? 'hermes',
      '--profile',
      remote,
      'gateway',
      'attach',
      recover ? '--recover' : '--start',
      '--json',
    ]
    const run = await runCaptured(
      this.#deps.children,
      `ssh attach (${who(target)})`,
      this.#deps.options.command,
      [...this.#base(target), target.host, '--', ...command.map(quote)],
      { env: this.#deps.env, timeoutMs: this.#deps.options.connectTimeoutS * 1000 + ENSURE_BUDGET_MS },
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
        kind: 'not-installed',
        message: `Hermes is not installed on ${who(target)} (or not on its PATH; set the remote Hermes path).`,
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

  async #forward(target: SshTarget, remotePort: number): Promise<Forward | BackendFailure> {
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
      if (await answers({ httpOrigin: `http://127.0.0.1:${localPort}` }, 1000)) {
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

  /** Stops the forwards of every connection but `keep`. */
  closeExcept(keep: ConnectionId | null): void {
    this.#generation++
    for (const [key, forward] of this.#forwards) {
      if (keep !== null && key.startsWith(`${keep}\0`)) continue
      forward.lifetime.abort()
      forward.child.process.kill('SIGTERM')
      this.#forwards.delete(key)
    }
  }
}
