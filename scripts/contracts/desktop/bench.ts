// Time to first render and to an interactive chat list, main's renderer against the rewrite's,
// in the judge's Chromium against the judge's stand-in backends (README: "Bench").
//
//   bun scripts/contracts/desktop/bench.ts <main-dist> <new-dist> [runs=5] [scenario=routes-portal] [mode=list|transcript]
//
// Runs alternate main, new, main, new... each in a fresh browser context, with a real clock (the
// judge's frozen clock and seeded randomness are not installed). Per run, from navigation start:
// - `fcp`: the page's first contentful paint (`performance` paint entry, when Chromium records one);
// - `render`: the first frame in which the app's root holds anything;
// - `list`: the first frame in which a stored chat's title from the seed is in the document;
// - `rows`: the moment that title's row is clickable (an enabled button holds it).
// Mode `transcript` opens a long conversation instead (the seed gains `s-long`: the transcript
// benchmark's real-shaped conversation, `scripts/bench/desktop-transcript/public/convo.json`, its
// first LONG_MESSAGES messages, then a marker prompt): `list` is the first frame the marker is in the
// document and `rows` the first frame it is there with an enabled composer (an interactive transcript).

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

const [mainDist = '', newDist = '', runsArg = '5', scenarioName = 'routes-portal', mode = 'list'] =
  process.argv.slice(2)
const runs = Number(runsArg)
const MARKER = 'Bench marker: is the long transcript open?'
const TITLE = mode === 'transcript' ? MARKER : 'Release checklist'
const LONG_MESSAGES = Number(process.env.BENCH_LONG_MESSAGES ?? '200')

/** The long conversation as a seed session (text parts only, alternating roles as the data has them). */
const longSession = async (): Promise<Seed['sessions'][number]> => {
  const file = join(import.meta.dir, '..', '..', 'bench', 'desktop-transcript', 'public', 'convo.json')
  const data = (await Bun.file(file).json()) as { messages: { role: 'user' | 'assistant'; text: string }[] }
  const start = Date.parse('2026-11-30T08:00:00Z')
  const at = (i: number): string => new Date(start + i * 30_000).toISOString()
  const messages = data.messages.slice(0, LONG_MESSAGES).map((m, i) => ({
    role: m.role,
    at: at(i),
    parts: [{ kind: 'text' as const, text: m.text }],
  }))
  messages.push({ role: 'user', at: at(messages.length), parts: [{ kind: 'text', text: MARKER }] })
  messages.push({ role: 'assistant', at: at(messages.length), parts: [{ kind: 'text', text: 'Yes.' }] })
  return {
    id: 's-long',
    title: 'Long conversation',
    createdAt: at(0),
    updatedAt: at(messages.length),
    messages,
  } as Seed['sessions'][number]
}
const CHROMIUM =
  process.env.JUDGE_CHROMIUM ??
  '/home/dev/.cache/ms-playwright/chromium_headless_shell-1248/chrome-headless-shell-linux64/chrome-headless-shell'

/** Before any page script: note the first frame the title is in the document and clickable. */
function watch(title: string): void {
  const marks = { render: -1, list: -1, rows: -1, md: -1 }
  ;(window as unknown as { __bench: typeof marks }).__bench = marks
  const check = (): void => {
    if (marks.render < 0 && (document.getElementById('root')?.childElementCount ?? 0) > 0)
      marks.render = performance.now()
    if (marks.list < 0 && document.body?.textContent?.includes(title)) marks.list = performance.now()
    // A reply drawn as Markdown (streamdown marks its elements), for the transcript mode.
    if (marks.md < 0 && document.querySelector('[data-streamdown]') !== null) marks.md = performance.now()
    if (marks.rows < 0 && marks.list >= 0) {
      const button = [...document.querySelectorAll('button')].find(b => b.textContent?.trim() === title)
      const composer = document.querySelector<HTMLElement>('textarea, [contenteditable="true"], [role="textbox"]')
      const editable =
        composer !== null && !composer.hasAttribute('disabled') && composer.getAttribute('aria-disabled') !== 'true'
      if (button !== undefined ? !button.disabled : title.startsWith('Bench marker') && editable)
        marks.rows = performance.now()
    }
    if (marks.rows < 0 || (title.startsWith('Bench marker') && marks.md < 0)) requestAnimationFrame(check)
  }
  requestAnimationFrame(check)
}

const loaded = await loadScenario(`${scenarioName}.json`)
const scenario: Scenario =
  mode === 'transcript'
    ? { ...loaded, seed: { ...loaded.seed, sessions: [await longSession(), ...loaded.seed.sessions] } }
    : loaded
const path = mode === 'transcript' ? '/s-long' : '/'
const browser = await chromium.launch({ executablePath: CHROMIUM })
const results: Record<string, { fcp: number; render: number; list: number; rows: number; md: number }[]> = {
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
    await page.goto(target.url(path, scenario.settings, 'first'))
    // oxlint-disable-next-line no-await-in-loop
    await page.waitForFunction(
      () => {
        const marks = (window as unknown as { __bench: { rows: number; md: number } }).__bench
        return marks.rows >= 0 && (!document.body.textContent?.includes('Bench marker') || marks.md >= 0)
      },
      null,
      {
        timeout: 120_000,
      },
    )
    // oxlint-disable-next-line no-await-in-loop
    const run = await page.evaluate(() => ({
      fcp: performance.getEntriesByName('first-contentful-paint')[0]?.startTime ?? -1,
      ...(window as unknown as { __bench: { render: number; list: number; rows: number; md: number } }).__bench,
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
  for (const key of ['fcp', 'render', 'list', 'rows', 'md'] as const) {
    const xs = rows.map(r => r[key])
    console.log(
      `${which} ${key}: median ${median(xs).toFixed(0)} ms (${Math.min(...xs).toFixed(0)}-${Math.max(...xs).toFixed(0)})`,
    )
  }
}
console.log(JSON.stringify(results))
