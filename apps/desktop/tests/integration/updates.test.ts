/**
 * The update mechanisms that hand the swap to something outside the app, on real processes and a
 * local feed:
 * - App Installer (Windows MSIX): the check reads a real-shaped `.appinstaller` descriptor from an
 *   HTTP feed and compares versions; applying writes the descriptor and builds the PowerShell
 *   hand-off. PowerShell itself cannot run here: the script it would get is checked instead.
 * - `hermes update` hand-off (installs the installer made): the check and the detached hand-off
 *   run a stand-in `hermes`, which outlives its caller and waits for the desktop pid to exit.
 */

import { afterAll, expect, test } from 'bun:test'
import { spawn } from 'node:child_process'
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { ChildRegistry, nodeSpawner } from '../../main/children.ts'
import { FileLogger } from '../../main/log.ts'
import { HandoffMechanism } from '../../main/update-handoff.ts'
import { AppInstallerMechanism, descriptorVersion } from '../../main/update-windows.ts'
import { recordHandoff } from '../../main/update-report.ts'

const TMP = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'
mkdirSync(TMP, { recursive: true })
const root = mkdtempSync(join(TMP, 'updates-'))
afterAll(() => rmSync(root, { recursive: true, force: true }))
const log = new FileLogger(join(root, 'desktop.log'), { echo: false })

const descriptor = (version: string): string => `<?xml version="1.0" encoding="utf-8"?>
<AppInstaller xmlns="http://schemas.microsoft.com/appx/appinstaller/2021" Version="9.0.0.0" Uri="https://feed.example/releases/win32/stable/stable.appinstaller">
  <MainBundle Name="NousResearch.HermesBundled" Publisher="CN=Nous Research Inc." Version="${version}" Uri="https://feed.example/HermesBundled-${version}.msixbundle" />
  <UpdateSettings><OnLaunch HoursBetweenUpdateChecks="0" /></UpdateSettings>
</AppInstaller>`

test('App Installer: the feed version decides; applying hands the descriptor to PowerShell and quits', async () => {
  let offered = '1.2.3.0'
  const server = Bun.serve({ port: 0, hostname: '127.0.0.1', fetch: () => new Response(descriptor(offered)) })
  const saved = join(root, "it's.appinstaller")
  try {
    const scripts: string[] = []
    let quits = 0
    const mechanism = new AppInstallerMechanism({
      descriptorUrl: `http://127.0.0.1:${server.port}/releases/win32/stable/stable.appinstaller`,
      current: '1.2.3',
      msix: { identityName: 'NousResearch.HermesBundled', applicationId: 'HermesBundled' },
      fetchText: async url => (await fetch(url)).text(),
      save: text => {
        writeFileSync(saved, text)
        return Promise.resolve(saved)
      },
      runDetached: script => scripts.push(script),
      quit: () => (quits += 1),
      log,
    })
    expect((await mechanism.check()).state).toBe('idle')
    offered = '1.3.0.0'
    expect(await mechanism.check()).toEqual({
      state: 'available',
      current: '1.2.3',
      next: '1.3.0',
      notes: null,
    })
    expect((await mechanism.apply()).state).toBe('ready')
    expect(quits).toBe(1)
    expect(readFileSync(saved, 'utf8')).toContain('Version="1.3.0.0"')
    const script = scripts[0] ?? ''
    expect(script).toContain(
      `Add-AppxPackage -AppInstallerFile '${saved.replace("'", "''")}' -ForceApplicationShutdown`,
    )
    expect(script).toContain("Get-AppxPackage -Name 'NousResearch.HermesBundled'")
    expect(script).toContain("'HermesBundled'")
  } finally {
    void server.stop(true)
  }
  expect(
    descriptorVersion(
      '<AppInstaller Version="2.0.0.0"><MainPackage Name="x" Version="1.4.0.0"/></AppInstaller>',
    ),
  ).toBe('1.4.0')
  expect(descriptorVersion('<AppInstaller Version="2.0.0.0"></AppInstaller>')).toBeNull()
})

async function waitFor(path: string, ms: number): Promise<boolean> {
  const deadline = Date.now() + ms
  while (!existsSync(path) && Date.now() < deadline) {
    // oxlint-disable-next-line no-await-in-loop -- polling
    await Bun.sleep(25)
  }
  return existsSync(path)
}

test('hand-off: hermes update checks, then takes over in a process that outlives the app', async () => {
  const dir = mkdtempSync(join(root, 'handoff-'))
  const hermes = join(import.meta.dir, 'fixtures', 'hermes-update.sh')
  chmodSync(hermes, 0o755)
  const children = new ChildRegistry(nodeSpawner)
  // The "desktop" whose exit the hand-off waits for.
  const desktop = spawn('sleep', ['30'], { stdio: 'ignore' })
  let quits = 0
  const make = (latest: string | null): HandoffMechanism =>
    new HandoffMechanism({
      current: '1.0.0',
      hermes: () => hermes,
      run: (command, args) => {
        const env = { ...process.env, STANDIN_UPDATE_DIR: dir, STANDIN_UPDATE_LATEST: latest ?? '' }
        const child = children.spawn('check', command, args, { stdio: ['ignore', 'pipe', 'ignore'], env })
        let stdout = ''
        child.process.stdout?.on('data', (chunk: Buffer) => (stdout += chunk.toString('utf8')))
        return child.process.exited.then(code => ({ code, stdout }))
      },
      runDetached: (command, args) =>
        spawn(command, args, {
          detached: true,
          stdio: 'ignore',
          env: { ...process.env, STANDIN_UPDATE_DIR: dir },
        }).unref(),
      recordHandoff: () => recordHandoff(dir, desktop.pid ?? -1),
      pid: desktop.pid ?? -1,
      relaunch: { command: '/opt/Hermes/hermes', args: ['--profile', 'work'] },
      quit: () => (quits += 1),
      log,
    })
  try {
    expect((await make(null).check()).state).toBe('idle')
    const mechanism = make('1.1.0')
    expect(await mechanism.check()).toEqual({
      state: 'available',
      current: '1.0.0',
      next: '1.1.0',
      notes: null,
    })
    expect((await mechanism.apply()).state).toBe('ready')
    expect(quits).toBe(1)
    // The next launch learns how it ended from this record.
    expect(existsSync(join(dir, 'update-handoff.json'))).toBe(true)
    expect(await waitFor(join(dir, 'handoff-args'), 5000)).toBe(true)
    expect(readFileSync(join(dir, 'handoff-args'), 'utf8').trim().split('\n')).toEqual([
      '--desktop-handoff',
      '--desktop-pid',
      String(desktop.pid),
      '--relaunch',
      '/opt/Hermes/hermes',
      '--relaunch-arg',
      '--profile',
      '--relaunch-arg',
      'work',
    ])
    await Bun.sleep(200)
    expect(existsSync(join(dir, 'handoff-done'))).toBe(false)
    desktop.kill('SIGKILL')
    expect(await waitFor(join(dir, 'handoff-done'), 5000)).toBe(true)
  } finally {
    desktop.kill('SIGKILL')
    await children.drain()
  }
})
