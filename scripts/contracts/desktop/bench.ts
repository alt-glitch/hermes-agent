// Time to first render and to an interactive chat list, main's renderer against the rewrite's,
// in the judge's Chromium against the judge's stand-in backends (README: "Bench").
//
//   bun scripts/contracts/desktop/bench.ts <main-dist> <new-dist> [runs=5] [scenario=routes-portal]
//
// Runs alternate main, new, main, new... each in a fresh browser context, with a real clock (the
// judge's frozen clock and seeded randomness are not installed). Per run, from navigation start:
// - `fcp`: the page's first contentful paint (`performance` paint entry, when Chromium records one);
// - `render`: the first frame in which the app's root holds anything;
// - `list`: the first frame in which a stored chat's title from the seed is in the document;
// - `rows`: the moment that title's row is clickable (an enabled button holds it).

import { chromium } from 'playwright-core'

import { join } from 'node:path'

import { mainTarget } from './main/target'
import { newTarget } from './new/target'
import type { Scenario, Seed } from './scenario'

const CONTRACTS = join(import.meta.dir, '..', '..', '..', 'contracts', 'desktop')

const loadScenario = async (file: string): Promise<Scenario> => {
  const raw = (await Bun.file(join(CONTRACTS, 'scenarios', file)).json()) as Scenario & {
    seed: Seed | string
    seedPatch?: Partial<Seed>
  }
  const seed: Seed =
    typeof raw.seed === 'string'
      ? ((await Bun.file(join(CONTRACTS, 'seeds', `${raw.seed}.json`)).json()) as Seed)
      : raw.seed
  const { seedPatch, ...rest } = raw
  return { ...rest, seed: { ...seed, ...(seedPatch ?? {}) } }
}

const [mainDist = '', newDist = '', runsArg = '5', scenarioName = 'routes-portal'] = process.argv.slice(2)
const runs = Number(runsArg)
const TITLE = 'Release checklist'
const CHROMIUM =
  process.env.JUDGE_CHROMIUM ??
  '/home/dev/.cache/ms-playwright/chromium_headless_shell-1248/chrome-headless-shell-linux64/chrome-headless-shell'

/** Before any page script: note the first frame the title is in the document and clickable. */
function watch(title: string): void {
  const marks = { render: -1, list: -1, rows: -1 }
  ;(window as unknown as { __bench: typeof marks }).__bench = marks
  const check = (): void => {
    if (marks.render < 0 && (document.getElementById('root')?.childElementCount ?? 0) > 0)
      marks.render = performance.now()
    if (marks.list < 0 && document.body?.textContent?.includes(title)) marks.list = performance.now()
    if (marks.rows < 0) {
      const button = [...document.querySelectorAll('button')].find(b => b.textContent?.trim() === title)
      if (button !== undefined && !button.disabled) marks.rows = performance.now()
    }
    if (marks.rows < 0) requestAnimationFrame(check)
  }
  requestAnimationFrame(check)
}

const scenario = await loadScenario(`${scenarioName}.json`)
const browser = await chromium.launch({ executablePath: CHROMIUM })
const results: Record<string, { fcp: number; render: number; list: number; rows: number }[]> = {
  main: [],
  new: [],
}
try {
  for (let i = 0; i < runs * 2; i += 1) {
    const which = i % 2 === 0 ? 'main' : 'new'
    // oxlint-disable-next-line no-await-in-loop -- runs are sequential by design
    const target =
      which === 'main' ? await mainTarget(mainDist, scenario) : await newTarget(newDist, scenario)
    // oxlint-disable-next-line no-await-in-loop
    const context = await browser.newContext({ viewport: { width: 1280, height: 800 }, locale: 'en-US' })
    // oxlint-disable-next-line no-await-in-loop
    const page = await context.newPage()
    // oxlint-disable-next-line no-await-in-loop
    await target.prepare(context, page, scenario.settings, 'first')
    // oxlint-disable-next-line no-await-in-loop
    await page.addInitScript(watch, TITLE)
    // oxlint-disable-next-line no-await-in-loop
    await page.goto(target.url('/', scenario.settings, 'first'))
    // oxlint-disable-next-line no-await-in-loop
    await page.waitForFunction(
      () => (window as unknown as { __bench: { rows: number } }).__bench.rows >= 0,
      null,
      {
        timeout: 30_000,
      },
    )
    // oxlint-disable-next-line no-await-in-loop
    const run = await page.evaluate(() => ({
      fcp: performance.getEntriesByName('first-contentful-paint')[0]?.startTime ?? -1,
      ...(window as unknown as { __bench: { render: number; list: number; rows: number } }).__bench,
    }))
    results[which]?.push(run)
    // oxlint-disable-next-line no-await-in-loop
    await context.close()
    // oxlint-disable-next-line no-await-in-loop
    await target.close()
  }
} finally {
  await browser.close()
}

const median = (xs: number[]): number => xs.toSorted((a, b) => a - b)[Math.floor(xs.length / 2)] ?? -1
for (const which of ['main', 'new'] as const) {
  const rows = results[which] ?? []
  for (const key of ['fcp', 'render', 'list', 'rows'] as const) {
    const xs = rows.map(r => r[key])
    console.log(
      `${which} ${key}: median ${median(xs).toFixed(0)} ms (${Math.min(...xs).toFixed(0)}-${Math.max(...xs).toFixed(0)})`,
    )
  }
}
console.log(JSON.stringify(results))
