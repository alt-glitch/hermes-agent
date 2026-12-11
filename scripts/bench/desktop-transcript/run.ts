/**
 * Run the F4 transcript benchmark: every variant, alternating, N runs each, in Chromium (the judge's
 * headless shell, or JUDGE_CHROMIUM). Per run, a fresh browser:
 *   open     ms from navigation to the newest row on screen (bundle parse, data, first layout, scroll to end)
 *   heap     JS heap after a forced GC once opened (MB), and DOM nodes
 *   scroll   frame times while scrolling 400 px per frame from the end toward the start, 150 frames
 *   stream   main-thread busy share (CDP TaskDuration / wall) while an 8 KB reply streams in 24-char
 *            deltas every 16 ms, and the frame times meanwhile
 *
 *   node run.ts [runs] [out.json]      (build first: node_modules/.bin/vite build)
 */

import { readFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import { extname, join } from 'node:path'
import { chromium } from 'playwright-core'

const RUNS = Number(process.argv[2] ?? '5')
const OUT = process.argv[3] ?? 'results/latest.json'
const VARIANTS = (process.env['BENCH_VARIANTS'] ?? 'window+streamdown,virtual+streamdown,legend+streamdown,virtual+chunks,legend+chunks').split(',')
const CHROMIUM =
  process.env.JUDGE_CHROMIUM ??
  '/home/dev/.cache/ms-playwright/chromium_headless_shell-1248/chrome-headless-shell-linux64/chrome-headless-shell'
const DIST = join(import.meta.dirname, 'dist')
const TYPES: Record<string, string> = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json', '.woff2': 'font/woff2', '.wasm': 'application/wasm' }

const server = createServer((req, res) => {
  const path = join(DIST, decodeURIComponent(new URL(req.url ?? '/', 'http://x').pathname))
  readFile(path.endsWith('/') ? join(path, 'index.html') : path).then(
    body => {
      res.writeHead(200, { 'content-type': TYPES[extname(path)] ?? 'application/octet-stream' })
      res.end(body)
    },
    () => {
      res.writeHead(404)
      res.end()
    },
  )
})
await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
const address = server.address()
const port = typeof address === 'object' && address !== null ? address.port : 0

const stats = (xs: number[]) => {
  const s = [...xs].sort((a, b) => a - b)
  const at = (q: number) => s[Math.min(s.length - 1, Math.floor(q * s.length))] ?? 0
  return { p50: at(0.5), p95: at(0.95), max: s.at(-1) ?? 0, over33: s.filter(x => x > 33.4).length, frames: s.length }
}

// In the page: record rAF deltas until stop() is called.
const FRAMES = `(() => { const ds = []; let last = performance.now(), on = true;
  const tick = t => { ds.push(t - last); last = t; if (on) requestAnimationFrame(tick) };
  requestAnimationFrame(tick); window.__frames = () => { on = false; return ds.slice(1) } })()`

async function once(variant: string) {
  const [list, md] = variant.split('+')
  const browser = await chromium.launch({ executablePath: CHROMIUM, args: ['--js-flags=--expose-gc'] })
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  const cdp = await page.context().newCDPSession(page)
  await cdp.send('Performance.enable')
  await page.goto(`http://127.0.0.1:${port}/index.html?list=${list}&md=${md}`)
  const open = await page.evaluate(() => window.bench.opened)
  await page.waitForTimeout(1500) // late language loads and measurements settle
  await page.evaluate(() => (globalThis as unknown as { gc: () => void }).gc())
  const metrics = async () => Object.fromEntries((await cdp.send('Performance.getMetrics')).metrics.map(m => [m.name, m.value]))
  const m0 = await metrics()

  await page.evaluate(() => window.bench.pin(false))
  await page.evaluate(FRAMES)
  await page.evaluate(
    () =>
      new Promise<void>(resolve => {
        const all = Array.from(document.querySelectorAll<HTMLElement>('[data-scroller], [data-scroller] *'))
        const el = all.find(e => e.scrollHeight > e.clientHeight + 10 && /auto|scroll/.test(getComputedStyle(e).overflowY))
        let n = 0
        const step = () => {
          if (el !== undefined) el.scrollTop -= 400
          if (++n < 150) requestAnimationFrame(step)
          else resolve()
        }
        requestAnimationFrame(step)
      }),
  )
  const scroll = stats(await page.evaluate(() => (window as unknown as { __frames: () => number[] }).__frames()))

  // Back to the end, then stream.
  await page.evaluate(() => {
    const all = Array.from(document.querySelectorAll<HTMLElement>('[data-scroller], [data-scroller] *'))
    const el = all.find(e => e.scrollHeight > e.clientHeight + 10 && /auto|scroll/.test(getComputedStyle(e).overflowY))
    if (el !== undefined) el.scrollTop = el.scrollHeight
    window.bench.pin(true)
  })
  await page.waitForTimeout(800)
  const t0 = await metrics()
  await page.evaluate(FRAMES)
  const wall = await page.evaluate(() => window.bench.stream({ chunk: 24, everyMs: 16 }))
  const streamFrames = stats(await page.evaluate(() => (window as unknown as { __frames: () => number[] }).__frames()))
  const t1 = await metrics()
  await browser.close()
  return {
    variant,
    open,
    heapMB: (m0.JSHeapUsedSize ?? 0) / 1e6,
    nodes: m0.Nodes ?? 0,
    scroll,
    stream: { wallMs: wall, busy: ((t1.TaskDuration ?? 0) - (t0.TaskDuration ?? 0)) * 1000 / wall, frames: streamFrames },
  }
}

const results = []
for (let run = 0; run < RUNS; run++) {
  for (const variant of run % 2 === 0 ? VARIANTS : [...VARIANTS].reverse()) {
    const r = await once(variant)
    results.push(r)
    process.stdout.write(
      `${run} ${variant.padEnd(20)} open ${r.open.toFixed(0)} ms  heap ${r.heapMB.toFixed(0)} MB  nodes ${r.nodes}  ` +
        `scroll p50 ${r.scroll.p50.toFixed(1)} p95 ${r.scroll.p95.toFixed(1)} >33ms ${r.scroll.over33}  ` +
        `stream busy ${(r.stream.busy * 100).toFixed(0)}% wall ${r.stream.wallMs.toFixed(0)} p95 ${r.stream.frames.p95.toFixed(1)} >33ms ${r.stream.frames.over33}\n`,
    )
  }
}
server.close()
const { mkdir, writeFile } = await import('node:fs/promises')
await mkdir(join(import.meta.dirname, 'results'), { recursive: true })
await writeFile(join(import.meta.dirname, OUT), JSON.stringify(results, null, 1))
