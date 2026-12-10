/**
 * T20 (notes/bugclasses/desktop-tui-state.md: spawned children outlive their owner; `main`'s
 * 4daeec7f2c "kill timed git commands at app quit", f336141022 "reap PTY sessions whose child
 * died without EOF"): generated interleavings of terminals starting, being disposed, their
 * window closing, git commands running past their deadline, and the app quitting, on real
 * processes: the real terminal host with node-pty, the real `ChildRegistry`, `Terminals` and
 * `Git` runner.
 *
 * Every terminal runs a job that ignores hangups in the background, and every git command (a
 * stand-in `git` script) leaves a grandchild in its process group. Asserted: a disposed
 * terminal's whole session is gone within a second; a git command past its deadline is gone
 * with its grandchildren; after the quit (`Terminals.close`, then the registry's drain, as the
 * lifecycle runs them) no process any of them started is alive.
 */

import { afterAll, describe, expect, test } from 'bun:test'
import { rmSync } from 'node:fs'
import { join } from 'node:path'
import fc from 'fast-check'
import { ChildRegistry, nodeSpawner } from '../../main/children.ts'
import { Git } from '../../main/workspace/git/run.ts'
import { grantsCodec, Workspaces } from '../../main/workspace/grants.ts'
import { JsonFile } from '../../main/json-file.ts'
import { Terminals } from '../../main/workspace/terminal.ts'
import {
  alive,
  eventually,
  killUnder,
  membersOf,
  nodeHost,
  scratch,
  script,
  silent,
  treeOf,
} from '../integration/fixtures/workspace.ts'

const dir = scratch('t20')
afterAll(() => {
  killUnder(dir)
  rmSync(dir, { recursive: true, force: true })
})

// Answers the version probe and the config discovery like git, then leaves a grandchild and waits.
const fakeGit = script(
  join(dir, 'git'),
  `for a in "$@"; do
  case "$a" in --version) echo "git version 2.43.0"; exit 0;; config) exit 1;; esac
done
sleep 600 &
sleep 600`,
)

type Command =
  | { readonly kind: 'terminal'; readonly window: number }
  | { readonly kind: 'dispose'; readonly index: number }
  | { readonly kind: 'closeWindow'; readonly window: number }
  | { readonly kind: 'git'; readonly timeoutMs: number }

const command: fc.Arbitrary<Command> = fc.oneof(
  fc.record({ kind: fc.constant('terminal' as const), window: fc.integer({ min: 1, max: 2 }) }),
  fc.record({ kind: fc.constant('dispose' as const), index: fc.nat({ max: 5 }) }),
  fc.record({ kind: fc.constant('closeWindow' as const), window: fc.integer({ min: 1, max: 2 }) }),
  fc.record({ kind: fc.constant('git' as const), timeoutMs: fc.constantFrom(200, 60_000) }),
)

async function scenario(commands: readonly Command[]): Promise<void> {
  const children = new ChildRegistry(nodeSpawner, { graceMs: 500 })
  const grants = new Workspaces({
    saved: new JsonFile(join(dir, 'grants.json'), grantsCodec),
    projectDirFile: join(dir, 'none.json'),
    home: dir,
  })
  const terminals = new Terminals({
    children,
    launch: nodeHost(),
    grants,
    home: dir,
    // The job in the background ignores SIGHUP, as `nohup` would.
    shell: () => ({ file: '/bin/sh', args: ['-c', "trap '' HUP; sleep 600 & sleep 600"], name: 'sh' }),
    env: () => ({ PATH: process.env['PATH'] ?? '' }),
    output: () => undefined,
    exited: () => undefined,
    log: silent,
  })
  const git = new Git({ children, env: () => ({ PATH: process.env['PATH'] ?? '' }), git: fakeGit, gh: 'gh' })
  const started: { id: string; window: number; session: number[] }[] = []
  const spawned = new Set<number>()
  const runs: Promise<unknown>[] = []
  const record = (pids: readonly number[]): void => pids.forEach(pid => spawned.add(pid))

  for (const step of commands) {
    if (step.kind === 'terminal') {
      const result = await terminals.start(step.window, { cols: 80, rows: 24 })
      expect(result.ok).toBe(true)
      if (!result.ok) continue
      const pid = terminals.pid(step.window, result.id) ?? -1
      await eventually(() => membersOf(pid, 'session').length >= 3, 2000)
      const session = membersOf(pid, 'session')
      // The shell, its foreground job and the job that ignores hangups.
      expect(session.length).toBeGreaterThanOrEqual(3)
      record(session)
      started.push({ id: result.id, window: step.window, session })
    } else if (step.kind === 'dispose' || step.kind === 'closeWindow') {
      const gone =
        step.kind === 'dispose'
          ? started.splice(step.index % Math.max(started.length, 1), 1)
          : started.filter(t => t.window === step.window)
      if (step.kind === 'dispose') for (const t of gone) terminals.dispose(t.window, t.id)
      else {
        terminals.forgetWindow(step.window)
        started.splice(0, started.length, ...started.filter(t => t.window !== step.window))
      }
      for (const t of gone) {
        expect(await eventually(() => t.session.every(pid => !alive(pid)), 1500)).toBe(true)
      }
    } else {
      const before = new Set(children.list().map(c => c.process.pid))
      const run = git.read(dir, ['status'], step.timeoutMs)
      runs.push(run)
      const child = await waitFor(() =>
        children.list().find(c => c.label === 'git status' && !before.has(c.process.pid)),
      )
      const leader = child?.process.pid ?? -1
      await eventually(() => treeOf(leader).length >= 3, 2000)
      const group = treeOf(leader)
      expect(group.length).toBeGreaterThanOrEqual(3)
      record(group)
      if (step.timeoutMs < 1000) {
        await run
        expect(await eventually(() => group.every(pid => !alive(pid)), 3000)).toBe(true)
      }
    }
  }
  // The quit, as the lifecycle runs it: teardown tasks, then the registry's drain.
  await terminals.close()
  await children.drain()
  await Promise.allSettled(runs)
  const survivors = await eventually(() => [...spawned].every(pid => !alive(pid)), 2000)
  expect([...spawned].filter(alive)).toEqual([])
  expect(survivors).toBe(true)
}

async function waitFor<T>(probe: () => T | undefined): Promise<T | undefined> {
  for (let i = 0; i < 200; i += 1) {
    const value = probe()
    if (value !== undefined) return value
    await Bun.sleep(10)
  }
  return undefined
}

describe('T20: nothing a terminal or a git command started outlives its owner or the app', () => {
  test('generated starts, disposes, window closes, timed-out and running git, then quit', async () => {
    await fc.assert(fc.asyncProperty(fc.array(command, { minLength: 1, maxLength: 6 }), scenario), {
      numRuns: 8,
      endOnFailure: true,
    })
  }, 240_000)

  test('replayed: a terminal disposed while a git command runs, then quit with both live', async () => {
    await scenario([
      { kind: 'terminal', window: 1 },
      { kind: 'git', timeoutMs: 60_000 },
      { kind: 'terminal', window: 2 },
      { kind: 'dispose', index: 0 },
      { kind: 'git', timeoutMs: 200 },
    ])
  }, 60_000)
})
