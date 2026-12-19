/**
 * `ui-preferences.json` on real files: a file `main` or its Python twin wrote loads, keeps the
 * keys this build does not know, and keeps its generation; an unreadable file is kept aside and
 * the next write starts a new generation; a seed write only fills what is missing; a held lock
 * makes a writer wait, and a stale one (older than 10 s) is broken.
 */

import { afterAll, expect, test } from 'bun:test'
import {
  existsSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  rmSync,
  utimesSync,
  writeFileSync,
} from 'node:fs'
import { join } from 'node:path'
import { Preferences } from '../../main/preferences.ts'

const TMP = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'
mkdirSync(TMP, { recursive: true })
const root = mkdtempSync(join(TMP, 'prefs-int-'))
afterAll(() => rmSync(root, { recursive: true, force: true }))
let n = 0
const home = (): string => {
  const dir = join(root, String((n += 1)))
  mkdirSync(dir)
  return dir
}

test('concurrent launches migrate only the old shell choice and bump the revision once', async () => {
  const dir = home()
  const path = join(dir, 'ui-preferences.json')
  const choice = 'hermes.desktop.agentShell.v1'
  const values = { [choice]: 'false', 'hermes.desktop.theme': 'dark', future: { draft: 'keep' } }
  const original = { version: 1, generation: 'prior', revision: 42, values, extra: [1, 2] }
  writeFileSync(path, JSON.stringify(original))
  await Promise.all([new Preferences(dir).migrateShell(), new Preferences(dir).migrateShell()])
  expect(JSON.parse(readFileSync(path, 'utf8'))).toEqual({
    ...original,
    revision: 43,
    values: { ...values, [choice]: 'true' },
  })
})

test('shell migration leaves an absent, damaged, current or newer document untouched', async () => {
  const prefs = new Preferences(home())
  await prefs.migrateShell()
  expect(existsSync(prefs.path)).toBe(false)
  for (const raw of [
    '{damaged',
    '{"version":1,"values":{"hermes.desktop.agentShell.v1":"true"}}',
    '{"version":2,"values":{"hermes.desktop.agentShell.v1":"false"}}',
  ]) {
    writeFileSync(prefs.path, raw)
    await prefs.migrateShell()
    expect(readFileSync(prefs.path, 'utf8')).toBe(raw)
  }
})

test('a delayed plugin approval cannot undo a later disable in another window', async () => {
  const dir = home()
  const first = new Preferences(dir)
  const second = new Preferences(dir)
  const key = 'hermes.desktop.plugin.approved.v1/trail'
  const unrelated = 'hermes.desktop.theme'
  await first.write([{ key, value: 'reviewed', expected: null }])
  await second.write([{ key, value: null }])
  await expect(
    first.write([
      { key: unrelated, value: 'dark' },
      { key, value: 'reviewed', expected: 'reviewed' },
    ]),
  ).rejects.toThrow('changed in another window')
  const result = await second.read()
  expect(result.values[key]).toBeUndefined()
  expect(result.values[unrelated]).toBeUndefined()
  await first.write([{ key, value: 're-reviewed', expected: null }])
  expect((await second.read()).values[key]).toBe('re-reviewed')
})

test('a file main wrote loads and keeps what this build does not know', async () => {
  const dir = home()
  const written = {
    version: 1,
    generation: 'g1',
    revision: 7,
    values: { 'hermes.desktop.theme': 'dark', 'hermes-desktop-n': 3 },
    extra: true,
  }
  writeFileSync(join(dir, 'ui-preferences.json'), `﻿${JSON.stringify(written)}`)
  const prefs = new Preferences(dir)
  expect(await prefs.read()).toEqual({
    generation: 'g1',
    revision: 7,
    values: { 'hermes.desktop.theme': 'dark' },
  })
  await prefs.write([{ key: 'hermes-desktop-a', value: 'x' }])
  const after = JSON.parse(readFileSync(join(dir, 'ui-preferences.json'), 'utf8')) as Record<string, unknown>
  expect(after).toMatchObject({ version: 1, generation: 'g1', revision: 8, extra: true })
})

test('an unreadable file is kept aside and the write starts a new generation', async () => {
  const dir = home()
  writeFileSync(join(dir, 'ui-preferences.json'), '{not json')
  const prefs = new Preferences(dir)
  expect((await prefs.read()).revision).toBe(0)
  const { snapshot } = await prefs.write([{ key: 'hermes-desktop-a', value: 'x' }])
  expect(snapshot.revision).toBe(1)
  expect(snapshot.generation).toMatch(/^[0-9a-f]{16}$/)
  expect(readdirSync(dir).some(name => name.startsWith('ui-preferences.json.corrupt-'))).toBe(true)
})

test('a seed write only adds what the store lacks', async () => {
  const prefs = new Preferences(home())
  await prefs.write([{ key: 'hermes-desktop-a', value: 'mine' }])
  const { snapshot } = await prefs.write(
    [
      { key: 'hermes-desktop-a', value: 'seed' },
      { key: 'hermes-desktop-b', value: 'seed' },
    ],
    true,
  )
  expect(snapshot.values).toEqual({ 'hermes-desktop-a': 'mine', 'hermes-desktop-b': 'seed' })
})

test('a held lock makes the writer wait; a stale one is broken', async () => {
  const dir = home()
  const lock = join(dir, 'ui-preferences.json.lock')
  mkdirSync(lock)
  writeFileSync(join(lock, 'owner'), 'someone-else')
  const prefs = new Preferences(dir)
  // Elapsed time on the monotonic clock: the wall clock can step (WSL's time sync did, by -147 ms).
  const started = performance.now()
  setTimeout(() => rmSync(lock, { recursive: true, force: true }), 300)
  await prefs.write([{ key: 'hermes-desktop-a', value: '1' }])
  expect(performance.now() - started).toBeGreaterThanOrEqual(250)
  mkdirSync(lock)
  const old = (Date.now() - 60_000) / 1000
  utimesSync(lock, old, old)
  await prefs.write([{ key: 'hermes-desktop-a', value: '2' }])
  expect(existsSync(lock)).toBe(false)
  expect((await prefs.read()).values['hermes-desktop-a']).toBe('2')
})
