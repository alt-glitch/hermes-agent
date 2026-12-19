/**
 * T18 (notes/bugclasses/desktop-tui-state.md): concurrent read-modify-write drops another
 * writer's change. `gateway-connections.json` and its tokens file have several writers on every
 * machine (this app, the Python twin, the Web app), each changing its own entries.
 *
 * 1. Two real writer processes on one store, each running a generated script of saves and removes
 *    on entries only it touches, started together so their writes interleave. Afterwards the file
 *    holds exactly what each acknowledged (every save it kept, none it removed) plus this device,
 *    the revision counts every write, and no lock or temporary file is left.
 * 2. The lock protocol under stale breaks: two processes whose read-modify-writes hold the lock for
 *    generated times longer than the stale limit, so each breaks the other's lock (as a writer
 *    that stalled past 10 s, or a token refresh waiting on its POST, would have it broken). A writer
 *    whose lock was taken must not replace the file; every acknowledged change survives.
 *
 * Broken variants, output kept in `tmp/desktop-main/evidence/`:
 * - `connections-broken-nolock.txt`: the store's write without the lock loses saves (property 1);
 * - `connections-broken-nocheck.txt`: no ownership check before the rename loses saves (property 2).
 */

import { afterAll, describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, utimesSync } from 'node:fs'
import { join } from 'node:path'

import { withLock } from '../../main/shared-file.ts'

const TMP = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'
const ROOT = join(import.meta.dir, '..', '..')
const module = (name: string): string => JSON.stringify(join(ROOT, 'main', 'connections', name))
const dirs: string[] = []
afterAll(() => {
  for (const dir of dirs) rmSync(dir, { recursive: true, force: true })
})

const fresh = (): string => {
  mkdirSync(TMP, { recursive: true })
  const dir = mkdtempSync(join(TMP, 'conn-t18-'))
  dirs.push(dir)
  return dir
}

type Op = { readonly op: 'save'; readonly hold: number } | { readonly op: 'remove'; readonly hold: number }

/** Retries a change refused as busy; the label is popped only once a remove is acknowledged. */
const SCRIPT_LOOP = `
const JITTER_MS = 4 * (typeof STALE_MS === 'number' ? STALE_MS : 2)
const kept = []
let writes = 0
for (const step of JSON.parse(script)) {
  for (;;) {
    try {
      if (step.op === 'save') {
        const label = name + '-' + writes
        await save(label, step.hold)
        kept.push(label)
      } else if (kept.length > 0) {
        await remove(kept.at(-1), step.hold)
        kept.pop()
      } else break
      writes += 1
      break
    } catch (error) {
      if (!String(error).includes('busy')) throw error
      // Jitter, so two writers that keep breaking each other's stale locks drift apart.
      await new Promise(resolve => setTimeout(resolve, Math.random() * JITTER_MS))
    }
  }
}
console.log(JSON.stringify({ kept, writes }))
`

/** Saves and removes through the store, as the app does. */
const STORE_WRITER = `
import { ConnectionStore } from ${module('store.ts')}
import { removeEntry, saveEntry } from ${module('registry.ts')}
const [root, userData, name, script] = process.argv.slice(1)
const store = new ConnectionStore({ root, userData, decrypt: () => '', log: () => {} })
const save = label => store.update(r => saveEntry(r, { kind: 'remote', label, url: 'http://' + label + '.test:1', token: 't' }).registry)
const remove = label => store.update(r => removeEntry(r, label))
${SCRIPT_LOOP}`

/** Read-modify-writes through the lock that hold it for \`hold\` ms, with a 2 ms stale limit. */
/**
 * The stale limit of the stale-break property, and its holds: longer than the limit, so each writer
 * breaks the other's lock mid change. The guarantee is "no writer replaces the file once its lock is
 * taken" up to how long the writer can be descheduled between its last ownership check and its
 * rename (a lock directory has no fencing; main's Python writer has the same window). At 2 ms a
 * loaded host (load 55-65, desktop-host's shuffled runs) stalls longer than that inside the window,
 * so the limit is 10 ms here (10 s in the app) and the holds past it.
 */
const STALE_MS = 10

const SLOW_WRITER = `
const STALE_MS = ${STALE_MS}
import { readDoc, replaceDoc, withLock } from ${JSON.stringify(join(ROOT, 'main', 'shared-file.ts'))}
const [file, , name, script] = process.argv.slice(1)
const timing = { waitMs: 5000, staleMs: STALE_MS, pollMs: 1 }
const change = (apply, hold) => withLock(file, async stillOurs => {
  const { doc, corrupt } = readDoc(file)
  const items = { ...(doc?.items ?? {}) }
  await new Promise(resolve => setTimeout(resolve, hold))
  apply(items)
  replaceDoc(file, { items }, corrupt, stillOurs)
}, timing)
const save = (label, hold) => change(items => { items[label] = true }, hold)
const remove = (label, hold) => change(items => { delete items[label] }, hold)
${SCRIPT_LOOP}`

interface Outcome {
  readonly kept: string[]
  readonly writes: number
}

async function run(code: string, args: readonly string[]): Promise<Outcome> {
  const child = Bun.spawn([process.execPath, '--no-install', '-e', code, ...args], {
    cwd: ROOT,
    stdout: 'pipe',
    stderr: 'pipe',
  })
  const [out, err, exit] = await Promise.all([
    new Response(child.stdout).text(),
    new Response(child.stderr).text(),
    child.exited,
  ])
  if (exit !== 0) throw new Error(`writer failed (${exit}): ${err}`)
  return JSON.parse(out.trim().split('\n').at(-1) ?? '{}') as Outcome
}

const script = (maxHold: number) =>
  fc.array(
    fc.record({
      op: fc.oneof({ weight: 3, arbitrary: fc.constant('save' as const) }, fc.constant('remove' as const)),
      hold:
        maxHold === 0
          ? fc.constant(0)
          : fc.oneof(
              { weight: 3, arbitrary: fc.constant(0) },
              fc.integer({ min: maxHold / 2 + 1, max: maxHold }),
            ),
    }) as fc.Arbitrary<Op>,
    { minLength: 5, maxLength: 25 },
  )

const leftovers = (dir: string): string[] =>
  readdirSync(dir).filter(name => name.endsWith('.lock') || name.endsWith('.tmp'))

describe('saved connections store: concurrent writers', () => {
  test('T18: two processes saving and removing their own entries lose nothing', async () => {
    await fc.assert(
      fc.asyncProperty(script(0), script(0), async (a, b) => {
        const dir = fresh()
        const root = join(dir, 'home')
        const [one, two] = await Promise.all([
          run(STORE_WRITER, [root, join(dir, 'user-data-a'), 'a', JSON.stringify(a)]),
          run(STORE_WRITER, [root, join(dir, 'user-data-b'), 'b', JSON.stringify(b)]),
        ])
        const doc = JSON.parse(readFileSync(join(root, 'gateway-connections.json'), 'utf8')) as {
          connections: { label: string }[]
          revision: number
        }
        expect(doc.connections.map(c => c.label).toSorted()).toEqual(
          ['This device', ...one.kept, ...two.kept].toSorted(),
        )
        // Each user-data dir was imported once; every acknowledged change is one revision.
        expect(doc.revision).toBe(one.writes + two.writes + 2)
        expect(leftovers(root)).toEqual([])
      }),
      { numRuns: 25 },
    )
  }, 120_000)

  test('T18: a writer whose lock was broken as stale never replaces the file', async () => {
    await fc.assert(
      fc.asyncProperty(script(STALE_MS * 2), script(STALE_MS * 2), async (a, b) => {
        const dir = fresh()
        const file = join(dir, 'gateway-connections.json')
        const [one, two] = await Promise.all([
          run(SLOW_WRITER, [file, '', 'a', JSON.stringify(a)]),
          run(SLOW_WRITER, [file, '', 'b', JSON.stringify(b)]),
        ])
        const items = Object.keys(
          (JSON.parse(readFileSync(file, 'utf8')) as { items: Record<string, true> }).items,
        )
        expect(items.toSorted()).toEqual([...one.kept, ...two.kept].toSorted())
        expect(leftovers(dir)).toEqual([])
      }),
      { numRuns: 25 },
    )
  }, 120_000)
})

/** Takes the lock of the file in argv[1], says so, and holds it until killed. */
const HOLDER = `
import { withLock } from ${JSON.stringify(join(ROOT, 'main', 'shared-file.ts'))}
const [file] = process.argv.slice(1)
await withLock(file, () => {
  console.log('held')
  return new Promise(() => {})
})
`

describe('shared-file lock: a holder that is gone', () => {
  // The 3 s wait and 10 s stale limit are the app's own (LOCK_TIMING): a writer must not lose a
  // save to a lock nobody holds any more (a window or a second app that quit or crashed mid-write).
  test('a writer killed while holding the lock does not hold the file past one wait', async () => {
    const file = join(fresh(), 'ui-preferences.json')
    const child = Bun.spawn([process.execPath, '--no-install', '-e', HOLDER, file], {
      cwd: ROOT,
      stdout: 'pipe',
      stderr: 'pipe',
    })
    try {
      const reader = child.stdout.getReader()
      const first = await reader.read()
      expect(new TextDecoder().decode(first.value)).toContain('held')
      child.kill('SIGKILL')
      await child.exited
      const started = performance.now()
      expect(await withLock(file, () => 'written')).toBe('written')
      expect(performance.now() - started).toBeLessThan(3000)
      expect(leftovers(join(file, '..'))).toEqual([])
    } finally {
      child.kill('SIGKILL')
    }
  }, 20_000)

  test('a lock its maker never signed is taken once it is a second old', async () => {
    const file = join(fresh(), 'ui-preferences.json')
    // What a writer that died between making the lock and signing it leaves: an empty directory.
    mkdirSync(`${file}.lock`)
    const past = new Date(Date.now() - 2000)
    utimesSync(`${file}.lock`, past, past)
    const started = performance.now()
    expect(await withLock(file, () => 'written')).toBe('written')
    expect(performance.now() - started).toBeLessThan(3000)
  }, 20_000)
})
