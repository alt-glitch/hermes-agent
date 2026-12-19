/**
 * Settings > About > Uninstall in main (`main/uninstall.ts`), at its boundaries: the install stamp
 * decides who removes the app, the summary is `hermes uninstall --gui-summary`'s (read the same from
 * `main`'s: tests/differential/uninstall-summary.test.ts) or the app's own, and
 * the cleanup script runs in a real bash against a stand-in `hermes`.
 *
 * Bug classes from `main`'s fix history, each with a check below:
 * - 32db27d63f: an install the OS or a package manager owns must never run the cleanup (it removes
 *   the bundle in every mode), and its summary must not come from the backend's Python;
 * - 3d8ce003a4: such an install shows how to remove it (never an empty page), and the Apps-settings
 *   button opens only on Windows and only for an install Windows owns;
 * - 6aef8dfe87: an install another package manager owns is removed with that package manager, never
 *   "delete the AppImage";
 * - 73133c88c0: macOS names the running bundle and its folder, not a fixed Hermes.app;
 * - 3b5c6eaf4f: an `APPIMAGE` inherited from another AppImage is never the bundle to remove.
 */

import { afterAll, expect, test } from 'bun:test'
import fc from 'fast-check'
import { spawn } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import type { JsonRecord } from '@hermes/desktop-ipc'
import { FileLogger } from '../../main/log.ts'
import {
  installKind,
  nativeRemovalInstructions,
  posixScript,
  removableAppPath,
  Uninstaller,
  uninstallArgs,
  windowsScript,
} from '../../main/uninstall.ts'
import type { UninstallDeps } from '../../main/uninstall.ts'

const TMP = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'
mkdirSync(TMP, { recursive: true })
const root = mkdtempSync(join(TMP, 'uninstall-'))
afterAll(() => rmSync(root, { recursive: true, force: true }))
const log = new FileLogger(join(root, 'desktop.log'), { echo: false })

const SUMMARY_LINE = JSON.stringify({
  hermes_home: '/h',
  agent_installed: true,
  gui_installed: true,
  source_built_artifacts: [],
  packaged_app_paths: [],
  userdata_dir: '/u',
  userdata_exists: false,
  platform: 'linux',
  steward: null,
  code_removal_allowed: true,
})

interface Fake {
  readonly deps: UninstallDeps
  readonly runs: string[][]
  readonly scripts: string[]
  readonly spawned: string[][]
  readonly quits: number[]
  readonly opened: number[]
}

function fake(overrides: Partial<UninstallDeps> = {}): Fake {
  const runs: string[][] = []
  const scripts: string[] = []
  const spawned: string[][] = []
  const quits: number[] = []
  const opened: number[] = []
  const deps: UninstallDeps = {
    platform: 'linux',
    packaged: true,
    stamp: null,
    execPath: '/opt/Hermes/hermes',
    env: {},
    hermesHome: '/home/u/.hermes',
    userData: '/home/u/.config/Hermes',
    pid: 4242,
    locate: () => ({ command: '/home/u/.hermes/hermes-agent/.hermes/bin/hermes', source: 'install' }),
    run: (command, args) => {
      runs.push([command, ...args])
      return Promise.resolve({ code: 0, stdout: `noise\n${SUMMARY_LINE}\n` })
    },
    writeScript: (name, text) => {
      scripts.push(text)
      return `/tmp/${name}`
    },
    spawnDetached: (command, args) => void spawned.push([command, ...args]),
    protectEdits: () => false,
    quit: () => void quits.push(1),
    openAppsSettings: () => {
      opened.push(1)
      return Promise.resolve()
    },
    log,
    setTimeout: fn => fn(),
    ...overrides,
  }
  return { deps, runs, scripts, spawned, quits, opened }
}

const stamps = fc.record(
  {
    distribution: fc.constantFrom('desktop-app', 'nix', 'docker', undefined),
    source: fc.constantFrom('build', 'commit-build', 'nix', undefined),
    payload: fc.constantFrom('bootstrap', 'bundled', 'light', '', undefined),
    updateMechanism: fc.constantFrom('self', 'electron-updater', 'app-installer', 'external', undefined),
  },
  { requiredKeys: [] },
)

test('the stamp decides who removes the app, as main resolveInstallKind does', () => {
  fc.assert(
    fc.property(stamps, raw => {
      const stamp: JsonRecord = Object.fromEntries(Object.entries(raw).filter(([, v]) => v !== undefined))
      const kind = installKind(stamp)
      if (stamp['distribution'] === 'nix' || stamp['source'] === 'nix') expect(kind).toBe('nix')
      else if (stamp['payload'] === 'bundled' || stamp['payload'] === 'light') expect(kind).toBe('bundled')
      else if (stamp['updateMechanism'] === 'external') expect(kind).toBe('external')
      else expect(kind).toBe('standard')
    }),
  )
  // A tree run has no stamp: the person built it, the app may remove it.
  expect(installKind(null)).toBe('standard')
})

test('an install someone else owns never runs the cleanup or the Python summary (32db27d63f, 3d8ce003a4)', async () => {
  for (const [stamp, platform] of [
    [{ payload: 'bundled' }, 'win32'],
    [{ payload: 'light' }, 'darwin'],
    [{ distribution: 'nix' }, 'linux'],
    [{ updateMechanism: 'external' }, 'linux'],
  ] as const) {
    const f = fake({ stamp, platform })
    const uninstaller = new Uninstaller(f.deps)
    const summary = await uninstaller.summary()
    expect(summary.codeRemovalAllowed).toBe(false)
    expect(summary.probe).toBe('fallback')
    expect(summary.nativeRemovalInstructions).toBeTruthy()
    expect(f.runs).toEqual([])
    for (const mode of ['gui', 'lite', 'full'] as const)
      expect(uninstaller.run(mode)).toMatchObject({ ok: false, error: 'externally-managed' })
    expect(f.scripts).toEqual([])
    expect(f.spawned).toEqual([])
    expect(f.quits).toEqual([])
    await uninstaller.handlers()['uninstall.openAppsSettings'](undefined, { windowId: 1 })
    expect(f.opened.length).toBe(platform === 'win32' ? 1 : 0)
  }
  // A self-managed install never opens Apps settings, even on Windows.
  const own = fake({ platform: 'win32' })
  const ownHandlers = new Uninstaller(own.deps).handlers()
  await ownHandlers['uninstall.openAppsSettings'](undefined, { windowId: 1 })
  expect(own.opened).toEqual([])
})

test('removal steps name the owner and the running bundle (6aef8dfe87, 73133c88c0)', () => {
  const external = nativeRemovalInstructions('external', 'linux', null)
  expect(external).toContain('package manager')
  expect(external).not.toContain('AppImage')
  expect(nativeRemovalInstructions('external', 'linux', '/home/u/Hermes.AppImage')).not.toContain('AppImage')
  expect(nativeRemovalInstructions('bundled', 'darwin', '/Users/u/Applications/Hermes Beta.app')).toBe(
    'Quit the app and drag Hermes Beta.app from /Users/u/Applications to the Trash.',
  )
  expect(nativeRemovalInstructions('bundled', 'linux', '/home/u/Hermes.AppImage')).toBe(
    'Delete the AppImage file at /home/u/Hermes.AppImage.',
  )
  expect(nativeRemovalInstructions('nix', 'darwin', null)).toContain('flake')
})

test('the bundle to remove is the one this app runs from, never an inherited AppImage (3b5c6eaf4f)', () => {
  const terminal = { APPIMAGE: '/home/u/Term.AppImage', APPDIR: '/tmp/.mount_TermCd34' }
  expect(removableAppPath('/opt/Hermes/hermes', 'linux', terminal)).toBeNull()
  expect(removableAppPath('/home/u/linux-unpacked/hermes', 'linux', terminal)).toBe('/home/u/linux-unpacked')
  const own = { APPIMAGE: '/home/u/Hermes.AppImage', APPDIR: '/tmp/.mount_HermesAb12' }
  expect(removableAppPath('/tmp/.mount_HermesAb12/hermes', 'linux', own)).toBe(own.APPIMAGE)
  expect(removableAppPath('/Applications/Hermes.app/Contents/MacOS/Hermes', 'darwin', {})).toBe(
    '/Applications/Hermes.app',
  )
  expect(removableAppPath('/usr/local/bin/electron', 'darwin', {})).toBeNull()
  expect(removableAppPath('C:\\Users\\u\\AppData\\Local\\Programs\\Hermes\\Hermes.exe', 'win32', {})).toBe(
    'C:\\Users\\u\\AppData\\Local\\Programs\\Hermes',
  )
  expect(removableAppPath('C:\\tools\\electron\\electron.exe', 'win32', {})).toBeNull()
})

test('a packaged self-managed install hands each mode to the cleanup and quits; a tree run keeps its bundle', () => {
  for (const mode of ['gui', 'lite', 'full'] as const) {
    const f = fake({ execPath: '/home/u/linux-unpacked/hermes' })
    const result = new Uninstaller(f.deps).run(mode)
    expect(result).toMatchObject({ ok: true, mode, willRemoveAppBundle: true })
    expect(f.scripts[0]).toContain(
      ['/home/u/.hermes/hermes-agent/.hermes/bin/hermes', ...uninstallArgs(mode)]
        .map(a => `'${a}'`)
        .join(' '),
    )
    expect(f.scripts[0]).toContain("rm -rf '/home/u/linux-unpacked'")
    expect(f.spawned).toEqual([['/bin/bash', `/tmp/${result.ok ? result.scriptPath.slice(5) : ''}`]])
    expect(f.quits).toEqual([1])
  }
  const tree = fake({ packaged: false, execPath: '/home/u/linux-unpacked/hermes' })
  expect(new Uninstaller(tree.deps).run('gui')).toMatchObject({ ok: true, willRemoveAppBundle: false })
  expect(tree.scripts[0]).not.toContain('rm -rf')
})

test('the cleanup is not started while edits are unsaved, nor without Hermes', () => {
  const dirty = fake({ protectEdits: () => true })
  expect(new Uninstaller(dirty.deps).run('full')).toMatchObject({ ok: false, error: 'unsaved-edits' })
  const none = fake({ locate: () => null })
  expect(new Uninstaller(none.deps).run('gui')).toMatchObject({ ok: false, error: 'agent-missing' })
  for (const f of [dirty, none]) {
    expect(f.spawned).toEqual([])
    expect(f.quits).toEqual([])
  }
})

test('a summary that does not answer, fails or prints something else falls back', async () => {
  for (const answer of [
    { code: 1, stdout: SUMMARY_LINE },
    { code: 0, stdout: 'Traceback (most recent call last):\n' },
    { code: 0, stdout: '{"hermes_home": 3}' },
    { code: null, stdout: '' },
  ]) {
    const f = fake({ run: () => Promise.resolve(answer) })
    const summary = await new Uninstaller(f.deps).summary()
    expect(summary).toMatchObject({ probe: 'fallback', codeRemovalAllowed: true, agentInstalled: true })
    expect(summary.nativeRemovalInstructions).toBeNull()
  }
  const thrown = fake({ run: () => Promise.reject(new Error('spawn refused')) })
  expect((await new Uninstaller(thrown.deps).summary()).probe).toBe('fallback')
})

test('the cleanup waits for the app to exit, runs the uninstall, removes the bundle and itself', async () => {
  const dir = join(root, "it's a dir")
  mkdirSync(dir, { recursive: true })
  const record = join(dir, 'record.json')
  const app = spawn('sleep', ['30'], { stdio: 'ignore' })
  const pid = app.pid ?? 0
  const hermes = join(dir, 'hermes stand-in')
  writeFileSync(
    hermes,
    `#!/usr/bin/env bash\nalive=false; kill -0 ${pid} 2>/dev/null && alive=true\n` +
      `printf '{"args":"%s","home":"%s","appAlive":%s}' "$*" "$HERMES_HOME" "$alive" > ${JSON.stringify(record)}\n`,
    { mode: 0o755 },
  )
  const bundle = join(dir, 'Hermes bundle')
  mkdirSync(join(bundle, 'resources'), { recursive: true })
  const script = join(dir, 'cleanup.sh')
  writeFileSync(
    script,
    posixScript({
      pid,
      hermes,
      args: uninstallArgs('lite'),
      hermesHome: join(dir, "home 'x'"),
      appPath: bundle,
    }),
    { mode: 0o755 },
  )
  const cleanup = spawn('/bin/bash', [script], { stdio: 'ignore' })
  const finished = new Promise<number | null>(resolve => cleanup.once('exit', resolve))
  // The app is still running: nothing has been removed.
  expect(existsSync(record)).toBe(false)
  expect(existsSync(bundle)).toBe(true)
  app.kill('SIGTERM')
  expect(await finished).toBe(0)
  expect(JSON.parse(readFileSync(record, 'utf8'))).toEqual({
    args: 'uninstall --yes',
    home: join(dir, "home 'x'"),
    appAlive: false,
  })
  expect(existsSync(bundle)).toBe(false)
  expect(existsSync(script)).toBe(false)
})

test('the Windows cleanup matches the PID as a whole token and calls the launcher', () => {
  const text = windowsScript({
    pid: 99,
    hermes: 'C:\\Users\\u\\.hermes\\hermes-agent\\.hermes\\bin\\hermes.cmd',
    args: uninstallArgs('full'),
    hermesHome: 'C:\\Users\\u\\.hermes',
    appPath: 'C:\\Users\\u\\AppData\\Local\\Programs\\Hermes',
  })
  const lines = text.split('\r\n')
  expect(lines).toContain('tasklist /NH /FI "PID eq %PID%" 2>nul | findstr /r /c:" %PID% " >nul')
  expect(lines).toContain('set "PID=99"')
  expect(lines).toContain(
    'call "C:\\Users\\u\\.hermes\\hermes-agent\\.hermes\\bin\\hermes.cmd" "uninstall" "--full" "--yes"',
  )
  expect(lines).toContain('rmdir /s /q "C:\\Users\\u\\AppData\\Local\\Programs\\Hermes" >nul 2>&1')
  expect(lines.at(-2)).toBe('del "%~f0"')
})
