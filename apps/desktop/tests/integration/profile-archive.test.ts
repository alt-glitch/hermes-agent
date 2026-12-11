/**
 * Import profile… through the worktree's real `hermes`: an archive `hermes profile export` wrote is
 * imported under its own name, and the CLI's refusal (the name is taken) reaches the user in its words.
 */

import { afterAll, expect, test } from 'bun:test'
import { existsSync, mkdirSync, mkdtempSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { spawnSync } from 'node:child_process'

import { ChildRegistry, nodeSpawner } from '../../main/children.ts'
import { importProfileArchive } from '../../main/profile-archive.ts'

const TMP = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'
const HERMES = join(import.meta.dir, '..', '..', '..', '..', '.venv', 'bin', 'hermes')
const dirs: string[] = []

afterAll(() => {
  for (const dir of dirs) rmSync(dir, { recursive: true, force: true })
})

const hermes = (home: string, args: readonly string[]): void => {
  const run = spawnSync(HERMES, args, {
    env: { ...process.env, HERMES_HOME: home },
    encoding: 'utf8',
    timeout: 60_000,
  })
  if (run.status !== 0) throw new Error(`hermes ${args.join(' ')}: ${run.stderr}`)
}

test("an exported profile imports under its name; importing it again is refused in the CLI's words", async () => {
  mkdirSync(TMP, { recursive: true })
  const dir = mkdtempSync(join(TMP, 'profile-archive-'))
  dirs.push(dir)
  const source = join(dir, 'source')
  const target = join(dir, 'target')
  mkdirSync(source)
  mkdirSync(target)
  hermes(source, ['profile', 'create', 'scout'])
  const archive = join(dir, 'scout.tar.gz')
  hermes(source, ['profile', 'export', 'scout', '-o', archive])
  expect(existsSync(archive)).toBe(true)

  const deps = {
    children: new ChildRegistry(nodeSpawner),
    locate: () => ({ command: HERMES, source: 'override' as const }),
    env: { ...process.env, HERMES_HOME: target },
  }
  expect(await importProfileArchive(deps, archive, undefined)).toEqual({ ok: true, profile: 'scout' })
  expect(existsSync(join(target, 'profiles', 'scout'))).toBe(true)

  const again = await importProfileArchive(deps, archive, undefined)
  expect(again.ok).toBe(false)
  if (!again.ok) expect(again.message).toMatch(/scout/)

  expect(await importProfileArchive(deps, archive, 'ranger')).toEqual({ ok: true, profile: 'ranger' })
}, 120_000)
