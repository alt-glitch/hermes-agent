/**
 * `hermes uninstall --gui-summary`, which Settings > About > Uninstall reads (`main/uninstall.ts`
 * `parseProbe`): the rewrite's and `main`'s (`python -m hermes_cli.main uninstall --gui-summary`, as
 * main's app ran it) on the same scratch Hermes home and account home read the same. Skipped unless
 * HERMES_BASELINE is the command prefix that runs `main`'s interpreter (`scripts/test/shards.py --main`).
 */

import { afterAll, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { mkdirSync, mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { parseProbe } from '../../main/uninstall.ts'

const BASELINE = process.env['HERMES_BASELINE']
const REPO = join(import.meta.dir, '..', '..', '..', '..')
const root = mkdtempSync(join(process.env['DESKTOP_TEST_TMP'] ?? tmpdir(), 'uninstall-summary-'))
afterAll(() => rmSync(root, { recursive: true, force: true }))

test.skipIf(BASELINE === undefined)('the summary reads the same from the rewrite and from main', () => {
  const home = join(root, 'home')
  const account = join(root, 'account')
  mkdirSync(home, { recursive: true })
  mkdirSync(account, { recursive: true })
  const env = { ...process.env, HERMES_HOME: home, BENCH_HOME: home, HOME: account, NO_COLOR: '1' }
  const ours = spawnSync(join(REPO, '.venv', 'bin', 'hermes'), ['uninstall', '--gui-summary'], {
    env,
    encoding: 'utf8',
    timeout: 60_000,
  })
  expect(ours.status).toBe(0)
  const parsed = parseProbe(ours.stdout, null)
  expect(parsed).toMatchObject({
    hermesHome: home,
    userdataDir: join(account, '.config', 'Hermes'),
    probe: 'cli',
  })
  const [command = '', ...prefix] = (BASELINE ?? '').split(' ')
  const theirs = spawnSync(command, [...prefix, '-m', 'hermes_cli.main', 'uninstall', '--gui-summary'], {
    env,
    encoding: 'utf8',
    timeout: 120_000,
  })
  expect(theirs.status).toBe(0)
  expect(parseProbe(theirs.stdout, null)).toEqual(parsed)
})
