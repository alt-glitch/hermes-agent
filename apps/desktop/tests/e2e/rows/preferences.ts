import { expect } from 'bun:test'
import { readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { until } from '../harness.ts'
import type { Driver } from '../harness.ts'
import type { Rows } from '../rows.ts'

interface Snapshot {
  generation: string
  revision: number
  values: Record<string, string>
}

const file = (d: Driver): string => join(d.app.home, 'ui-preferences.json')

export const preferencesRows = (d: () => Driver): Rows => ({
  'prefs.write': async () => {
    const first = await d().invoke<{ snapshot: Snapshot; conflicts: string[] }>('prefs.write', {
      changes: [{ key: 'hermes.desktop.theme', value: 'dark' }],
    })
    expect(first.snapshot.values['hermes.desktop.theme']).toBe('dark')
    // An edit made on a stale view is refused for that key and leaves the value alone.
    const stale = await d().invoke<{ snapshot: Snapshot; conflicts: string[] }>('prefs.write', {
      changes: [{ key: 'hermes.desktop.theme', value: 'light', base: 'system' }],
    })
    expect(stale.conflicts).toEqual(['hermes.desktop.theme'])
    expect(stale.snapshot.values['hermes.desktop.theme']).toBe('dark')
    expect(await d().refused('prefs.write', { changes: [{ key: 'other.key', value: 'x' }] })).toContain('key')
  },
  'prefs.read': async () => {
    const snapshot = await d().invoke<Snapshot>('prefs.read')
    expect(snapshot.values['hermes.desktop.theme']).toBe('dark')
    const onDisk = JSON.parse(readFileSync(file(d()), 'utf8')) as Snapshot & { version: number }
    expect(onDisk).toMatchObject({ version: 1, revision: snapshot.revision, generation: snapshot.generation })
  },
  'prefs.changed': async () => {
    // Another writer (the web app) changes the file: every window hears of it.
    const onDisk = JSON.parse(readFileSync(file(d()), 'utf8')) as Snapshot
    writeFileSync(
      file(d()),
      JSON.stringify({
        ...onDisk,
        revision: onDisk.revision + 1,
        values: { ...onDisk.values, 'hermes-desktop-x': '1' },
      }),
    )
    await until(
      async () =>
        ((await d().pushes('prefs.changed')) as Snapshot[]).some(s => s.values['hermes-desktop-x'] === '1') ||
        null,
      10_000,
      'the outside change',
    )
  },
})
