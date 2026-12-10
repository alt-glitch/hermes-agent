/**
 * Start-up time of `hermes --tui`, main against this tree, in a 100x30 pseudo-terminal:
 * process start to the first painted frame (the banner and the prompt glyph on screen) and to
 * ready (the status rule says `ready`: the backend answered and the session is bound).
 *
 *   bun scripts/bench.ts [runs]
 *
 * Runs alternate main and new. "cold" uses a fresh home per run (main also starts its gateway
 * daemon); "warm" reuses one home (main's daemon is already up; the new UI starts its backend
 * child every time, as it always does). Prints median and range per case, and the load average.
 */

/* oxlint-disable no-await-in-loop -- runs are sequential on purpose: they must not overlap */

import { loadavg } from 'node:os'
import { launchFor, type TargetName } from '../judge/targets'
import { Pty } from '../judge/terminal'
import { makeWorld, type World } from '../judge/world'

const runs = Number(process.argv[2] ?? 5)

interface Sample {
  readonly frame: number
  readonly ready: number
}

async function measure(target: TargetName, world: World): Promise<Sample> {
  const pty = new Pty(launchFor(target, world, [], [100, 30]))
  let frame = 0
  const deadline = Date.now() + 60_000
  try {
    for (;;) {
      const text = (await pty.screen()).text.join('\n')
      const now = performance.now() - pty.started
      if (frame === 0 && text.includes('Hermes Agent') && text.includes('❯')) frame = now
      if (/─ ready │/.test(text)) return { frame: frame || now, ready: now }
      if (Date.now() > deadline) throw new Error(`${target} never became ready:\n${text}`)
      await Bun.sleep(2)
    }
  } finally {
    await pty.stop()
  }
}

function summary(values: readonly number[]): string {
  const sorted = values.toSorted((a, b) => a - b)
  const median = sorted[Math.floor(sorted.length / 2)] ?? 0
  return `${median.toFixed(0)} ms (${(sorted[0] ?? 0).toFixed(0)}-${(sorted.at(-1) ?? 0).toFixed(0)})`
}

async function main(): Promise<void> {
  const results: Record<string, Sample[]> = {}
  const record = (key: string, sample: Sample): void => {
    ;(results[key] ??= []).push(sample)
  }
  process.stdout.write(
    `load before: ${loadavg()
      .map(n => n.toFixed(2))
      .join(' ')}\n`,
  )
  for (let i = 0; i < runs; i++) {
    for (const target of ['main', 'new'] as const) {
      const world = await makeWorld(`bench-cold-${target}`, [], '')
      try {
        record(`${target} cold`, await measure(target, world))
      } finally {
        await world.close()
      }
    }
  }
  const warm: Record<string, World> = {}
  for (const target of ['main', 'new'] as const) {
    warm[target] = await makeWorld(`bench-warm-${target}`, [], '')
    await measure(target, warm[target]) // first start: main's daemon comes up
  }
  for (let i = 0; i < runs; i++) {
    for (const target of ['main', 'new'] as const) {
      const world = warm[target]
      if (world !== undefined) record(`${target} warm`, await measure(target, world))
    }
  }
  for (const world of Object.values(warm)) await world.close()
  process.stdout.write(
    `load after: ${loadavg()
      .map(n => n.toFixed(2))
      .join(' ')}\n`,
  )
  process.stdout.write('| case | first frame, median (range) | ready, median (range) |\n|---|---|---|\n')
  for (const [key, samples] of Object.entries(results)) {
    process.stdout.write(
      `| ${key} | ${summary(samples.map(s => s.frame))} | ${summary(samples.map(s => s.ready))} |\n`,
    )
  }
}

await main()
