/**
 * The terminal UI judge.
 *
 *   bun apps/tui/judge/run.ts capture [--only a,b]      drive main, write contracts/tui/ goldens
 *   bun apps/tui/judge/run.ts index                     rewrite contracts/tui/INDEX.md and scenarios.json
 *   bun apps/tui/judge/run.ts check [--target new|main] [--only a,b] [--out DIR]
 *                                                       drive a target, compare with the goldens
 *
 * `check` prints one line per kept screen (MATCH, DIFF, RACY or MISSING, then whether the colors
 * match too) and ends with `MATCH: n of m`. Screens marked racy are shown but not counted. With
 * `--out` it writes what the target showed and a diff per screen there.
 */

/* oxlint-disable no-await-in-loop -- the judge drives one program, one step after another */

import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { bracketedPaste, keyStrokes } from './keys'
import { matches, normalize, type Pattern, type Scenario, type Step } from './scenario'
import { SCENARIOS } from './scenarios'
import { launchFor, type TargetName } from './targets'
import { Pty, type Screen } from './terminal'
import { makeWorld, REPO, type World } from './world'

const GOLDEN = join(REPO, 'contracts', 'tui')
/**
 * A screen the rewrite draws differently from main on purpose (a defect of main's, with the reason
 * in contracts/intended/REASONS.md) is compared with `contracts/intended/tui/<same path>`; the
 * golden file stays what main showed.
 */
const INTENDED = join(REPO, 'contracts', 'intended', 'tui')

/** The file a screen is compared with: the intended one when it exists, else main's golden. */
function expected(scenario: string, file: string): { dir: string; intended: boolean } {
  const intended = join(INTENDED, scenario)
  return existsSync(join(intended, `${file}.txt`))
    ? { dir: intended, intended: true }
    : { dir: join(GOLDEN, scenario), intended: false }
}

export interface Kept {
  readonly scenario: string
  readonly file: string
  readonly step: Extract<Step, { snap: string }>
  readonly size: readonly [number, number]
  readonly screen: Screen | null
  readonly error: string | null
}

class Driver {
  private pty: Pty
  size: readonly [number, number]

  constructor(
    private readonly target: TargetName,
    private readonly world: World,
    scenario: Scenario,
  ) {
    this.size = scenario.size
    this.pty = new Pty(launchFor(target, world, scenario.args ?? [], this.size))
  }

  async run(step: Step): Promise<Screen | null> {
    if ('keys' in step) {
      for (const stroke of keyStrokes(step.keys)) {
        this.pty.write(stroke)
        // A lone Esc followed at once by a key reads as Alt+key, in any terminal UI: wait it out.
        await Bun.sleep(stroke === '\x1b' ? 250 : (step.gap ?? 25))
      }
    } else if ('paste' in step) {
      this.pty.write(bracketedPaste(step.paste))
    } else if ('resize' in step) {
      this.size = step.resize
      this.pty.resize(step.resize[0], step.resize[1])
    } else if ('wait' in step) {
      await this.waitFor(step.wait, step.timeout ?? 30_000)
    } else if ('pause' in step) {
      await Bun.sleep(step.pause)
    } else if ('relaunch' in step) {
      await this.pty.stop()
      this.pty = new Pty(launchFor(this.target, this.world, step.relaunch, this.size))
    } else {
      if (step.until !== undefined) await this.waitFor(step.until, 30_000)
      return this.settled(step.settle ?? 600)
    }
    return null
  }

  private async waitFor(pattern: Pattern, timeout: number): Promise<void> {
    const deadline = Date.now() + timeout
    for (;;) {
      const screen = await this.pty.screen()
      if (matches(screen.text, pattern)) return
      if (Date.now() > deadline) {
        throw new Error(`timed out waiting for ${String(pattern)}; screen:\n${screen.text.join('\n')}`)
      }
      if (this.pty.exitCode !== null)
        throw new Error(`program exited (${this.pty.exitCode}) waiting for ${String(pattern)}`)
      await Bun.sleep(50)
    }
  }

  /** The screen once its normalized text has stayed the same for `quiet` ms (at most 10 s). */
  private async settled(quiet: number): Promise<Screen> {
    const deadline = Date.now() + 10_000
    let screen = await this.pty.screen()
    let key = screen.text.map(normalize).join('\n')
    let since = Date.now()
    while (Date.now() - since < quiet && Date.now() < deadline) {
      await Bun.sleep(50)
      screen = await this.pty.screen()
      const next = screen.text.map(normalize).join('\n')
      if (next !== key) {
        key = next
        since = Date.now()
      }
    }
    return screen
  }

  stop(): Promise<void> {
    return this.pty.stop()
  }
}

export async function drive(target: TargetName, scenario: Scenario): Promise<Kept[]> {
  const world = await makeWorld(scenario.name, scenario.model, scenario.config ?? '')
  const kept: Kept[] = []
  const driver = new Driver(target, world, scenario)
  let index = 0
  let failure: string | null = null
  try {
    for (const step of scenario.steps) {
      if ('snap' in step) index += 1
      const file = 'snap' in step ? `${String(index).padStart(2, '0')}-${step.snap}` : ''
      if (failure !== null) {
        if ('snap' in step)
          kept.push({ scenario: scenario.name, file, step, size: driver.size, screen: null, error: failure })
        continue
      }
      try {
        const screen = await driver.run(step)
        if ('snap' in step)
          kept.push({ scenario: scenario.name, file, step, size: driver.size, screen, error: null })
      } catch (error) {
        failure = (error as Error).message
        if ('snap' in step)
          kept.push({ scenario: scenario.name, file, step, size: driver.size, screen: null, error: failure })
      }
    }
  } finally {
    await driver.stop()
    await world.close()
  }
  return kept
}

/**
 * A screen as kept in a golden file. In the styled form a row that a normalization touched is
 * written as `{~}` and its normalized text: its colors are not compared, since the replaced text
 * (a clock, an id) carried them.
 */
function render(screen: Screen, styled: boolean): string {
  const rows = screen.text.map((row, y) => {
    const plain = normalize(row)
    if (!styled) return plain.trimEnd()
    return plain === row ? (screen.styled[y] ?? '') : `{~}${plain.trimEnd()}`
  })
  return `${rows.join('\n')}\n`
}

/**
 * A golden file under today's normalization rules (rules only ever grow, and each is idempotent on
 * text it already rewrote), so adding a rule does not need a new capture.
 */
function renormalize(golden: string, styled = false, plain = ''): string {
  const plainRows = plain.split('\n')
  return golden
    .split('\n')
    .map((row, y) => {
      if (!styled) return normalize(row).trimEnd()
      if (row.startsWith('{~}')) return `{~}${normalize(row.slice(3)).trimEnd()}`
      // A rule added since the capture may touch a row kept with its colours: compare it as text.
      const text = plainRows[y] ?? ''
      const now = normalize(text).trimEnd()
      return now === text.trimEnd() ? row : `{~}${now}`
    })
    .join('\n')
}

/**
 * The rows under the session panel's bottom border (the conversation, the status rule, the
 * composer): what the terminal UI draws itself, as opposed to the panel's backend facts (tool
 * list, skill count, system prompt size). The whole screen when no border is on it.
 */
function below(text: string): string {
  const rows = text.split('\n')
  const border = rows.findLastIndex(row => row.trimStart().startsWith('╰'))
  return rows.slice(border + 1).join('\n')
}

function selected(only: string | undefined): Scenario[] {
  if (only === undefined) return [...SCENARIOS]
  const names = new Set(only.split(','))
  const unknown = [...names].filter(name => !SCENARIOS.some(s => s.name === name))
  if (unknown.length > 0) throw new Error(`unknown scenarios: ${unknown.join(', ')}`)
  return SCENARIOS.filter(s => names.has(s.name))
}

function describe(pattern: Pattern | undefined): string {
  if (pattern === undefined) return ''
  return typeof pattern === 'string' ? JSON.stringify(pattern) : String(pattern)
}

/** Scenarios as JSON: patterns written as `/source/`. */
function asData(_key: string, value: unknown): unknown {
  return value instanceof RegExp ? `/${value.source}/` : value
}

/** The screens a scenario keeps: file name, the step, and the terminal size at that step. */
function screens(
  scenario: Scenario,
): { file: string; step: Extract<Step, { snap: string }>; size: readonly [number, number] }[] {
  const out: { file: string; step: Extract<Step, { snap: string }>; size: readonly [number, number] }[] = []
  let size = scenario.size
  for (const step of scenario.steps) {
    if ('resize' in step) size = step.resize
    if ('snap' in step)
      out.push({ file: `${String(out.length + 1).padStart(2, '0')}-${step.snap}`, step, size })
  }
  return out
}

/** INDEX.md and scenarios.json, from the scenarios and the goldens on disk. */
function writeIndex(): void {
  const lines = [
    '# Terminal UI golden screens (captured from `main`)',
    '',
    'Written by `bun apps/tui/judge/run.ts capture`; never edit by hand. Each screen is two files:',
    '`NN-name.txt` (text, normalized: clocks, elapsed times, ids, version, spinner frames) and',
    '`NN-name.styled.txt` (the same rows with `{fg=..,bg=..,b,dim,i,u,inv}` tags where the style is',
    'not the default). The steps that lead to each screen are in `apps/tui/judge/scenarios.ts`;',
    '`scenarios.json` here is a copy of them as data. Racy screens depend on timing and are not counted.',
    '',
    '| Scenario | Size | Screen | Waits for | Note |',
    '|---|---|---|---|---|',
  ]
  for (const scenario of SCENARIOS) {
    for (const k of screens(scenario)) {
      const missing = !existsSync(join(GOLDEN, scenario.name, `${k.file}.txt`))
      const note = [k.step.racy ? 'racy' : '', k.step.note ?? '', missing ? 'NOT CAPTURED' : '']
        .filter(Boolean)
        .join('; ')
      lines.push(
        `| ${scenario.name} | ${k.size[0]}x${k.size[1]} | ${k.file} | ${describe(k.step.until).replaceAll('|', '\\|')} | ${note.replaceAll('|', '\\|')} |`,
      )
    }
  }
  lines.push('', '## Scenarios', '')
  for (const scenario of SCENARIOS)
    lines.push(`- **${scenario.name}** (${scenario.size[0]}x${scenario.size[1]}): ${scenario.about}`)
  writeFileSync(join(GOLDEN, 'INDEX.md'), `${lines.join('\n')}\n`)
  writeFileSync(join(GOLDEN, 'scenarios.json'), `${JSON.stringify(SCENARIOS, asData, 2)}\n`)
}

async function capture(only: string | undefined): Promise<void> {
  for (const scenario of selected(only)) {
    const kept = await drive('main', scenario)
    const dir = join(GOLDEN, scenario.name)
    mkdirSync(dir, { recursive: true })
    for (const k of kept) {
      if (k.screen === null) {
        process.stdout.write(`FAILED  ${scenario.name}/${k.file}: ${k.error?.split('\n')[0]}\n`)
        continue
      }
      writeFileSync(join(dir, `${k.file}.txt`), render(k.screen, false))
      writeFileSync(join(dir, `${k.file}.styled.txt`), render(k.screen, true))
      process.stdout.write(`kept    ${scenario.name}/${k.file}\n`)
    }
  }
  writeIndex()
}

async function check(target: TargetName, only: string | undefined, out: string | undefined): Promise<number> {
  let counted = 0
  let matched = 0
  let styled = 0
  let tails = 0
  let intendedCount = 0
  for (const scenario of selected(only)) {
    const kept = await drive(target, scenario)
    for (const k of kept) {
      const name = `${scenario.name}/${k.file}`
      const goldenText = join(GOLDEN, scenario.name, `${k.file}.txt`)
      if (!k.step.racy) counted += 1
      if (!existsSync(goldenText)) {
        process.stdout.write(`NOGOLD  ${name}\n`)
        continue
      }
      if (k.screen === null) {
        process.stdout.write(`${k.step.racy ? 'RACY   ' : 'MISSING'} ${name}: ${k.error?.split('\n')[0]}\n`)
        continue
      }
      const want = expected(scenario.name, k.file)
      const wantText = renormalize(readFileSync(join(want.dir, `${k.file}.txt`), 'utf8'))
      const text = render(k.screen, false)
      const style = render(k.screen, true)
      const textOk = text === wantText
      const styleOk =
        style ===
        renormalize(
          readFileSync(join(want.dir, `${k.file}.styled.txt`), 'utf8'),
          true,
          readFileSync(join(want.dir, `${k.file}.txt`), 'utf8'),
        )
      const tailOk = textOk || below(text) === below(wantText)
      if (want.intended && !k.step.racy) intendedCount += 1
      if (!k.step.racy && textOk) matched += 1
      if (!k.step.racy && textOk && styleOk) styled += 1
      if (!k.step.racy && tailOk) tails += 1
      const verdict = k.step.racy ? 'RACY   ' : textOk ? 'MATCH  ' : 'DIFF   '
      const note =
        (want.intended ? ' [intended]' : '') +
        (textOk ? (styleOk ? '' : ' (colors differ)') : tailOk ? ' (same below the session panel)' : '')
      process.stdout.write(`${verdict} ${name}${note}\n`)
      if (out !== undefined) {
        const dir = join(out, scenario.name)
        mkdirSync(dir, { recursive: true })
        writeFileSync(join(dir, `${k.file}.txt`), text)
        writeFileSync(join(dir, `${k.file}.styled.txt`), style)
      }
    }
  }
  process.stdout.write(
    `MATCH: ${matched} of ${counted} (with colors: ${styled}; same below the session panel: ${tails}; ${intendedCount} compared to an intended difference)\n`,
  )
  return matched === counted ? 0 : 1
}

function option(args: readonly string[], name: string): string | undefined {
  const at = args.indexOf(name)
  return at >= 0 ? args[at + 1] : undefined
}

if (import.meta.main) {
  const [command, ...args] = process.argv.slice(2)
  const only = option(args, '--only')
  if (command === 'capture') {
    await capture(only)
  } else if (command === 'index') {
    writeIndex()
  } else if (command === 'check') {
    const target = (option(args, '--target') ?? 'new') as TargetName
    process.exitCode = await check(target, only, option(args, '--out'))
  } else {
    process.stderr.write('usage: run.ts capture|check [--target new|main] [--only a,b] [--out DIR]\n')
    process.exitCode = 2
  }
}
