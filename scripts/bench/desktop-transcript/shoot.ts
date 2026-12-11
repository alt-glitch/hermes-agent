// Screenshot each variant at the end of the conversation and 30 screens up (same-look check).
import { createServer } from 'node:http'
import { readFile } from 'node:fs/promises'
import { join, extname } from 'node:path'
import { chromium } from 'playwright-core'
const DIST = join(import.meta.dirname, 'dist')
const server = createServer((req, res) => { const p = join(DIST, new URL(req.url ?? '/', 'http://x').pathname); readFile(p).then(b => { res.writeHead(200, { 'content-type': extname(p) === '.js' ? 'text/javascript' : extname(p) === '.css' ? 'text/css' : extname(p) === '.html' ? 'text/html' : 'application/octet-stream' }); res.end(b) }, () => { res.writeHead(404); res.end() }) })
await new Promise<void>(r => server.listen(0, '127.0.0.1', r))
const a = server.address(); const port = typeof a === 'object' && a ? a.port : 0
const browser = await chromium.launch({ executablePath: process.env.JUDGE_CHROMIUM ?? '/home/dev/.cache/ms-playwright/chromium_headless_shell-1248/chrome-headless-shell-linux64/chrome-headless-shell' })
for (const v of ['virtual+streamdown', 'legend+streamdown', 'virtual+chunks', 'legend+chunks']) {
  const [list, md] = v.split('+')
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  await page.goto(`http://127.0.0.1:${port}/index.html?list=${list}&md=${md}`)
  await page.evaluate(() => window.bench.opened); await page.waitForTimeout(2000)
  await page.screenshot({ path: join(import.meta.dirname, 'results', `${v}-end.png`) })
  await page.evaluate(() => { const all = Array.from(document.querySelectorAll<HTMLElement>('[data-scroller], [data-scroller] *')); const el = all.find(e => e.scrollHeight > e.clientHeight + 10 && /auto|scroll/.test(getComputedStyle(e).overflowY)); if (el) el.scrollTop -= 24000 })
  await page.waitForTimeout(2000)
  await page.screenshot({ path: join(import.meta.dirname, 'results', `${v}-up.png`) })
  await page.close()
}
await browser.close(); server.close()
