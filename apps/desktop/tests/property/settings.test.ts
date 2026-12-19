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
import { mkdirSync, symlinkSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { JsonFile } from '../../main/json-file.ts'
import { parseProfileId } from '@hermes/desktop-ipc'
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
/** Folders that exist, for the default project folder (a missing one reads as none). */
const projects = fresh()
const workA = join(projects, 'a')
const workB = join(projects, 'b')
const code = join(projects, 'code')
for (const folder of [workA, workB, code]) mkdirSync(folder)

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
        projectDir: fc.constantFrom(null, workA, workB),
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
          // main's default where nobody chose (4bc2efbeb3)
          keepAwake: 'while-working',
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
    writeFileSync(join(dir, 'project-dir.json'), JSON.stringify({ dir: code }, null, 2))
    writeFileSync(join(dir, 'data-url-read-max.json'), JSON.stringify({ maxMb: 64 }, null, 2))
    const settings = new Settings(dir)
    expect(settings.get()).toEqual({
      minimizeToTray: true,
      keepAwake: 'while-working',
      zoomLevel: 0.5,
      backgroundPrestage: false,
      disableF12: true,
      projectDir: code,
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

  test("main's keep-awake offer flag survives a change of mode, and is set once the offer was made", async () => {
    const dir = fresh()
    writeFileSync(join(dir, 'keep-awake.json'), JSON.stringify({ mode: 'off', offered: true }))
    const settings = new Settings(dir)
    expect(settings.keepAwakeOffered).toBe(true)
    await settings.set({ keepAwake: 'always' })
    expect(JSON.parse(readFileSync(join(dir, 'keep-awake.json'), 'utf8'))).toEqual({
      mode: 'always',
      offered: true,
    })

    const other = fresh()
    const first = new Settings(other)
    expect(first.keepAwakeOffered).toBe(false)
    await first.markKeepAwakeOffered()
    expect(new Settings(other).keepAwakeOffered).toBe(true)
    expect(new Settings(other).get().keepAwake).toBe('while-working')
  })

  test('a default project folder deleted since it was chosen reads as none, and back when it returns', () => {
    // main readDefaultProjectDir: a folder that is not there falls through to the next candidate
    // (HERMES_DESKTOP_CWD, home); otherwise a new chat starts in a folder the backend refuses.
    const dir = fresh()
    const gone = join(projects, 'gone')
    mkdirSync(gone)
    writeFileSync(join(dir, 'project-dir.json'), JSON.stringify({ dir: gone }))
    const settings = new Settings(dir)
    expect(settings.get().projectDir).toBe(gone)
    rmSync(gone, { recursive: true })
    expect(settings.get().projectDir).toBeNull()
    writeFileSync(gone, 'a file, not a folder')
    expect(settings.get().projectDir).toBeNull()
    rmSync(gone)
    mkdirSync(gone)
    expect(settings.get().projectDir).toBe(gone)
    expect(JSON.parse(readFileSync(join(dir, 'project-dir.json'), 'utf8'))).toEqual({ dir: gone })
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
      keepAwake: 'while-working',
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

const profile = (name: string) => {
  const value = parseProfileId(name)
  if (!value) throw new Error('Invalid test profile')
  return value
}

describe('Desktop profile owner across upgrades', () => {
  const local = { gateway: 'local', generation: 1 }
  const remote = { gateway: 'lab', generation: 2 }
  test('rename and delete track only the named machine and never revive a retired default', async () => {
    const dir = fresh()
    const path = join(dir, 'active-profile.json')
    const doc = {
      profile: 'work',
      defaultRoute: { connectionId: 'lab', profile: 'work', other: 5 },
      connectionProfiles: { lab: 'work', other: 'work' },
      extra: { kept: true },
    }
    writeFileSync(path, JSON.stringify(doc))
    const choice = new Settings(dir).activeProfile
    expect(choice.read(local).profile).toBeNull()
    expect(choice.read(remote).profile).toBe(profile('work'))
    const moved = { kind: 'moved' as const, profile: profile('work'), to: profile('team') }
    await choice.change(() => local.gateway, moved)
    expect(JSON.parse(readFileSync(path, 'utf8'))).toEqual({ ...doc, profile: 'team' })
    await choice.change(() => remote.gateway, moved)
    expect(JSON.parse(readFileSync(path, 'utf8'))).toEqual({
      ...doc,
      profile: 'team',
      defaultRoute: { ...doc.defaultRoute, profile: 'team' },
      connectionProfiles: { lab: 'team', other: 'work' },
    })
    await choice.change(() => remote.gateway, { kind: 'moved', profile: profile('team'), to: null })
    expect(JSON.parse(readFileSync(path, 'utf8'))).toEqual({
      ...doc,
      profile: 'team',
      defaultRoute: null,
      connectionProfiles: { other: 'work' },
    })
    expect(new Settings(dir).activeProfile.read(remote).initial).toBeNull()
  })
  test('an older rename or a retired gateway cannot replace a newer choice', async () => {
    const dir = fresh()
    const first = new Settings(dir).activeProfile
    const second = new Settings(dir).activeProfile
    await first.change(() => local.gateway, { kind: 'choose', profile: profile('a') })
    await second.change(() => local.gateway, { kind: 'choose', profile: profile('b') })
    await first.change(() => local.gateway, { kind: 'moved', profile: profile('a'), to: profile('renamed') })
    await expect(
      first.change(
        () => {
          throw new Error('retired')
        },
        { kind: 'choose', profile: profile('old') },
      ),
    ).rejects.toThrow('retired')
    expect(first.read(local).profile).toBe(profile('b'))
  })
  test('bad bytes are refused on write and cannot prevent a later retry', async () => {
    const dir = fresh()
    const path = join(dir, 'active-profile.json')
    const choice = new Settings(dir).activeProfile
    const choose = () => choice.change(() => local.gateway, { kind: 'choose', profile: profile('user') })
    writeFileSync(path, '{"unknown":')
    await expect(choose()).rejects.toThrow('active-profile.json')
    expect(readFileSync(path, 'utf8')).toBe('{"unknown":')
    writeFileSync(path, '{"unknown":12}')
    await choose()
    expect(JSON.parse(readFileSync(path, 'utf8'))).toEqual({
      unknown: 12,
      defaultRoute: { connectionId: 'local', profile: 'user' },
    })
  })
  test('tombstones and empty shells are gone, a dangling identity link is live, explicit launch wins', async () => {
    const dir = fresh()
    const path = join(dir, 'active-profile.json')
    const profiles = join(dir, 'profiles')
    mkdirSync(join(profiles, 'work'), { recursive: true })
    mkdirSync(join(profiles, '.deleted'))
    const choice = new Settings(dir).activeProfile
    const original = JSON.stringify({
      profile: 'work',
      defaultRoute: { connectionId: 'local', profile: 'work' },
    })
    writeFileSync(path, original)
    const launch = (name?: string) =>
      choice.launch(dir, name ? profile(name) : null, false, () => {
        throw new Error('unexpected write failure')
      })
    expect(await launch()).toBe(profile('default'))
    expect(choice.read(local).initial).toBeNull()
    writeFileSync(path, original)
    symlinkSync('missing', join(profiles, 'work', 'config.yaml'))
    expect(await launch()).toBe(profile('work'))
    expect(await launch('default')).toBe(profile('default'))
    expect(choice.read(local).profile).toBe(profile('work'))
    expect(choice.read(local).initial).toBeNull()
    writeFileSync(path, original)
    writeFileSync(join(profiles, '.deleted', 'work'), 'deleted')
    expect(await launch()).toBe(profile('default'))
    expect(choice.read(local).profile).toBeNull()
    expect(await launch('work')).toBe(profile('work'))
  })
  test('global and per-profile legacy remotes never select a namesake on this machine', async () => {
    for (const legacy of [
      { mode: 'remote', profiles: { work: {} } },
      { mode: 'cloud', profiles: { work: { mode: 'local' } } },
      { profiles: { work: { mode: 'ssh' } } },
    ]) {
      const dir = fresh()
      writeFileSync(join(dir, 'connection.json'), JSON.stringify(legacy))
      const path = join(dir, 'active-profile.json')
      const before = JSON.stringify({
        profile: 'work',
        defaultRoute: { connectionId: null, profile: 'work' },
      })
      writeFileSync(path, before)
      const choice = new Settings(dir).activeProfile
      expect(choice.read(local).profile).toBeNull()
      expect(
        await choice.launch(dir, null, false, () => {
          throw new Error('unexpected warning')
        }),
      ).toBe(profile('default'))
      expect(readFileSync(path, 'utf8')).toBe(before)
    }
  })
})

test('a legacy null route on a registry-primary remote must never refer to this device', async () => {
  const dir = fresh()
  const path = join(dir, 'active-profile.json')
  const before = JSON.stringify({ profile: 'work', defaultRoute: { connectionId: null, profile: 'work' } })
  writeFileSync(path, before)
  writeFileSync(
    join(dir, 'gateway-connections.json'),
    JSON.stringify({ version: 2, primary: 'lab', connections: [{ kind: 'remote', id: 'lab' }] }),
  )
  const choice = new Settings(dir).activeProfile
  expect(
    await choice.launch(dir, null, false, () => {
      throw new Error('unexpected warning')
    }),
  ).toBe(profile('default'))
  expect(choice.read({ gateway: 'local', generation: 1 }).profile).toBeNull()
  expect(readFileSync(path, 'utf8')).toBe(before)
})

test('the latest explicit agent choice survives overlapping writes and gateway removal', async () => {
  const dir = fresh()
  const choice = new Settings(dir).activeProfile
  await Promise.all(
    ['a', 'b', 'c', 'd'].map(name => choice.change(() => 'lab', { kind: 'choose', profile: profile(name) })),
  )
  expect(choice.read({ gateway: 'lab', generation: 1 }).profile).toBe(profile('d'))
  await choice.forgetGateway('other')
  expect(choice.read({ gateway: 'lab', generation: 1 }).profile).toBe(profile('d'))
  await choice.forgetGateway('lab')
  expect(new Settings(dir).activeProfile.read({ gateway: 'lab', generation: 2 }).initial).toBeNull()
})

test('an unreadable connection registry cannot silently reinterpret a legacy default as local', async () => {
  const dir = fresh()
  const path = join(dir, 'active-profile.json')
  const original = JSON.stringify({
    profile: 'private',
    defaultRoute: { connectionId: null, profile: 'private' },
  })
  writeFileSync(path, original)
  writeFileSync(join(dir, 'gateway-connections.json'), '{')
  const choice = new Settings(dir).activeProfile
  expect(
    await choice.launch(dir, null, false, () => {
      throw new Error('unexpected warning')
    }),
  ).toBe(profile('default'))
  expect(choice.read({ gateway: 'local', generation: 1 }).profile).toBeNull()
  expect(readFileSync(path, 'utf8')).toBe(original)
})
