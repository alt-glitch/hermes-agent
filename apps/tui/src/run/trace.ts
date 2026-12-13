/** Milestones for the benchmark (`HERMES_TERMINAL_TRACE=<file>`): wall-clock ms since the epoch and the RSS. */

import { appendFileSync } from 'node:fs'

export function trace(name: string): void {
  const file = process.env['HERMES_TERMINAL_TRACE']
  if (file === undefined || file === '') return
  const at = performance.timeOrigin + performance.now()
  appendFileSync(file, `${JSON.stringify({ name, at, rss: process.memoryUsage().rss })}\n`)
}
