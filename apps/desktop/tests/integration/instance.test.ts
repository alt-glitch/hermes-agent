/**
 * T19, OneAppInstance (formal/desktop_lifecycle), on Linux: N launches started at once over one
 * user-data dir, with a `SingletonLock` left behind naming a real zombie (the state that made two
 * of `main`'s launches both primary). Exactly one launch becomes primary and every other one hands
 * its argv over to it. A launch after the primary dies becomes primary itself: no stale lock.
 */

import { afterAll, describe, expect, test } from 'bun:test'
import { spawn } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync, symlinkSync } from 'node:fs'
import { hostname } from 'node:os'
import { join } from 'node:path'

const TMP = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'
const FIXTURE = join(import.meta.dir, 'fixtures', 'claim.ts')
const dirs: string[] = []

interface Line {
  id: string
  role?: 'primary' | 'secondary'
  delivered?: boolean
  received?: string
}

function launch(userData: string, id: string, expectLaunches: number): Promise<Line[]> {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, ['--no-install', FIXTURE, userData, id, String(expectLaunches)], {
      stdio: ['ignore', 'pipe', 'inherit'],
    })
    let out = ''
    child.stdout.on('data', chunk => (out += String(chunk)))
    child.on('error', reject)
    child.on('exit', code => {
      if (code !== 0) reject(new Error(`launch ${id} exited ${code}: ${out}`))
      else
        resolve(
          out
            .trim()
            .split('\n')
            .map(line => JSON.parse(line) as Line),
        )
    })
  })
}

/** A real zombie: `sleep` never reaps the child its shell left behind. Returns [zombie, parent]. */
async function zombie(): Promise<[number, () => void]> {
  const parent = spawn('sh', ['-c', 'sleep 0.01 & echo $!; exec sleep 60'], {
    stdio: ['ignore', 'pipe', 'ignore'],
  })
  const pid = await new Promise<number>(resolve =>
    parent.stdout.once('data', chunk => resolve(Number(String(chunk).trim()))),
  )
  for (let i = 0; i < 100; i += 1) {
    const state = readFileSync(`/proc/${pid}/stat`, 'utf8').split(') ')[1]?.[0]
    if (state === 'Z') return [pid, () => parent.kill('SIGKILL')]
    await new Promise(resolve => setTimeout(resolve, 10))
  }
  throw new Error('no zombie')
}

afterAll(() => {
  for (const dir of dirs) rmSync(dir, { recursive: true, force: true })
})

describe.skipIf(process.platform !== 'linux')('instance lock', () => {
  test('N simultaneous launches over a zombie-held SingletonLock: one primary, the rest hand over', async () => {
    const userData = mkdtempSync(join(TMP, 'instance-'))
    dirs.push(userData)
    const [zombiePid, reap] = await zombie()
    symlinkSync(`${hostname()}-${zombiePid}`, join(userData, 'SingletonLock'))
    const n = 6
    try {
      const results = (
        await Promise.all(Array.from({ length: n }, (_, i) => launch(userData, `L${i}`, n - 1)))
      ).flat()
      const primaries = results.filter(line => line.role === 'primary')
      const secondaries = results.filter(line => line.role === 'secondary')
      expect(primaries.length).toBe(1)
      expect(secondaries.length).toBe(n - 1)
      expect(secondaries.every(line => line.delivered)).toBe(true)
      const received = results.filter(line => line.received !== undefined).map(line => line.received)
      expect(received.toSorted()).toEqual(secondaries.map(line => `--launch=${line.id}`).toSorted())
    } finally {
      reap()
    }
  }, 30_000)

  test('after the primary crashes, the next launch is primary: the kernel freed the lock', async () => {
    const userData = mkdtempSync(join(TMP, 'instance-'))
    dirs.push(userData)
    const first = spawn(process.execPath, ['--no-install', FIXTURE, userData, 'first', '99'], {
      stdio: ['ignore', 'pipe', 'inherit'],
    })
    const line = await new Promise<string>(resolve =>
      first.stdout.once('data', chunk => resolve(String(chunk))),
    )
    expect((JSON.parse(line) as Line).role).toBe('primary')
    first.kill('SIGKILL')
    await new Promise(resolve => first.once('exit', resolve))
    const second = await launch(userData, 'second', 0)
    expect(second[0]?.role).toBe('primary')
  }, 30_000)
})
