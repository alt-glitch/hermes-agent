/**
 * The profile's files on disk (main's change watcher): a change to `config.yaml` or to any skin file, made by
 * hand or by another program, reads the profile again, once per change; the first look only records; nothing is
 * looked at more often than once a second.
 */

import { expect, test } from 'bun:test'
import { mkdirSync, mkdtempSync, rmSync, utimesSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { ProfileFiles } from '../../src/run/profile-files'

const touch = (path: string, seconds: number) => utimesSync(path, seconds, seconds)

test('a moved config.yaml or skin file reads the profile again, once; the first look and quiet looks do not', async () => {
  const home = mkdtempSync(join(tmpdir(), 'profile-files-'))
  try {
    const config = join(home, 'config.yaml')
    writeFileSync(config, 'display:\n  skin: mine\n')
    let reads = 0
    const files = new ProfileFiles(
      () => home,
      async () => void (reads += 1),
    )
    await files.tick(0) // the first look records what is there
    expect(reads).toBe(0)
    await files.tick(1000)
    expect(reads).toBe(0)
    touch(config, 1_000_000)
    await files.tick(1500) // within the second: not looked at yet
    expect(reads).toBe(0)
    await files.tick(2000)
    expect(reads).toBe(1)
    await files.tick(3000)
    expect(reads).toBe(1)
    mkdirSync(join(home, 'skins'))
    writeFileSync(join(home, 'skins', 'mine.yaml'), 'name: mine\n') // a skin file appears
    await files.tick(4000)
    expect(reads).toBe(2)
    touch(join(home, 'skins', 'mine.yaml'), 2_000_000) // a live colour edit of it
    await files.tick(5000)
    expect(reads).toBe(3)
    writeFileSync(join(home, 'skins', 'notes.txt'), 'not a skin')
    rmSync(config) // gone counts as a change too
    await files.tick(6000)
    expect(reads).toBe(4)
    await files.tick(7000)
    expect(reads).toBe(4)
  } finally {
    rmSync(home, { recursive: true, force: true })
  }
})
