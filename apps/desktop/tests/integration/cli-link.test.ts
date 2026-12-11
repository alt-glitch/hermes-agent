/**
 * Linking `~/.local/bin/hermes` to a bundled build's launcher, on real files: created when absent,
 * kept when already ours, repointed when ours but dangling (the app moved), and never touching a
 * file or a link someone else put there.
 */

import { afterAll, expect, test } from 'bun:test'
import { mkdirSync, mkdtempSync, readlinkSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { linkCli } from '../../main/cli-link.ts'

const TMP = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'
mkdirSync(TMP, { recursive: true })
const root = mkdtempSync(join(TMP, 'cli-link-'))
afterAll(() => rmSync(root, { recursive: true, force: true }))
const ours = (target: string): boolean => target.includes('/agent-payload/bin/')

test('created, kept, repointed, or left alone', async () => {
  const launcher = join(root, 'App.app', 'Contents', 'Resources', 'agent-payload', 'bin', 'hermes')
  mkdirSync(join(launcher, '..'), { recursive: true })
  writeFileSync(launcher, '#!/bin/sh\n')
  const bin = join(root, 'home', '.local', 'bin')
  expect(await linkCli(bin, launcher, ours)).toBe('created')
  expect(readlinkSync(join(bin, 'hermes'))).toBe(launcher)
  expect(await linkCli(bin, launcher, ours)).toBe('kept')

  rmSync(join(bin, 'hermes'))
  symlinkSync(join(root, 'Old.app', 'agent-payload', 'bin', 'hermes'), join(bin, 'hermes'))
  expect(await linkCli(bin, launcher, ours)).toBe('repointed')
  expect(readlinkSync(join(bin, 'hermes'))).toBe(launcher)

  rmSync(join(bin, 'hermes'))
  symlinkSync(join(root, 'checkout', '.hermes', 'bin', 'hermes'), join(bin, 'hermes'))
  expect(await linkCli(bin, launcher, ours)).toBe('foreign')
  rmSync(join(bin, 'hermes'))
  writeFileSync(join(bin, 'hermes'), '#!/bin/sh\n# the installer put me here\n')
  expect(await linkCli(bin, launcher, ours)).toBe('foreign')
})
