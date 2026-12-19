/**
 * The packaged Linux build on a machine as close to clean as this host allows: a fresh HOME (no
 * `~/.hermes`, no pm store, no `~/.local/bin/hermes`), PATH reduced to the system's
 * `/usr/bin:/bin`, the system Pythons ignored (`HERMES_INSTALL_SYSTEM_PYTHON=0`, so pm's pinned
 * Python is downloaded), and no override telling the app where Hermes is. The app finds nothing,
 * runs pm's installer it ships (`resources/install.sh`) stage by stage from the upstream named by
 * `HERMES_REPO_URL` (a bare copy of this branch's HEAD, as `main`, standing in for GitHub), then
 * starts the backend with the launcher pm wrote, and a turn round-trips on the fake model.
 *
 * Opt-in (`DESKTOP_CLEAN_INSTALL=1`): it downloads Python, uv and every wheel (minutes, network).
 * Runs on `PACKAGED` (harness.ts): `just desktop artifacts-e2e` builds the AppImage at HEAD and runs
 * it here (the stamp's commit is what the installer checks out, so HEAD must be committed).
 */

import { afterAll, expect, test } from 'bun:test'
import { spawn, spawnSync } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import { freePort, PACKAGED, packagedStamp, Page, TMP, until } from './harness.ts'
import { type RoundTrip, wireRoundTrip } from './fixture/real-backend.ts'

const DESKTOP = join(import.meta.dir, '..', '..')
const REPO = join(DESKTOP, '..', '..')
const wanted = process.env['DESKTOP_CLEAN_INSTALL'] === '1' && PACKAGED !== null
const cleanups: (() => void)[] = []
afterAll(() => {
  for (const cleanup of cleanups) cleanup()
})

const git = (cwd: string, ...args: string[]): string => {
  const run = spawnSync('git', args, { cwd, encoding: 'utf8' })
  if (run.status !== 0) throw new Error(`git ${args.join(' ')}: ${run.stderr}`)
  return run.stdout.trim()
}

test.skipIf(!wanted)(
  'a clean machine: the packaged app installs Hermes with pm and talks to it',
  async () => {
    mkdirSync(TMP, { recursive: true })
    const dir = mkdtempSync(join(TMP, 'clean-'))
    const stamp = packagedStamp(PACKAGED ?? '')
    // The upstream: this branch's committed HEAD as `main`, as GitHub would serve it.
    const upstream = join(dir, 'upstream.git')
    git(dir, 'init', '-q', '--bare', upstream)
    git(REPO, 'push', '-q', upstream, `${stamp.commit}:refs/heads/main`)

    const provider = spawn(join(REPO, '.venv', 'bin', 'python'), [
      join(REPO, 'tests', 'e2e', 'fake_provider.py'),
      '--script',
      join(dir, 'steps.json'),
      '--log',
      join(dir, 'requests.jsonl'),
    ])
    writeFileSync(join(dir, 'steps.json'), JSON.stringify([{ text: 'installed and answering' }]))
    cleanups.push(() => provider.kill('SIGTERM'))
    const { port } = JSON.parse(
      await new Promise<string>(resolve => createInterface({ input: provider.stdout }).once('line', resolve)),
    ) as { port: number }

    const home = join(dir, 'home')
    const hermesHome = join(home, '.hermes')
    mkdirSync(hermesHome, { recursive: true })
    writeFileSync(
      join(hermesHome, 'config.yaml'),
      `model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:${port}/v1\n`,
    )
    writeFileSync(join(hermesHome, '.env'), 'OPENAI_API_KEY=sk-fake-key-for-tests\n')

    const cdp = await freePort()
    const app = spawn(PACKAGED ?? '', [`--remote-debugging-port=${cdp}`], {
      stdio: ['ignore', 'ignore', 'pipe'],
      env: {
        HOME: home,
        PATH: '/usr/bin:/bin',
        DISPLAY: process.env['DISPLAY'] ?? '',
        XAUTHORITY: process.env['XAUTHORITY'] ?? '',
        LANG: 'C.UTF-8',
        HERMES_REPO_URL: upstream,
        HERMES_INSTALL_SYSTEM_PYTHON: '0',
        HERMES_DESKTOP_SKIP_QUIT_CONFIRM: '1',
      },
    })
    cleanups.push(() => {
      if (app.exitCode === null) app.kill('SIGKILL')
      try {
        const record = JSON.parse(readFileSync(join(hermesHome, 'rpc', 'endpoint.json'), 'utf8')) as {
          process: { pid: number }
        }
        process.kill(record.process.pid, 'SIGTERM')
      } catch {
        // No server was started.
      }
    })
    const target = await until(
      async () => {
        try {
          const list = (await (await fetch(`http://127.0.0.1:${cdp}/json/list`)).json()) as {
            url: string
            webSocketDebuggerUrl: string
          }[]
          return list.find(t => t.url.endsWith('index.html'))
        } catch {
          return null
        }
      },
      30_000,
      'the packaged window',
    )
    const page = await Page.open(target.webSocketDebuggerUrl, target.url)
    await until(
      async () => (await page.eval<boolean>('typeof window.hermes === "object"')) || null,
      10_000,
      'the bridge',
    )

    const before = await page.eval<{ ok: boolean; failure?: { kind: string } }>(
      "window.hermes.invoke('backend.connect', {})",
    )
    expect(before).toMatchObject({ ok: false, failure: { kind: 'not-installed' } })
    const started = Date.now()
    // A DevTools call answers within 10 s: start the install, then watch its status.
    await page.eval("window.hermes.invoke('runtime.install'); true")
    const installed = await until(
      async () => {
        const status = await page.eval<{
          state: string
          reason?: string
          stages: { name: string; state: string }[]
        }>("window.hermes.invoke('runtime.status')")
        return status.state === 'running' ? null : status
      },
      15 * 60_000,
      'the install',
    )
    console.log(
      `install: ${installed.state} in ${Math.round((Date.now() - started) / 1000)} s`,
      JSON.stringify(installed.stages),
    )
    expect(installed.state).toBe('done')
    expect(existsSync(join(hermesHome, 'hermes-agent', '.hermes', 'bin', 'hermes'))).toBe(true)
    // The first connect starts the freshly installed backend (cold: its first imports compile), and the turn
    // then runs: longer than one DevTools call may take. Start it in the page, then watch for its result.
    await page.eval(
      `window.__firstRoundTrip = null; ${wireRoundTrip('are you there?')}.then(` +
        `r => (window.__firstRoundTrip = r), e => (window.__firstRoundTrip = { ok: false, error: String(e) })); true`,
    )
    const reply = await until(
      async () => await page.eval<RoundTrip | null>('window.__firstRoundTrip'),
      120_000,
      'the first round trip on the installed backend',
    )
    expect(reply).toEqual({ ok: true, protocol: 1, reply: 'installed and answering' })
    page.close()
  },
  20 * 60_000,
)
