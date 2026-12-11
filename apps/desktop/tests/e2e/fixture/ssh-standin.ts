/**
 * A stand-in for the `ssh` client, enough for the desktop's SSH connections:
 *
 * - `ssh <opts> <host> -- <command...>` runs the command here with `sh -c`, as the host would,
 *   with `STANDIN_DIR` pointed at `<STANDIN_DIR>/remote` so the "host" has its own backend;
 * - `ssh <opts> -N -L 127.0.0.1:L:127.0.0.1:R <host>` listens on L and pipes each connection to R
 *   until it is stopped.
 *
 * Each run records `ssh-<pid>.json` (`{mode, host, args}`) in `STANDIN_DIR`. Knob:
 * `STANDIN_SSH_FAIL=host-key|auth` answers like OpenSSH does for a changed host key or refused
 * credentials (exit 255).
 */

import { spawn } from 'node:child_process'
import { mkdirSync, writeFileSync } from 'node:fs'
import { connect, createServer } from 'node:net'
import { join } from 'node:path'

const WITH_VALUE = new Set(['-o', '-p', '-i', '-l', '-L', '-F', '-J', '-E', '-S'])
const argv = process.argv.slice(2)
const forwards: string[] = []
let host = ''
let index = 0
for (; index < argv.length; index += 1) {
  const arg = argv[index] ?? ''
  if (WITH_VALUE.has(arg)) {
    if (arg === '-L') forwards.push(argv[index + 1] ?? '')
    index += 1
  } else if (arg.startsWith('-')) {
    continue
  } else {
    host = arg
    index += 1
    break
  }
}
if (argv[index] === '--') index += 1
const command = argv.slice(index)

const dir = process.env['STANDIN_DIR'] ?? '/tmp'
mkdirSync(dir, { recursive: true })
writeFileSync(
  join(dir, `ssh-${process.pid}.json`),
  JSON.stringify({ mode: forwards.length > 0 ? 'forward' : 'exec', host, args: argv }),
)

const failure = process.env['STANDIN_SSH_FAIL']
if (failure === 'host-key') {
  process.stderr.write(
    '@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@\n' +
      '@    WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!     @\n' +
      '@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@\n' +
      `Offending ECDSA key in /home/user/.ssh/known_hosts:3\nHost key verification failed.\n`,
  )
  process.exit(255)
}
if (failure === 'auth') {
  process.stderr.write(`${host}: Permission denied (publickey).\n`)
  process.exit(255)
}

if (forwards.length > 0) {
  for (const spec of forwards) {
    const [, localPort = '0', , remotePort = '0'] = spec.split(':')
    const server = createServer(socket => {
      const upstream = connect(Number(remotePort), '127.0.0.1')
      socket.pipe(upstream).pipe(socket)
      const close = (): void => {
        socket.destroy()
        upstream.destroy()
      }
      socket.on('error', close)
      upstream.on('error', close)
    })
    server.listen(Number(localPort), '127.0.0.1')
  }
  process.on('SIGTERM', () => process.exit(0))
} else {
  const child = spawn('sh', ['-c', command.join(' ')], {
    stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, STANDIN_DIR: join(dir, 'remote') },
  })
  child.stdout.pipe(process.stdout)
  child.stderr.pipe(process.stderr)
  child.on('exit', code => process.exit(code ?? 1))
}
