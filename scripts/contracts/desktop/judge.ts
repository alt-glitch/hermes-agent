// The desktop UI judge. See contracts/desktop/README.md.
//
//   bun scripts/contracts/desktop/judge.ts capture --target main --dist <main-dist> [--only s[/c]] [--force]
//   bun scripts/contracts/desktop/judge.ts compare --target main|new --dist <dist> [--only s[/c]] [--out <dir>] [--record-draws]
//   bun scripts/contracts/desktop/judge.ts shoot --target main|new --dist <dist> [--only s[/c]] [--out <dir>]
//   bun scripts/contracts/desktop/judge.ts record [--home <empty dir>]
//   bun scripts/contracts/desktop/judge.ts inspect --target main|new --dist <dist> [--only s[/c]] [--out <dir>]
//   bun scripts/contracts/desktop/judge.ts inspect --diff <a> <b> [--out <dir>]   (files or directories)

import { existsSync, mkdirSync, readdirSync, rmSync } from 'node:fs'
import { join, relative, resolve } from 'node:path'

import { type Browser, chromium } from 'playwright-core'

import { comparePixels, lineDiff } from './compare'
import type { Layout } from './layout'
import { diffLayoutPaths } from './layout-diff'
import type { CapturePicks } from './main/draws'
import { mainTarget, type MainTargetSession } from './main/target'
import { newTarget } from './new/target'
import { type Capture, type RunOptions, ScenarioRun, type TargetSession, VIEWPORT } from './runner'
import type { CaptureEntry, Scenario, ScenarioFile, Seed } from './scenario'

const ROOT = resolve(import.meta.dir, '../../..')
const CONTRACTS = join(ROOT, 'contracts/desktop')
const SCENARIOS = join(CONTRACTS, 'scenarios')
const SEEDS = join(CONTRACTS, 'seeds')
const GOLDEN = join(CONTRACTS, 'golden')
const INDEX = join(CONTRACTS, 'index.json')
const WIRE = join(CONTRACTS, 'main-wire.json')
/** Per scenario and capture, the values behind main's named random picks (main/draws.ts); read by the new target. */
const PICKS = join(CONTRACTS, 'main-picks.json')

/**
 * A capture matches when its structure is equal and at most this percent of its pixels differ.
 * Main against itself differs by 0.0 on every capture not marked noisy (README: "Tolerance"), so
 * the only slack is for anti-aliasing that pixelmatch's threshold does not absorb.
 */
export const PIXEL_TOLERANCE_PERCENT = 0.0

const DEFAULT_CHROMIUM =
  '/home/dev/.cache/ms-playwright/chromium_headless_shell-1248/chrome-headless-shell-linux64/chrome-headless-shell'

interface Args {
  command: string
  target: 'main' | 'new'
  dist: string
  only: null | string
  force: boolean
  out: string
  /** Whether --out was given (inspect's default directory depends on the target). */
  outGiven: boolean
  home: null | string
  diff: null | [string, string]
  /** compare --target main: also record main's random picks into main-picks.json. */
  recordDraws: boolean
}

function parseArgs(argv: string[]): Args {
  const [command = 'help', ...rest] = argv
  const value = (flag: string) => {
    const index = rest.indexOf(flag)

    return index >= 0 ? rest[index + 1] : undefined
  }

  const diffAt = rest.indexOf('--diff')

  return {
    command,
    diff: diffAt >= 0 ? [resolve(rest[diffAt + 1] ?? ''), resolve(rest[diffAt + 2] ?? '')] : null,
    dist: resolve(value('--dist') ?? ''),
    force: rest.includes('--force'),
    home: value('--home') ?? null,
    only: value('--only') ?? null,
    out: resolve(value('--out') ?? join(import.meta.dir, 'out')),
    outGiven: value('--out') !== undefined,
    recordDraws: rest.includes('--record-draws'),
    target: (value('--target') ?? 'main') as Args['target']
  }
}

async function loadScenario(file: string): Promise<Scenario> {
  const raw = (await Bun.file(join(SCENARIOS, file)).json()) as ScenarioFile
  const seed: Seed =
    typeof raw.seed === 'string' ? ((await Bun.file(join(SEEDS, `${raw.seed}.json`)).json()) as Seed) : raw.seed
  const { seedPatch, ...rest } = raw

  return { ...rest, seed: { ...seed, ...(seedPatch ?? {}) } }
}

async function loadScenarios(only: null | string): Promise<{ scenario: Scenario; captureFilter: null | string }[]> {
  const [onlyScenario, onlyCapture] = only ? only.split('/') : [null, null]
  const files = readdirSync(SCENARIOS)
    .filter(name => name.endsWith('.json'))
    .sort()
    .filter(name => !onlyScenario || name === `${onlyScenario}.json`)

  if (!files.length) {
    throw new Error(`no scenario matches ${only}`)
  }

  return Promise.all(
    files.map(async file => ({ captureFilter: onlyCapture ?? null, scenario: await loadScenario(file) }))
  )
}

async function launch(): Promise<Browser> {
  return chromium.launch({
    args: ['--font-render-hinting=none', '--disable-lcd-text', '--force-color-profile=srgb', '--hide-scrollbars'],
    executablePath: process.env.JUDGE_CHROMIUM ?? DEFAULT_CHROMIUM
  })
}

interface RunResult {
  captures: Capture[]
  errors: string[]
  /** The step that failed, when the run stopped early; `captures` then holds the ones before it. */
  failure: null | string
  log: string[]
  target: TargetSession
}

interface ScenarioOptions extends RunOptions {
  /** Stop after the capture `captureFilter` names instead of running the remaining steps. */
  stopAtFilter?: boolean
  /** main target: record main's named random picks (main/draws.ts). */
  recordDraws?: boolean
}

async function readPicks(): Promise<Record<string, CapturePicks>> {
  return existsSync(PICKS) ? ((await Bun.file(PICKS).json()) as Record<string, CapturePicks>) : {}
}

/** Merge one run's picks into main-picks.json (a scenario without picks has no entry). */
async function writePicks(recorded: Map<string, CapturePicks>): Promise<void> {
  const all = await readPicks()

  for (const [scenario, draws] of recorded) {
    if (Object.keys(draws).length) {
      all[scenario] = draws
    } else {
      delete all[scenario]
    }
  }

  const sorted = Object.fromEntries(Object.entries(all).sort(([a], [b]) => a.localeCompare(b)))
  await Bun.write(PICKS, `${JSON.stringify(sorted, null, 1)}\n`)
}

async function runScenario(
  browser: Browser,
  args: Args,
  scenario: Scenario,
  captureFilter: null | string,
  options: ScenarioOptions = {}
): Promise<RunResult> {
  const target =
    args.target === 'main'
      ? await mainTarget(args.dist, scenario, { recordDraws: options.recordDraws })
      : await newTarget(args.dist, scenario, (await readPicks())[scenario.name])
  const run = new ScenarioRun(browser, scenario, target, options)
  const captures: Capture[] = []
  let failure: null | string = null

  try {
    await run.start()

    for (const [index, step] of scenario.steps.entries()) {
      try {
        const capture = await run.step(step)

        if (capture && (!captureFilter || capture.name === captureFilter)) {
          captures.push(capture)

          if (captureFilter && options.stopAtFilter) {
            break
          }
        }
      } catch (error) {
        const message = (error as Error).message.split('\n')
        failure = `step ${index + 1} (${JSON.stringify(step)}): ${message[0]}`
        run.log.push(`step failed: ${failure}`, ...message.slice(1, 14).map(line => `  ${line}`))
        break
      }
    }
  } finally {
    await run.close()
    await target.close()
  }

  return { captures, errors: run.errors(), failure, log: run.log, target }
}

/** A run log folded for the console: blocked requests counted per origin, repeated lines counted. */
function summarizeLog(log: string[]): string[] {
  const counts = new Map<string, number>()

  for (const line of log) {
    const blocked = /^blocked (?:websocket )?(\w+:\/\/[^/]+)/.exec(line)
    const key = blocked ? `blocked requests to ${blocked[1]}` : line
    counts.set(key, (counts.get(key) ?? 0) + 1)
  }

  return [...counts].map(([line, count]) => (count > 1 ? `${line} (x${count})` : line))
}

function entryFor(scenario: Scenario, capture: Capture, noise: null | string): CaptureEntry {
  return {
    capture: capture.name,
    description: capture.description,
    locale: scenario.settings.locale,
    noisy: noise !== null,
    ...(noise ? { noise } : {}),
    ...(capture.pageName ? { page: capture.pageName } : {}),
    route: capture.route,
    scenario: scenario.name,
    shell: scenario.settings.shell,
    theme: scenario.settings.theme,
    ...(capture.transparent ? { transparent: true } : {}),
    viewport: { deviceScaleFactor: VIEWPORT.deviceScaleFactor, height: capture.viewport.height, width: capture.viewport.width },
    window: capture.window
  }
}

/** Wire coverage across a capture run: what main's renderer asked and what the fake answered. */
class WireReport {
  answered = new Map<string, Set<string>>()
  unanswered = new Map<string, Set<string>>()
  bridgeMissing = new Map<string, Set<string>>()
  bridgeUsed = new Set<string>()

  add(scenario: string, session: MainTargetSession) {
    const note = (map: Map<string, Set<string>>, key: string) => {
      map.set(key, (map.get(key) ?? new Set()).add(scenario))
    }

    for (const key of session.backend.answered.keys()) {
      if (!key.startsWith('SERVER-REQUEST')) {
        note(this.answered, key)
      }
    }

    for (const key of session.backend.unanswered.keys()) {
      note(this.unanswered, key)
    }

    for (const key of session.bridgeLog.keys()) {
      if (key.startsWith('missing ')) {
        note(this.bridgeMissing, key.slice('missing '.length))
      } else {
        this.bridgeUsed.add(key.slice('read '.length))
      }
    }
  }

  toJSON() {
    const listed = (map: Map<string, Set<string>>) =>
      Object.fromEntries([...map.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([key, set]) => [key, [...set].sort()]))

    return {
      answered: listed(this.answered),
      bridgeMembersProvided: [...this.bridgeUsed].sort(),
      bridgeMembersAbsent: listed(this.bridgeMissing),
      unanswered: listed(this.unanswered)
    }
  }
}

async function capture(args: Args) {
  if (args.target !== 'main') {
    throw new Error('golden files are captured from main only: --target main')
  }

  const selected = await loadScenarios(args.only)
  const index: CaptureEntry[] = existsSync(INDEX) ? ((await Bun.file(INDEX).json()) as CaptureEntry[]) : []
  const wire = new WireReport()
  const drawn = new Map<string, CapturePicks>()
  const browser = await launch()
  let written = 0

  try {
    for (const { captureFilter, scenario } of selected) {
      const dir = join(GOLDEN, scenario.name)
      const existing = existsSync(dir) ? readdirSync(dir).filter(name => name.endsWith('.png')) : []
      const clashes = existing.filter(name => !captureFilter || name === `${captureFilter}.png`)

      if (clashes.length && !args.force) {
        throw new Error(`golden files exist for ${scenario.name}; pass --force to replace them`)
      }

      // Two runs: the first is the golden, the second measures noise.
      const first = await runScenario(browser, args, scenario, captureFilter, { recordDraws: true })
      const second = await runScenario(browser, args, scenario, captureFilter)
      // A golden screen is drawn in full: a run whose `wait` ran out caught it half drawn.
      const timedOut = [...first.log, ...second.log].find(line => line.startsWith('wait timed out'))
      const failed = first.failure ?? second.failure ?? timedOut

      if (failed) {
        throw new Error(`${scenario.name}: ${failed}`)
      }

      wire.add(scenario.name, first.target as MainTargetSession)
      drawn.set(scenario.name, (first.target as MainTargetSession).picks)

      if (!captureFilter && existsSync(dir)) {
        rmSync(dir, { recursive: true })
      }

      mkdirSync(dir, { recursive: true })

      for (const [position, shot] of first.captures.entries()) {
        const again = second.captures[position]
        const pixels = again ? comparePixels(shot.png, again.png) : { percent: 100 }
        const sameStructure = again?.aria === shot.aria && again?.page === shot.page
        const noise =
          pixels.percent > 0 || !sameStructure
            ? `two captures of main differ: ${pixels.percent.toFixed(3)}% pixels${sameStructure ? '' : ', structure'}`
            : null
        await Bun.write(join(dir, `${shot.name}.png`), shot.png)
        await Bun.write(join(dir, `${shot.name}.aria.yml`), shot.aria)
        await Bun.write(join(dir, `${shot.name}.page.json`), shot.page)
        const entry = entryFor(scenario, shot, noise)
        const at = index.findIndex(item => item.scenario === scenario.name && item.capture === shot.name)

        if (at >= 0) {
          index[at] = entry
        } else {
          index.push(entry)
        }

        written += 1
        console.log(`${scenario.name}/${shot.name}: written${noise ? ` (noisy: ${noise})` : ''}`)
      }

      if (!captureFilter) {
        // Drop index rows of captures this scenario no longer has.
        const names = new Set(first.captures.map(shot => shot.name))

        for (let at = index.length - 1; at >= 0; at -= 1) {
          if (index[at].scenario === scenario.name && !names.has(index[at].capture)) {
            index.splice(at, 1)
          }
        }
      }

      for (const line of summarizeLog(first.log)) {
        console.log(`  ${scenario.name}: ${line}`)
      }

      for (const error of first.errors) {
        console.log(`  ${scenario.name}: page error: ${error.split('\n')[0]}`)
      }
    }
  } finally {
    await browser.close()
  }

  index.sort((a, b) => a.scenario.localeCompare(b.scenario))
  await Bun.write(INDEX, `${JSON.stringify(index, null, 2)}\n`)
  await writePicks(drawn)

  if (!args.only) {
    await Bun.write(WIRE, `${JSON.stringify(wire.toJSON(), null, 2)}\n`)
  }

  console.log(`wrote ${written} captures`)
}

async function compare(args: Args) {
  const selected = await loadScenarios(args.only)
  const index = (await Bun.file(INDEX).json()) as CaptureEntry[]
  const browser = await launch()
  let total = 0
  let matched = 0
  let noisyTotal = 0
  const recordDraws = args.recordDraws && args.target === 'main'
  const drawn = new Map<string, CapturePicks>()

  // A full run starts from an empty output directory, so every diff in it is this run's
  // (a partial run keeps the other scenarios' files and replaces its own).
  if (!args.only && resolve(args.out) !== GOLDEN) rmSync(args.out, { recursive: true, force: true })
  mkdirSync(args.out, { recursive: true })
  for (const { scenario } of selected) rmSync(join(args.out, scenario.name), { recursive: true, force: true })

  try {
    for (const { captureFilter, scenario } of selected) {
      const result = await runScenario(browser, args, scenario, captureFilter, { recordDraws })

      if (recordDraws && !result.failure) {
        drawn.set(scenario.name, (result.target as MainTargetSession).picks)
      }

      if (result.failure) {
        console.log(`${scenario.name}: run stopped: ${result.failure}`)
      }

      for (const line of result.log.filter(item => item.startsWith('wait timed out'))) {
        console.log(`${scenario.name}: ${line}`)
      }

      const expected = index.filter(
        entry => entry.scenario === scenario.name && (!captureFilter || entry.capture === captureFilter)
      )

      for (const entry of expected) {
        total += 1
        noisyTotal += entry.noisy ? 1 : 0
        const shot = result?.captures.find(item => item.name === entry.capture)
        const label = `${scenario.name}/${entry.capture}`

        if (!shot) {
          console.log(`${label}: missing (no capture)`)
          continue
        }

        const goldenPng = await Bun.file(join(GOLDEN, scenario.name, `${entry.capture}.png`)).arrayBuffer()
        const goldenAria = await Bun.file(join(GOLDEN, scenario.name, `${entry.capture}.aria.yml`)).text()
        const goldenPage = await Bun.file(join(GOLDEN, scenario.name, `${entry.capture}.page.json`)).text()
        const pixels = comparePixels(Buffer.from(goldenPng), shot.png)
        const sameStructure = goldenAria === shot.aria && goldenPage === shot.page
        const ok = sameStructure && pixels.percent <= PIXEL_TOLERANCE_PERCENT
        matched += ok ? 1 : 0
        const outDir = join(args.out, scenario.name)

        if (!ok) {
          mkdirSync(outDir, { recursive: true })
          await Bun.write(join(outDir, `${entry.capture}.actual.png`), shot.png)

          if (pixels.diffPng) {
            await Bun.write(join(outDir, `${entry.capture}.diff.png`), pixels.diffPng)
          }

          if (!sameStructure) {
            await Bun.write(join(outDir, `${entry.capture}.actual.aria.yml`), shot.aria)
            await Bun.write(join(outDir, `${entry.capture}.actual.page.json`), shot.page)
            await Bun.write(
              join(outDir, `${entry.capture}.structure.diff`),
              lineDiff(goldenAria, shot.aria) + lineDiff(goldenPage, shot.page)
            )
          }
        }

        console.log(
          `${label}: structure: ${sameStructure ? 'equal' : 'differs'}, pixels: ${pixels.percent.toFixed(3)}%${entry.noisy ? ' (noisy)' : ''}${ok ? '' : ' MISMATCH'}`
        )
      }
    }
  } finally {
    await browser.close()
  }

  if (recordDraws) {
    await writePicks(drawn)
  }

  console.log(`MATCH: ${matched} of ${total} (${noisyTotal} noisy)`)
  console.log(`diffs in ${args.out}`)
}

async function record(args: Args) {
  const home = resolve(args.home ?? join(import.meta.dir, 'out', `record-home-${process.pid}`))

  if (existsSync(home) && readdirSync(home).length) {
    throw new Error(`${home} is not empty; record needs an empty home`)
  }

  mkdirSync(home, { recursive: true })
  const python =
    process.env.JUDGE_MAIN_PYTHON ??
    '/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin/python'
  const here = join(import.meta.dir, 'main')
  const proc = Bun.spawn(
    [process.env.JUDGE_MAIN_RUNNER ?? '/home/dev/workspaces/_refs/b.sh', python, '-I', join(here, 'record.py'), join(here, 'requests.json'), join(here, 'backdrop.json')],
    { env: { ...process.env, BENCH_CWD: home, BENCH_HOME: home }, stderr: 'inherit', stdout: 'inherit' }
  )

  if ((await proc.exited) !== 0) {
    throw new Error('record failed')
  }
}

/** Run scenarios and write every capture with the run's logs, without comparing (for authoring). */
async function shoot(args: Args) {
  const selected = await loadScenarios(args.only)
  const browser = await launch()

  try {
    for (const { captureFilter, scenario } of selected) {
      const dir = join(args.out, scenario.name)
      mkdirSync(dir, { recursive: true })
      const result = await runScenario(browser, args, scenario, captureFilter)

      for (const shot of result.captures) {
        await Bun.write(join(dir, `${shot.name}.png`), shot.png)
        await Bun.write(join(dir, `${shot.name}.aria.yml`), shot.aria)
        await Bun.write(join(dir, `${shot.name}.page.json`), shot.page)
      }

      const lines = [...result.log, ...result.errors.map(error => `page error: ${error}`)]

      if (args.target === 'main') {
        const session = result.target as MainTargetSession
        lines.push(...[...session.backend.unanswered.keys()].map(key => `unanswered ${key}`))
        lines.push(...[...session.bridgeLog.keys()].filter(key => key.startsWith('missing')).map(key => `bridge ${key}`))
        lines.push(...session.rpcLog.map(line => `rpc ${line.slice(0, 300)}`))
      }

      await Bun.write(join(dir, 'log.txt'), `${lines.join('\n')}\n`)
      console.log(
        `${scenario.name}: ${result.captures.length} captures, ${result.errors.length} page errors${result.failure ? `, STOPPED at ${result.failure}` : ''} -> ${dir}`
      )
    }
  } finally {
    await browser.close()
  }
}

/**
 * Write `<capture>.layout.json` (layout.ts) for each selected capture, from the same run `compare`
 * makes, and report how the run's screenshot compares with the golden one (0.000% for main shows the
 * run was as deterministic as a capture).
 */
async function inspect(args: Args) {
  if (args.diff) {
    const [a, b] = args.diff
    const out = args.outGiven ? args.out : join(import.meta.dir, 'out', 'layout-diff')
    guardGolden(out)
    mkdirSync(out, { recursive: true })
    await diffLayoutPaths(a, b, out)

    return
  }

  const out = args.outGiven ? args.out : join(import.meta.dir, 'out', `layout-${args.target}`)
  guardGolden(out)
  const selected = await loadScenarios(args.only)
  const browser = await launch()
  let written = 0
  let bytes = 0

  try {
    for (const { captureFilter, scenario } of selected) {
      const result = await runScenario(browser, args, scenario, captureFilter, {
        layout: name => !captureFilter || name === captureFilter,
        stopAtFilter: true
      })

      if (result.failure) {
        console.log(`${scenario.name}: run stopped: ${result.failure}`)
      }

      if (captureFilter && !result.captures.length) {
        console.log(`${scenario.name}/${captureFilter}: missing (no capture)`)
      }

      const dir = join(out, scenario.name)
      mkdirSync(dir, { recursive: true })

      for (const shot of result.captures) {
        const layout: Layout = {
          capture: shot.name,
          route: shot.route,
          scenario: scenario.name,
          target: args.target,
          ...shot.layout!
        }
        const text = layoutText(layout)
        const file = join(dir, `${shot.name}.layout.json`)
        await Bun.write(file, text)
        const golden = join(GOLDEN, scenario.name, `${shot.name}.png`)
        const pixels = existsSync(golden)
          ? `${comparePixels(Buffer.from(await Bun.file(golden).arrayBuffer()), shot.png).percent.toFixed(3)}%`
          : 'no golden'
        written += 1
        bytes += text.length
        console.log(
          `${scenario.name}/${shot.name}: ${layout.elements.length} elements, ${(text.length / 1024).toFixed(0)} KiB, pixels vs golden: ${pixels} -> ${relative(process.cwd(), file)}`
        )
      }
    }
  } finally {
    await browser.close()
  }

  console.log(`wrote ${written} layouts (${(bytes / 1024 / 1024).toFixed(1)} MiB) to ${out}`)
}

/** Pretty JSON with one element per line, so the file reads and greps by element. */
function layoutText(layout: Layout): string {
  const { elements, ...head } = layout
  const top = JSON.stringify({ ...head, elements: [] }, null, 1)

  return `${top.slice(0, -4)}[\n${elements.map(el => `  ${JSON.stringify(el)}`).join(',\n')}\n ]\n}\n`
}

function guardGolden(out: string) {
  if (resolve(out) === GOLDEN || resolve(out).startsWith(`${GOLDEN}/`)) {
    throw new Error(`refusing to write into the golden files: ${out}`)
  }
}

const args = parseArgs(process.argv.slice(2))

switch (args.command) {
  case 'capture':
    await capture(args)
    break
  case 'compare':
    await compare(args)
    break
  case 'record':
    await record(args)
    break
  case 'shoot':
    await shoot(args)
    break
  case 'inspect':
    await inspect(args)
    break
  default:
    console.log('usage: judge.ts capture|compare|shoot|inspect|record [--target main|new] [--dist <dir>] [--only s[/c]] [--force] [--out <dir>]')
    process.exit(args.command === 'help' ? 0 : 2)
}
