/**
 * The `config.yaml` keys the app reads itself, from real files: every shape users write (block
 * list, flow list, one string, quoted values), wrong types ignored and named, a broken file never
 * blocking the launch, and the switches merged with what the command line already has.
 */

import { afterAll, expect, test } from 'bun:test'
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { launchSwitches, NO_CONFIG, readDesktopConfig } from '../../main/desktop-config.ts'

const TMP = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'
mkdirSync(TMP, { recursive: true })
const root = mkdtempSync(join(TMP, 'config-'))
afterAll(() => rmSync(root, { recursive: true, force: true }))
let n = 0
const home = (yaml: string | null): string => {
  const dir = join(root, String((n += 1)))
  mkdirSync(dir)
  if (yaml !== null) writeFileSync(join(dir, 'config.yaml'), yaml)
  return dir
}

test('every shape of the desktop keys users write', async () => {
  const block = await readDesktopConfig(
    home(
      `model:\n  default: x\ndesktop:\n  electron_flags:\n    - --enable-features=Foo\n    - "--force-device-scale-factor=2"\n  renderer_max_old_space_mb: 4096\n  renderer_accessibility: "on"\n  ssh_path: "C:\\\\Git\\\\usr\\\\bin\\\\ssh.exe"\n  ssh_connect_timeout: 20\nupdates:\n  desktop_feed_base_url: https://feed.example/\n`,
    ),
  )
  expect(block).toEqual({
    electronFlags: ['--enable-features=Foo', '--force-device-scale-factor=2'],
    rendererMaxOldSpaceMb: 4096,
    rendererAccessibility: true,
    sshPath: 'C:\\Git\\usr\\bin\\ssh.exe',
    sshConnectTimeoutS: 20,
    sshForwardTimeoutS: null,
    updateFeedBase: 'https://feed.example',
    ignored: [],
  })
  const flow = await readDesktopConfig(
    home('desktop: {electron_flags: [--a, --b=1], renderer_accessibility: false}\n'),
  )
  expect(flow.electronFlags).toEqual(['--a', '--b=1'])
  expect(flow.rendererAccessibility).toBe(false)
  const one = await readDesktopConfig(home("desktop:\n  electron_flags: '--a --b'\n"))
  expect(one.electronFlags).toEqual(['--a', '--b'])
})

test('wrong types are ignored and named; a broken or missing file is no config', async () => {
  const wrong = await readDesktopConfig(
    home('desktop:\n  renderer_max_old_space_mb: lots\n  electron_flags: {a: 1}\n'),
  )
  expect(wrong.rendererMaxOldSpaceMb).toBeNull()
  expect(wrong.electronFlags).toEqual([])
  expect(wrong.ignored).toEqual(['desktop.electron_flags', 'desktop.renderer_max_old_space_mb'])
  expect((await readDesktopConfig(home('desktop: [unclosed\n'))).ignored).toEqual([
    'config.yaml (not valid YAML)',
  ])
  expect(await readDesktopConfig(home(null))).toBe(NO_CONFIG)
  expect(await readDesktopConfig(home('model:\n  default: x\n'))).toBe(NO_CONFIG)
})

test('switches: the command line wins, and every --js-flags source becomes one switch', () => {
  const config = {
    ...NO_CONFIG,
    electronFlags: ['--js-flags=--expose-gc', '--ozone-platform=x11', '--foo'],
    rendererMaxOldSpaceMb: 2048,
  }
  expect(launchSwitches(config, ['hermes', '--ozone-platform=wayland', '--js-flags', '--lite-mode'])).toEqual(
    [{ name: 'foo' }, { name: 'js-flags', value: '--lite-mode --expose-gc --max-old-space-size=2048' }],
  )
  // A heap ceiling already given on the command line is not overridden.
  expect(launchSwitches(config, ['hermes', '--js-flags=--max-old-space-size=512'])).toContainEqual({
    name: 'js-flags',
    value: '--max-old-space-size=512 --expose-gc',
  })
})
