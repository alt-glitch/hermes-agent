/** Detect sustained speech over a running turn. Calibrate on room noise before
 * playback, never the speaker itself. Peaks and brief intra-word dips should
 * neither interrupt a reply nor erase the beginning of a genuine interruption. */
import type { VoiceOptions } from './options'

type Decision = 'wait' | 'rotate' | 'interrupt'

export const detectInterruption = (options: VoiceOptions, startedAt: number) => {
  const quiet: number[] = []
  let floor = 0
  let calibrated = false
  let recent: { time: number; high: boolean }[] = []
  const calibrate = (sample: number) => {
    quiet.push(sample)
    if (quiet.length > 60) quiet.shift()
    floor = quiet.toSorted((a, b) => a - b)[Math.floor(quiet.length / 2)] ?? 0
  }
  return (time: number, level: number | null, audibleSince: number | null): Decision => {
    const playing = audibleSince !== null
    const elapsed = time - startedAt
    if (!calibrated) {
      if (!playing && level !== null) calibrate(level)
      calibrated = playing || elapsed >= 400
    }
    const ambient = Math.max(options.threshold, floor * 3.5 * options.bargeScale)
    const threshold = playing ? Math.min(0.12, Math.max(ambient, 0.046 * options.bargeScale)) : ambient
    if (calibrated && !playing && level !== null && level < threshold) calibrate(level)
    const high =
      calibrated &&
      level !== null &&
      level >= threshold &&
      (audibleSince === null || time - audibleSince >= options.graceMs)
    recent = [...recent.filter(item => time - item.time <= 300), { time, high }]
    const span = time - (recent[0]?.time ?? time)
    if (
      high &&
      span >= 240 &&
      recent.length >= 5 &&
      recent.filter(item => item.high).length >= recent.length * 0.8
    )
      return 'interrupt'
    return elapsed >= 5000 && !recent.some(item => item.high) ? 'rotate' : 'wait'
  }
}
