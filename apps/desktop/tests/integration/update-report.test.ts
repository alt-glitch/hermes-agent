/**
 * The report of an update handed to `hermes update`, from receipts on disk written the way the
 * rewrite's `hermes update` writes them (`<home>/logs/update_receipts/update_<stamp>_<pid>_<id>.json`,
 * `main`'s schema 1): a success is a log line and no dialog; a failure is `main`'s dialog with the
 * failed step's words, its buttons doing what they say; a receipt from before the hand-off is
 * not this run's; a record with no receipt waits an hour, then is forgotten. Each is reported once.
 */

import { afterAll, expect, test } from 'bun:test'
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { FileLogger } from '../../main/log.ts'
import { handoffLog, recordHandoff, reportHandoff, type ReportDeps } from '../../main/updates/report.ts'

const TMP = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'
mkdirSync(TMP, { recursive: true })
const root = mkdtempSync(join(TMP, 'report-'))
afterAll(() => rmSync(root, { recursive: true, force: true }))

const iso = (ms: number): string => new Date(ms).toISOString().replace(/\.\d{3}Z$/, '+00:00')

function receipt(home: string, startedAt: number, outcome: string, steps: object[] = [], code = 0): void {
  const folder = join(home, 'logs', 'update_receipts')
  mkdirSync(folder, { recursive: true })
  const stamp = iso(startedAt).replace(/[-:]/g, '').replace('T', '_').slice(0, 15)
  writeFileSync(
    join(folder, `update_${stamp}_4242_${Math.random().toString(16).slice(2)}.json`),
    JSON.stringify({
      schema: 1,
      kind: 'update',
      argv: ['update', '--desktop-handoff', '--desktop-pid', '99', '--relaunch', '/opt/Hermes/hermes'],
      pid: 4242,
      started_at: iso(startedAt),
      outcome,
      steps,
      exit_code: code,
    }),
  )
}

let n = 0
function world(now: number, answer = 2) {
  const dir = join(root, `w${(n += 1)}`)
  const [userData, home] = [join(dir, 'user-data'), join(dir, 'home')]
  mkdirSync(userData, { recursive: true })
  mkdirSync(home, { recursive: true })
  const asked: { message: string; detail: string; buttons: string[] }[] = []
  const did: string[] = []
  const deps: ReportDeps = {
    userData,
    home,
    log: new FileLogger(join(home, 'logs', 'desktop.log')),
    now: () => now,
    ask: async options => {
      asked.push(options)
      return answer
    },
    openUpdates: () => did.push('open-updates'),
    reveal: path => did.push(`reveal ${path}`),
  }
  return { userData, home, deps, asked, did, record: () => existsSync(join(userData, 'update-handoff.json')) }
}

test('a successful hand-off is logged, not shown, and reported once', async () => {
  const t = Date.parse('2026-12-11T10:00:00Z')
  const w = world(t + 60_000)
  recordHandoff(w.userData, 99, t)
  receipt(w.home, t + 2000, 'success')
  await reportHandoff(w.deps)
  expect(w.asked).toEqual([])
  expect(w.record()).toBe(false)
})

test("a failed hand-off shows main's dialog with the failed step, and its buttons work", async () => {
  const t = Date.parse('2026-12-11T10:00:00Z')
  for (const [answer, expected] of [
    [0, 'open-updates'],
    [1, 'reveal'],
  ] as const) {
    const w = world(t + 60_000, answer)
    recordHandoff(w.userData, 99, t)
    receipt(w.home, t - 3_600_000, 'failure', [{ name: 'fetch', ok: false, detail: 'an older run' }], 1)
    receipt(
      w.home,
      t + 1000,
      'failure',
      [
        { name: 'resolve', ok: true, detail: '' },
        { name: 'install', ok: false, detail: 'pm install failed: no network' },
      ],
      1,
    )
    await reportHandoff(w.deps)
    expect(w.asked).toHaveLength(1)
    expect(w.asked[0]).toMatchObject({
      message: 'Hermes couldn’t finish updating',
      buttons: ['Try again', 'Open log', 'Close'],
    })
    expect(w.asked[0]?.detail).toEndWith('Details: pm install failed: no network')
    expect(w.did[0]).toStartWith(expected)
    if (answer === 1) expect(w.did[0]).toBe(`reveal ${handoffLog(w.home)}`)
    await reportHandoff(w.deps)
    expect(w.asked).toHaveLength(1)
  }
})

test('no receipt yet: the record waits; after an hour it is forgotten; an older run is not this one', async () => {
  const t = Date.parse('2026-12-11T10:00:00Z')
  const w = world(t + 10 * 60_000)
  recordHandoff(w.userData, 99, t)
  receipt(w.home, t - 60_000, 'failure', [], 1)
  await reportHandoff(w.deps)
  expect(w.asked).toEqual([])
  expect(w.record()).toBe(true)
  const later = { ...w.deps, now: () => t + 2 * 3_600_000 }
  await reportHandoff(later)
  expect(w.record()).toBe(false)
  expect(w.asked).toEqual([])
})
