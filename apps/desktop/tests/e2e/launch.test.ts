/**
 * What the app reads before `ready`, end to end: the `desktop.*` keys of `config.yaml` reach
 * Chromium, and a GPU process that dies while the app starts relaunches it once with the GPU off,
 * remembered for this version.
 */

import { afterEach, describe, expect, test } from 'bun:test'
import { readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { App, FIXTURE, Page, stopStandins, until } from './harness.ts'

let apps: App[] = []

afterEach(async () => {
  for (const app of apps) {
    // oxlint-disable-next-line no-await-in-loop
    await app.kill()
    stopStandins(app.dir)
  }
  apps = []
})

/** Processes whose command line carries `marker` (a relaunched app is not our child). */
function withMarker(marker: string): number[] {
  return readdirSync('/proc')
    .filter(entry => /^\d+$/.test(entry))
    .filter(pid => {
      try {
        return readFileSync(`/proc/${pid}/cmdline`, 'utf8').includes(marker)
      } catch {
        return false
      }
    })
    .map(Number)
}

describe('launch', () => {
  test('desktop.electron_flags and renderer_max_old_space_mb reach Chromium', async () => {
    const app = await App.launch({
      prepare: home =>
        writeFileSync(
          join(home, 'config.yaml'),
          'desktop:\n  electron_flags:\n    - --force-device-scale-factor=2\n  renderer_max_old_space_mb: 3072\n',
        ),
    })
    apps.push(app)
    const page = await app.firstPage()
    expect(await page.eval<number>('devicePixelRatio')).toBe(2)
    const limit = await page.eval<number>('performance.memory.jsHeapSizeLimit')
    expect(limit).toBeGreaterThan(3000 * 1024 * 1024)
    page.close()
  })

  test('a page that cannot load shows why, with the repair command, not a blank window', async () => {
    const app = await App.launch({
      env: { HERMES_DESKTOP_DEV_SERVER: `file://${join(FIXTURE, 'missing.html')}` },
    })
    apps.push(app)
    const shown = await until(
      async () => {
        try {
          const list = (await (await fetch(`http://127.0.0.1:${app.cdpPort}/json/list`)).json()) as {
            url: string
            title: string
          }[]
          // The target is listed before its title is parsed: wait for the page's own title.
          return list.find(t => t.url.startsWith('data:text/html') && t.title.startsWith('Hermes')) ?? null
        } catch {
          return null
        }
      },
      20_000,
      'the error page',
    )
    expect(shown.title).toBe('Hermes couldn\u2019t start the desktop UI')
    expect(decodeURIComponent(shown.url)).toContain('hermes desktop --force-build')
  })

  test('--hermes-sandbox-probe exits 0 before any window or instance claim', async () => {
    const app = await App.launch({ args: ['--hermes-sandbox-probe'] })
    apps.push(app)
    expect(await app.exited).toBe(0)
    expect(await app.targets()).toEqual([])
  })

  test('a GPU process that dies at start relaunches the app once with the GPU off', async () => {
    const marker = `--e2e-run=${Date.now()}`
    const app = await App.launch({ args: [marker] })
    apps.push(app)
    const page = await app.firstPage()
    page.close()
    const version = (await (await fetch(`http://127.0.0.1:${app.cdpPort}/json/version`)).json()) as {
      webSocketDebuggerUrl: string
    }
    const browser = await Page.open(version.webSocketDebuggerUrl, 'browser')
    await browser.call('Browser.crashGpuProcess', {})
    browser.close()
    // The first process quits; the relaunched one (not our child) comes up with the remedy.
    expect(await app.exited).toBe(0)
    const record = JSON.parse(readFileSync(join(app.userData, 'launch-remedy.json'), 'utf8')) as {
      remedies: string[]
    }
    expect(record.remedies).toEqual(['disable-gpu'])
    const relaunched = await until(() => withMarker(marker)[0], 20_000, 'the relaunched app')
    try {
      await until(
        () =>
          readFileSync(join(app.home, 'logs', 'desktop.log'), 'utf8').includes('starting with remedies')
            ? true
            : null,
        20_000,
        'the relaunched app to start with the remedy',
      )
    } finally {
      for (const pid of withMarker(marker)) process.kill(pid, 'SIGKILL')
    }
    expect(relaunched).toBeGreaterThan(0)
  }, 60_000)
})
