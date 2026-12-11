/**
 * Finding and installing the Hermes runtime, on real files.
 *
 * - Where `hermes` is looked for agrees with how pm lays an install out: built as real trees,
 *   each rung wins over the ones after it, and an unrelated `hermes` on PATH is never used.
 * - The installer's stage protocol agrees with pm's installer: the real `packaging/install.sh`
 *   (this tree's once pm's branch is merged, or `HERMES_PM_INSTALL_SH`) prints a manifest this
 *   app parses. Skipped when neither is present.
 */

import { afterAll, describe, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { chmodSync, existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { parseFrame, parseManifest } from '../../main/install.ts'
import { locateHermes } from '../../main/locate.ts'
import type { LocateInput } from '../../main/locate.ts'

const TMP = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'
const REPO = join(import.meta.dir, '..', '..', '..', '..')
const dirs: string[] = []

afterAll(() => {
  for (const dir of dirs) rmSync(dir, { recursive: true, force: true })
})

function tree(): { root: string; touch: (path: string) => string } {
  mkdirSync(TMP, { recursive: true })
  const root = mkdtempSync(join(TMP, 'locate-'))
  dirs.push(root)
  return {
    root,
    touch: path => {
      const full = join(root, path)
      mkdirSync(dirname(full), { recursive: true })
      writeFileSync(full, '#!/bin/sh\n')
      chmodSync(full, 0o755)
      return full
    },
  }
}

const inputs = (root: string, more: Partial<LocateInput> = {}): LocateInput => ({
  platform: 'linux',
  resourcesPath: join(root, 'resources'),
  override: null,
  overrideRoot: join(root, 'dev-checkout'),
  sourceRoot: join(root, 'repo'),
  hermesHome: join(root, 'home', '.hermes'),
  home: join(root, 'home'),
  ...more,
})

const windowsExists = (path: string): boolean => existsSync(path.replaceAll('\\', '/'))

describe('locate', () => {
  test('each rung wins over the ones after it, and PATH is never searched', () => {
    const { root, touch } = tree()
    // Lowest first, so each step adds a rung that must take over.
    touch('bin-on-path/hermes')
    const steps: [string, string][] = [
      ['home/.hermes/bin/hermes', 'launcher'],
      ['home/.local/bin/hermes', 'launcher'],
      ['home/.hermes/hermes-agent/venv/bin/hermes', 'install'],
      ['home/.hermes/hermes-agent/.hermes/bin/hermes', 'install'],
      ['repo/.venv/bin/hermes', 'source'],
      ['repo/.hermes/bin/hermes', 'source'],
      ['dev-checkout/.venv/bin/hermes', 'checkout'],
      ['dev-checkout/.hermes/bin/hermes', 'checkout'],
      ['resources/agent-payload/bin/hermes', 'bundle'],
    ]
    expect(locateHermes(inputs(root))).toBeNull()
    for (const [path, source] of steps) {
      const command = touch(path)
      expect(locateHermes(inputs(root))).toEqual({ command, source } as never)
    }
    expect(locateHermes(inputs(root, { override: '/opt/hermes' }))).toEqual({
      command: '/opt/hermes',
      source: 'override',
    })
  })

  test('ignoring existing installs leaves only this home and the bundle', () => {
    const { root, touch } = tree()
    touch('repo/.venv/bin/hermes')
    touch('home/.local/bin/hermes')
    expect(locateHermes(inputs(root, { ignoreExisting: true, resourcesPath: null }))).toBeNull()
    const own = touch('home/.hermes/hermes-agent/.hermes/bin/hermes')
    expect(locateHermes(inputs(root, { ignoreExisting: true }))?.command).toBe(own)
  })

  test('Windows names pm uses: hermes.cmd launchers, the venv Scripts folder', () => {
    const { root, touch } = tree()
    const home = join(root, 'AppData', 'Local', 'hermes')
    const winInputs = inputs(root, { platform: 'win32', hermesHome: home, resourcesPath: null })
    const exists = windowsExists
    touch('AppData/Local/hermes/bin/hermes.cmd')
    expect(locateHermes({ ...winInputs, exists })?.source).toBe('launcher')
    touch('AppData/Local/hermes/hermes-agent/venv/Scripts/hermes.exe')
    expect(locateHermes({ ...winInputs, exists })?.command).toEndWith('hermes.exe')
    touch('AppData/Local/hermes/hermes-agent/.hermes/bin/hermes.cmd')
    expect(locateHermes({ ...winInputs, exists })?.command).toEndWith('.hermes\\bin\\hermes.cmd')
  })
})

describe("pm's installer", () => {
  const script = [process.env['HERMES_PM_INSTALL_SH'], join(REPO, 'packaging', 'install.sh')].find(
    (path): path is string => path !== undefined && existsSync(path),
  )

  test.skipIf(script === undefined)('its manifest parses into the stages the boot screen shows', () => {
    const result = spawnSync('/bin/sh', [script ?? '', '--manifest'], { encoding: 'utf8' })
    expect(result.status).toBe(0)
    const stages = parseManifest(result.stdout)
    expect(stages).not.toBeNull()
    const names = (stages ?? []).map(stage => stage.name)
    expect(names).toContain('command')
    expect(names.at(-1)).toBe('complete')
    expect((stages ?? []).filter(stage => stage.needsUserInput).map(stage => stage.name)).toContain('setup')
  })

  test.skipIf(script === undefined)('a stage that needs the user is skipped with a result line', () => {
    const home = tree().root
    const result = spawnSync(
      '/bin/sh',
      [script ?? '', '--stage', 'setup', '--json', '--non-interactive', '--dir', join(home, 'agent')],
      { encoding: 'utf8', env: { ...process.env, HERMES_HOME: home } },
    )
    expect(parseFrame(result.stdout, 'setup')).toEqual({
      ok: true,
      skipped: true,
      reason: 'needs user input',
    })
  })
})
