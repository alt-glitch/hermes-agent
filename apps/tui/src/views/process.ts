/**
 * A background process, drawn from its value in every state (product.md §5 and §Surfaces): one row
 * under the tool call that started it, and the processes panel (`/ps`, Ctrl+B) that lists every
 * process of the session with the selected one's output below. Functions of their arguments only.
 */

import type { Line, Span, Style } from '../text/styled'
import { padEnd, textWidth, truncate } from '../text/width'
import { sanitize } from '../text/sanitize'
import type { Theme } from '../view/theme'
import type { LostCause, Process, ProcessState } from '@hermes/wire'

const sp = (text: string, style: Style = {}): Span => ({ text, style })
const SPIN = ['◐', '◓', '◑', '◒']

export function duration(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds))
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m}m ${String(s % 60).padStart(2, '0')}s`
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m`
}

/** A settled thing's time as a row's right column says it: `0.2s` under 10 s (never `0s` or `0.0s`), then
 * `14s`, `1m 05s`. */
export function took(seconds: number): string {
  if (seconds < 10) return `${Math.max(0.1, seconds).toFixed(1)}s`
  return duration(seconds)
}

const LOST: Record<LostCause, string> = {
  backend_gone: 'its sandbox went away',
  owner_died: 'Hermes stopped while it ran',
  exit_unseen: 'it ended after Hermes restarted; its exit status is unknown',
}

/** A process still running from before Hermes restarted (core #36): listed and stoppable again. */
export const REATTACHED = 'still running after a restart'

/** What it printed to the backend that died is not shown (core: a reattached process's output starts empty). */
export const BEFORE_RESTART = 'what it printed before Hermes restarted is not shown'

export function reattached(p: Process): boolean {
  return p.reattached_at !== null && p.state.kind === 'running'
}

/** The state as a mark, its colour, and the words after the command. */
export function processStatus(
  state: ProcessState,
  started: number,
  now: number,
  t: Theme,
): { mark: string; style: Style; words: string; settled: boolean } {
  switch (state.kind) {
    case 'running':
      return {
        mark: SPIN[Math.floor(now * 4) % SPIN.length] ?? '◐',
        style: { fg: t.accent },
        words: duration(now - state.since),
        settled: false,
      }
    case 'exited':
      return state.code === 0
        ? { mark: '✓', style: { fg: t.ok }, words: duration(state.at - started), settled: true }
        : {
            mark: '✗',
            style: { fg: t.error },
            words: `exit ${state.code} · ${duration(state.at - started)}`,
            settled: true,
          }
    case 'signalled': {
      const who =
        state.stopped_by === 'user'
          ? 'stopped by you'
          : state.stopped_by === 'model'
            ? 'stopped by Hermes'
            : state.stopped_by === 'session_close'
              ? 'stopped when the session closed'
              : state.stopped_by === 'shutdown'
                ? 'stopped at shutdown'
                : `killed (signal ${state.signal})`
      const sig = state.stopped_by === null ? '' : ` · signal ${state.signal}`
      return {
        mark: '■',
        style: { fg: t.warn },
        words: `${who}${sig} · ${duration(state.at - started)}`,
        settled: true,
      }
    }
    case 'lost':
      return { mark: '?', style: { fg: t.muted }, words: `lost: ${LOST[state.cause]}`, settled: true }
    default: {
      const _exhaustive: never = state
      return _exhaustive
    }
  }
}

/** The last *n* lines of *tail*; none when it printed nothing (never an empty rail row). */
function lastLines(tail: string, n: number): string[] {
  const text = sanitize(tail).replace(/\n+$/, '')
  return n <= 0 || text.trim() === '' ? [] : text.split('\n').slice(-n)
}

/**
 * The process's rows in the transcript, under its tool call: the command and its state on one line;
 * while it runs, its newest output line; when it failed, the last three; a count of watch matches.
 */
export function processRows(p: Process, now: number, t: Theme, width: number, under = false): Line[] {
  const s = processStatus(p.state, p.started_at, now, t)
  const badge = p.backend === 'local' ? '' : ` · ${p.backend}`
  const words: Span[] = [
    sp(s.words, { fg: s.mark === '✗' ? t.error : s.settled ? t.muted : t.text }),
    ...(badge === '' ? [] : [sp(badge, { fg: t.accent })]),
    ...(reattached(p) ? [sp(` · ${REATTACHED}`, { fg: t.muted })] : []),
  ]
  const head: Line = under
    ? [
        sp('    ⎿ ', { fg: t.border }),
        sp(`${s.mark} `, s.style),
        sp(p.state.kind === 'running' ? 'running in the background · ' : ''),
        ...words,
      ]
    : (() => {
        const room = Math.max(8, width - 6 - textWidth(s.words + badge) - 2)
        const cmd = truncate(sanitize(p.command).replace(/\s+/g, ' '), room)
        return [
          sp('    '),
          sp(`${s.mark} `, s.style),
          sp(padEnd(cmd, room), { fg: s.settled && s.mark === '✓' ? t.muted : t.text }),
          sp('  '),
          ...words,
        ]
      })()
  const out: Line[] = [head]
  const failed = p.state.kind === 'exited' && p.state.code !== 0
  const show = p.state.kind === 'running' ? 1 : failed ? 3 : 0
  for (const l of lastLines(p.output.tail, show))
    out.push([sp('      │ ', { fg: t.border }), sp(truncate(l, width - 9), { fg: t.muted })])
  if (p.watch.hits > 0) out.push([sp(`      ◆ ${p.watch.hits} watch matches`, { fg: t.accent })])
  return out
}

/** `2 running · 3 done · 1 failed`: the counts that are not zero, in a fixed order. */
export function processCounts(all: readonly Process[]): string {
  const n = { running: 0, done: 0, failed: 0, stopped: 0, lost: 0 }
  for (const p of all) {
    const st = p.state
    if (st.kind === 'running') n.running++
    else if (st.kind === 'exited' && st.code === 0) n.done++
    else if (st.kind === 'exited') n.failed++
    else if (st.kind === 'signalled') n.stopped++
    else n.lost++
  }
  const parts = Object.entries(n).flatMap(([k, v]) => (v > 0 ? [`${v} ${k}`] : []))
  return parts.length > 0 ? parts.join(' · ') : 'none yet'
}

/**
 * One process in the panel: cursor, mark, command, state words and duration, the turn that started it
 * and its backend when not local (both dropped under 88 columns). `stopping`: a stop was asked for.
 */
export function processPanelRow(
  p: Process,
  on: boolean,
  now: number,
  t: Theme,
  width: number,
  stopping: boolean,
): Line {
  const st = processStatus(p.state, p.started_at, now, t)
  const s = stopping && !st.settled ? { ...st, mark: '■', style: { fg: t.warn }, words: 'stopping…' } : st
  const wide = width >= 88
  const turn = wide ? padEnd(`turn ${p.started_by.turn}`, 8) : ''
  const where = wide && p.backend !== 'local' ? ` · ${sanitize(p.backend)}` : ''
  const said =
    !s.settled && !stopping ? `running · ${s.words}${reattached(p) ? ' · restarted' : ''}` : s.words
  const words = truncate(said + where, Math.max(8, Math.floor(width * 0.3)))
  const right =
    padEnd(words, Math.min(28, Math.max(textWidth(words), Math.floor(width * 0.3)))) +
    (turn ? '  ' + turn : '')
  const room = Math.max(10, width - 5 - textWidth(right) - 2)
  return [
    sp(on ? ' ▌ ' : '   ', { fg: t.accent, bold: true }),
    sp(`${s.mark} `, s.style),
    sp(padEnd(truncate(sanitize(p.command).replace(/\s+/g, ' '), room), room), {
      fg: s.settled ? t.muted : t.text,
      ...(on ? { bold: true } : {}),
    }),
    sp('  '),
    sp(right, { fg: s.mark === '✗' ? t.error : stopping ? t.warn : t.muted }),
  ]
}

/** The newest `n` lines of a process's tail, `back` lines up from the end (PgUp in the panel). */
export function outputLines(p: Process, n: number, back = 0): string[] {
  const lines = sanitize(p.output.tail).replace(/\n+$/, '').split('\n')
  if (n <= 0 || p.output.tail === '') return []
  const end = Math.max(Math.min(lines.length, n), lines.length - back)
  return lines.slice(Math.max(0, end - n), end)
}
