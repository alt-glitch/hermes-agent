/**
 * One `device.exec` command run on this computer (main/user-device/executor.ts), through the real
 * bash, against main's executor.test.ts cases and the fixes 46e51b2eef (a backgrounded job returns and lives),
 * 2b9fdf8fea (no tokens or secrets in the env) and b2e65c1a3d (bash, never sh): output of both streams in one
 * buffer, stdin, the directory first (a missing one fails with 126, never runs elsewhere), the
 * timeout (124) and cancel (130) end the whole process tree, a backgrounded job does not hold the
 * answer, the last megabyte is kept, and the app's secrets never reach the command.
 */

import { afterAll, expect, test } from 'bun:test'
import { execFileSync } from 'node:child_process'
import { mkdirSync, mkdtempSync, rmSync } from 'node:fs'
import { readFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { delimiter, join } from 'node:path'

import {
  DEVICE_EXEC_CANCEL_EXIT,
  DEVICE_EXEC_TIMEOUT_EXIT,
  type DeviceExecSpec,
  deviceExecEnv,
  runDeviceExec,
} from '../../main/user-device/executor.ts'

const dir = mkdtempSync(join(process.env['DESKTOP_TEST_TMP'] ?? tmpdir(), 'device-exec-'))
afterAll(() => rmSync(dir, { recursive: true, force: true }))

const run = (command: string, more: Partial<DeviceExecSpec> = {}) =>
  runDeviceExec({
    shell: '/bin/bash',
    command,
    login: false,
    cwd: null,
    stdin: null,
    timeoutMs: 20_000,
    env: { PATH: process.env['PATH'] ?? '/usr/bin:/bin', HOME: dir },
    spawnCwd: dir,
    isWindows: false,
    ...more,
  })

/** The process is gone within `ms` (a killed one can stay a zombie until its new parent reaps it). */
const goneWithin = async (pid: number, ms: number): Promise<boolean> => {
  if (!alive(pid)) return true
  if (ms <= 0) return false
  await Bun.sleep(10)
  return goneWithin(pid, ms - 10)
}

const alive = (pid: number): boolean => {
  try {
    process.kill(pid, 0)
    return true
  } catch {
    return false
  }
}

test('both streams come back in one buffer with the exit code; stdin reaches the script', async () => {
  const outcome = await run('echo out; echo err >&2; read line; echo "got $line"; exit 3', {
    stdin: 'hello\n',
  }).done
  expect(outcome.exit_code).toBe(3)
  expect(outcome.truncated).toBe(false)
  // Two pipes: their lines may arrive in either order.
  expect(outcome.output.split('\n').toSorted()).toEqual(['', 'err', 'got hello', 'out'])
})

test('the directory is entered first; a missing one fails with 126 instead of running elsewhere', async () => {
  const there = join(dir, "it's here")
  mkdirSync(there)
  expect((await run('pwd', { cwd: there }).done).output).toBe(`${there}\n`)
  const missing = await run('echo ran', { cwd: join(dir, 'gone') }).done
  expect(missing.exit_code).toBe(126)
  expect(missing.output).not.toContain('ran')
})

test('a timeout ends the whole tree and answers 124 with a note', async () => {
  const pidFile = join(dir, 'timeout.pid')
  const outcome = await run(`sleep 600 & echo $! > ${pidFile}; wait`, { timeoutMs: 1000 }).done
  expect(outcome.exit_code).toBe(DEVICE_EXEC_TIMEOUT_EXIT)
  expect(outcome.output).toContain('[Command timed out after 1s]')
  expect(await goneWithin(Number(await Bun.file(pidFile).text()), 5000)).toBe(true)
})

test('cancel ends the whole tree and answers 130', async () => {
  // The script names its background job through a FIFO: reading it waits until the command runs.
  const fifo = join(dir, 'cancel.fifo')
  execFileSync('mkfifo', [fifo])
  const running = run(`sleep 600 & echo $! > ${fifo}; wait`)
  const pid = Number(await readFile(fifo, 'utf8'))
  expect(alive(pid)).toBe(true)
  running.cancel()
  const outcome = await running.done
  expect(outcome.exit_code).toBe(DEVICE_EXEC_CANCEL_EXIT)
  expect(outcome.output).toContain('[Command cancelled]')
  expect(await goneWithin(pid, 5000)).toBe(true)
})

test('a job the script leaves in the background does not hold the answer, and keeps running', async () => {
  const pidFile = join(dir, 'bg.pid')
  const started = performance.now()
  const outcome = await run(`sleep 30 & echo $! > ${pidFile}; echo done`).done
  expect(performance.now() - started).toBeLessThan(10_000)
  expect(outcome).toEqual({ output: 'done\n', exit_code: 0, truncated: false })
  const pid = Number(await Bun.file(pidFile).text())
  expect(alive(pid)).toBe(true)
  process.kill(pid, 'SIGKILL')
})

test('only the last bytes are kept, marked truncated, never starting inside a UTF-8 character', async () => {
  const outcome = await run(`printf 'aaaa'; printf 'é%.0s' $(seq 1 50); printf 'END'`, { outputCap: 21 }).done
  expect(outcome.truncated).toBe(true)
  expect(outcome.output.endsWith('END')).toBe(true)
  expect(outcome.output).not.toContain('\uFFFD')
  expect(Buffer.byteLength(outcome.output)).toBeLessThanOrEqual(21)
})

test("the app's secrets and settings never reach a command; PATH and HOME do", async () => {
  const env = deviceExecEnv(
    {
      PATH: '/usr/bin:/bin',
      HOME: dir,
      LANG: 'C.UTF-8',
      HERMES_HOME: '/h',
      OPENAI_API_KEY: 'x',
      GITHUB_TOKEN: 'x',
      MY_SECRET: 'x',
      DB_PASSWORD: 'x',
      npm_config_cache: 'x',
      ELECTRON_RUN_AS_NODE: '1',
    },
    false,
    '/opt/cua',
    delimiter,
  )
  const outcome = await run('env | cut -d= -f1 | sort | tr "\\n" " "; echo; echo "$PATH"', { env }).done
  const [names = '', path = ''] = outcome.output.split('\n')
  expect(
    names
      .trim()
      .split(' ')
      .filter(n => !['PWD', 'SHLVL', '_'].includes(n)),
  ).toEqual(['HOME', 'LANG', 'PATH'])
  expect(path).toBe('/opt/cua:/usr/bin:/bin')
  expect(deviceExecEnv({ Path: 'C:\\bin' }, true, null, ';')).toEqual({
    Path: 'C:\\bin',
    MSYS_NO_PATHCONV: '1',
    MSYS2_ARG_CONV_EXCL: '*',
  })
})
