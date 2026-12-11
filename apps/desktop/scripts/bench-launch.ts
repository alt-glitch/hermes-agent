/**
 * Launch to first window: `main`'s app against this one, alternating, N runs each, under the same
 * virtual display, both pointed at the same stand-in renderer page and a fresh user-data dir.
 *
 * The clock starts at spawn and stops when the page is loaded and visible in a shown window
 * (`document.readyState === 'complete'` and `visibilityState === 'visible'`, polled over the
 * DevTools protocol every 5 ms). Run it under `xvfb-run -a`.
 *
 * Usage: bun scripts/bench-launch.ts <main launcher script> [runs] [out.json]
 * The launcher takes `<run-dir> <cdp-port>` and execs `main`'s Electron with its env.
 */

// oxlint-disable no-await-in-loop -- runs are sequential by design: they must not overlap
import { spawn } from 'node:child_process'
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import { loadavg } from 'node:os'
import { join } from 'node:path'
import { s } from '@hermes/desktop-ipc'
import { App, freePort, Page, RENDERER_URL, stopStandins, TMP } from '../tests/e2e/harness.ts'

const [mainLauncher = '', runsArg = '5', outPath = join(TMP, 'bench', 'launch.json')] = process.argv.slice(2)
const runs = Number(runsArg)

/** The DevTools target list (`/json/list`). */
const TARGETS = s.array(
  s.looseObject({ type: s.string(), url: s.string(), webSocketDebuggerUrl: s.string() }),
)

async function firstShownPage(port: number, deadlineMs: number): Promise<number> {
  const start = performance.now()
  let page: Page | null = null
  while (performance.now() - start < deadlineMs) {
    try {
      if (page === null) {
        const response = await fetch(`http://127.0.0.1:${port}/json/list`, {
          signal: AbortSignal.timeout(2000),
        })
        const list = s.parseJsonText(TARGETS, await response.text())
        const target = (list.ok ? list.value : []).find(
          t => t.type === 'page' && t.url.startsWith(RENDERER_URL),
        )
        if (target !== undefined) page = await Page.open(target.webSocketDebuggerUrl, target.url)
      }
      if (
        page !== null &&
        (await page.eval<boolean>(
          `document.readyState === 'complete' && document.visibilityState === 'visible'`,
        ))
      ) {
        page.close()
        return performance.now()
      }
    } catch {
      // Not listening yet.
    }
    await Bun.sleep(5)
  }
  throw new Error('no shown window')
}

async function measureMain(): Promise<number> {
  const dir = mkdtempSync(join(TMP, 'bench-main-'))
  const port = await freePort()
  const t0 = performance.now()
  const child = spawn('bash', [mainLauncher, dir, String(port)], { stdio: 'ignore', detached: true })
  try {
    return (await firstShownPage(port, 30_000)) - t0
  } finally {
    process.kill(-(child.pid ?? 0), 'SIGKILL')
    await new Promise(resolve => setTimeout(resolve, 500))
  }
}

async function measureRewrite(): Promise<number> {
  const app = await App.launch()
  try {
    return (await firstShownPage(app.cdpPort, 30_000)) - app.startedAt
  } finally {
    await app.kill()
    stopStandins(app.dir)
    await new Promise(resolve => setTimeout(resolve, 500))
  }
}

const results: { main: number[]; rewrite: number[]; load: number[] } = { main: [], rewrite: [], load: [] }
// One warm-up each, discarded, so neither side pays the cold page cache alone.
await measureMain()
await measureRewrite()
for (let i = 0; i < runs; i += 1) {
  results.load.push(loadavg()[0] ?? 0)
  results.main.push(await measureMain())
  results.rewrite.push(await measureRewrite())
}

const median = (xs: number[]): number => {
  const sorted = xs.toSorted((a, b) => a - b)
  return sorted[Math.floor(sorted.length / 2)] ?? Number.NaN
}
const summary = (xs: number[]) => ({
  median: Math.round(median(xs)),
  min: Math.round(Math.min(...xs)),
  max: Math.round(Math.max(...xs)),
  runs: xs.map(Math.round),
})
const report = {
  main: summary(results.main),
  rewrite: summary(results.rewrite),
  loadavg1: results.load.map(l => l.toFixed(2)),
}
mkdirSync(join(outPath, '..'), { recursive: true })
writeFileSync(outPath, `${JSON.stringify(report, null, 2)}\n`)
process.stdout.write(`${JSON.stringify(report, null, 2)}\n`)
