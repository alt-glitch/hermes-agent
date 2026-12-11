/**
 * Bug class D-PREF (desktop-electron survey §5.10, §6.10): `main` kept about 30 one-preference
 * files, each with its own read and write, and `updates.json` had two unlocked writers, so two
 * changes close together could each read the old file and the second write dropped the first.
 *
 * Here: generated batches of concurrent changes to one file, and to the settings as a whole,
 * started without waiting for each other. Afterwards the file on disk and the value in memory both
 * hold the result of applying every change in call order, keys the app does not know survive, and
 * a fresh reader of the same files sees the same settings.
 */

import { afterAll, describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { JsonFile } from '../../main/json-file.ts'
import { Settings } from '../../main/settings.ts'

const TMP = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'
const dirs: string[] = []
const fresh = (): string => {
  const dir = mkdtempSync(join(TMP, 'settings-'))
  dirs.push(dir)
  return dir
}
afterAll(() => {
  for (const dir of dirs) rmSync(dir, { recursive: true, force: true })
})

type Counters = Readonly<Record<string, number>>

describe('settings store', () => {
  test('concurrent read-modify-writes to one file lose nothing and keep unknown keys', async () => {
    await fc.assert(
      fc.asyncProperty(
        fc.array(fc.constantFrom('a', 'b', 'c', 'd'), { minLength: 1, maxLength: 40 }),
        async keys => {
          const dir = fresh()
          const path = join(dir, 'counters.json')
          writeFileSync(path, JSON.stringify({ unknown: { kept: true } }))
          const file = new JsonFile<Counters>(path, {
            decode: raw =>
              typeof raw['counts'] === 'object' && raw['counts'] !== null ? (raw['counts'] as Counters) : {},
            encode: counts => ({ counts }),
          })
          await Promise.all(keys.map(key => file.update(c => ({ ...c, [key]: (c[key] ?? 0) + 1 }))))
          const expected: Record<string, number> = {}
          for (const key of keys) expected[key] = (expected[key] ?? 0) + 1
          expect(file.get()).toEqual(expected)
          const onDisk = JSON.parse(readFileSync(path, 'utf8')) as Record<string, unknown>
          expect(onDisk).toEqual({ unknown: { kept: true }, counts: expected })
        },
      ),
      { numRuns: 40 },
    )
  })

  test('concurrent settings changes end in the last value per setting, on disk too', async () => {
    const change = fc.record(
      {
        minimizeToTray: fc.boolean(),
        keepAwake: fc.constantFrom('off' as const, 'while-working' as const, 'always' as const),
        zoomLevel: fc.integer({ min: -90, max: 90 }).map(n => n / 10),
        backgroundPrestage: fc.boolean(),
        disableF12: fc.boolean(),
        projectDir: fc.constantFrom(null, '/work/a', '/work/b'),
        dataUrlReadMaxMb: fc.integer({ min: 1, max: 4096 }),
      },
      { requiredKeys: [] },
    )
    await fc.assert(
      fc.asyncProperty(fc.array(change, { minLength: 1, maxLength: 20 }), async changes => {
        const dir = fresh()
        writeFileSync(join(dir, 'updates.json'), JSON.stringify({ branch: 'main' }))
        const settings = new Settings(dir)
        await Promise.all(changes.map(c => settings.set(c)))
        const expected = {
          minimizeToTray: false,
          keepAwake: 'off',
          zoomLevel: 0,
          backgroundPrestage: true,
          disableF12: false,
          projectDir: null,
          dataUrlReadMaxMb: 16,
          ...Object.assign({}, ...changes),
        }
        expect(settings.get()).toEqual(expected)
        expect(new Settings(dir).get()).toEqual(expected)
        expect(JSON.parse(readFileSync(join(dir, 'updates.json'), 'utf8'))['branch']).toBe('main')
      }),
      { numRuns: 40 },
    )
  })

  test('the files an existing install has load as they are', () => {
    const dir = fresh()
    writeFileSync(join(dir, 'minimize-to-tray.json'), JSON.stringify({ enabled: true }))
    writeFileSync(join(dir, 'keep-awake.json'), JSON.stringify({ mode: 'while-working', offered: true }))
    writeFileSync(join(dir, 'zoom-state.json'), JSON.stringify({ zoomLevel: 0.5 }))
    writeFileSync(join(dir, 'updates.json'), JSON.stringify({ branch: 'main', backgroundPrestage: false }))
    writeFileSync(
      join(dir, 'window-state.json'),
      JSON.stringify({
        x: 10,
        y: 20,
        width: 1400,
        height: 900,
        isMaximized: true,
        boundsCapturedFullScreen: false,
      }),
    )
    writeFileSync(
      join(dir, 'active-profile.json'),
      JSON.stringify({ profile: 'work', defaultRoute: { connectionId: null, profile: 'work' } }),
    )
    writeFileSync(join(dir, 'disable-f12.json'), JSON.stringify({ on: true }, null, 2))
    writeFileSync(join(dir, 'project-dir.json'), JSON.stringify({ dir: '/home/me/code' }, null, 2))
    writeFileSync(join(dir, 'data-url-read-max.json'), JSON.stringify({ maxMb: 64 }, null, 2))
    const settings = new Settings(dir)
    expect(settings.get()).toEqual({
      minimizeToTray: true,
      keepAwake: 'while-working',
      zoomLevel: 0.5,
      backgroundPrestage: false,
      disableF12: true,
      projectDir: '/home/me/code',
      dataUrlReadMaxMb: 64,
    })
    expect(settings.window.get()).toEqual({
      x: 10,
      y: 20,
      width: 1400,
      height: 900,
      isMaximized: true,
      boundsCapturedFullScreen: false,
    })
    expect(settings.activeProfile.get()).toBe('work' as never)
  })

  test('garbage files read as the defaults instead of failing the start', () => {
    const dir = fresh()
    for (const name of [
      'minimize-to-tray',
      'keep-awake',
      'zoom-state',
      'updates',
      'window-state',
      'active-profile',
      'disable-f12',
      'project-dir',
      'data-url-read-max',
    ]) {
      writeFileSync(join(dir, `${name}.json`), '{not json')
    }
    const settings = new Settings(dir)
    expect(settings.get()).toEqual({
      minimizeToTray: false,
      keepAwake: 'off',
      zoomLevel: 0,
      backgroundPrestage: true,
      disableF12: false,
      projectDir: null,
      dataUrlReadMaxMb: 16,
    })
    expect(settings.window.get()).toBeNull()
    expect(settings.activeProfile.get()).toBeNull()
  })
})
