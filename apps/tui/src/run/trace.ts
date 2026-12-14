/** Milestones for the benchmark (`HERMES_TERMINAL_TRACE=<file>`): wall-clock ms since the epoch and the RSS. */

import { randomUUID } from 'node:crypto'
import { appendFileSync } from 'node:fs'
import type { WireClient } from '@hermes/wire'

export function trace(name: string): void {
  const file = process.env['HERMES_TERMINAL_TRACE']
  if (file === undefined || file === '') return
  const at = performance.timeOrigin + performance.now()
  appendFileSync(file, `${JSON.stringify({ name, at, rss: process.memoryUsage().rss })}\n`)
}

/**
 * Shared metrics' launch-to-ready time, once per TUI process; the backend latches on the launch id too, so a
 * restarted backend never counts it twice (`main`'s startupLatency.ts).
 */
export class LaunchLatency {
  private readonly id = randomUUID()
  private sent = false

  /** Node's process start is the earliest moment the TUI owns: its uptime at the first ready is the launch
   *  latency. The backend buckets it and drops it unless the profile opted in; fire and forget. */
  ready(client: WireClient): void {
    if (this.sent) return
    this.sent = true
    const elapsed = Math.round(process.uptime() * 1000)
    const report = { surface: 'tui', elapsed_ms: elapsed, launch_id: this.id } as const
    client.call('shared_metrics.startup_latency', report).catch(() => null)
  }
}
