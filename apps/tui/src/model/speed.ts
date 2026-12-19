/**
 * The model's recent speed, as the status rule shows it: average seconds per call and output tokens
 * per second over the last 10 calls of this process (main keeps a 10-call window per agent, empty
 * after a restart). The wire reports each turn's sums, so the window holds turns and keeps the
 * newest ones whose calls add up to 10 (exact while turns make one call each, as most do).
 */

import type { Usage } from '@hermes/wire'

const WINDOW_CALLS = 10

interface Sample {
  readonly calls: number
  readonly seconds: number
  readonly output: number
}

export interface SpeedReading {
  readonly latency: number
  readonly tps: number | null
}

/** Main's guard: a reading is shown only when it is a finite number in (0, 1e6). */
function sane(value: number): boolean {
  return Number.isFinite(value) && value > 0 && value < 1e6
}

const tenth = (value: number): number => Math.round(value * 10) / 10

export class Speed {
  private samples: Sample[] = []

  /** A finished turn's usage; turns that made no timed call leave the window as it was. */
  add(usage: Usage): void {
    if (usage.api_calls <= 0 || usage.model_seconds <= 0) return
    this.samples.push({ calls: usage.api_calls, seconds: usage.model_seconds, output: usage.output_tokens })
    let calls = 0
    let keep = this.samples.length
    while (keep > 0 && calls < WINDOW_CALLS) {
      keep -= 1
      calls += this.samples[keep]?.calls ?? 0
    }
    this.samples = this.samples.slice(keep)
  }

  clear(): void {
    this.samples = []
  }

  reading(): SpeedReading | null {
    let calls = 0
    let seconds = 0
    let output = 0
    for (const sample of this.samples) {
      calls += sample.calls
      seconds += sample.seconds
      output += sample.output
    }
    if (calls === 0) return null
    const latency = seconds / calls
    const tps = output / seconds
    if (!sane(latency)) return null
    return { latency: tenth(latency), tps: sane(tps) ? tenth(tps) : null }
  }
}
