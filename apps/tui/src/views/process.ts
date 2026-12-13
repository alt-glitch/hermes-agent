/**
 * A background process, drawn from its wire value in every state (product.md §5 and §Surfaces): rows
 * under the tool call that started it, and the processes panel (`/ps`, Ctrl+T) that lists every
 * process of the session with the selected one's output below. Functions of their arguments only.
 */

import type { Line, Span, Style } from '../text/styled'
import { padEnd, textWidth, truncate } from '../text/width'
import { sanitize } from '../text/sanitize'
import type { Theme } from '../view/theme'
import type { LostCause, Process, ProcessState, StopSource } from './values'

const sp = (text: string, style: Style = {}): Span => ({ text, style })
const SPIN = ['◐', '◓', '◑', '◒']

export function duration(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds))
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m}m ${String(s % 60).padStart(2, '0')}s`
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m`
}

/** POSIX signal numbers a background process ends by, as people name them. */
const SIGNALS: Readonly<Record<number, string>> = {
  1: 'SIGHUP',
  2: 'SIGINT',
  3: 'SIGQUIT',
  6: 'SIGABRT',
  9: 'SIGKILL',
  11: 'SIGSEGV',
  13: 'SIGPIPE',
  14: 'SIGALRM',
  15: 'SIGTERM',
}
export const signalName = (n: number): string => SIGNALS[n] ?? `signal ${n}`

const LOST: Record<LostCause, string> = {
  backend_gone: 'its sandbox went away',
  owner_died: 'Hermes stopped while it ran',
}

const STOPPED: Record<StopSource, string> = {
  user: 'stopped by you',
  model: 'stopped by Hermes',
  session_close: 'stopped when the session closed',
  shutdown: 'stopped at shutdown',
}

/** The state as a mark, its colour, and the words after the command. */
export function processStatus(
  state: ProcessState,
  started: number,
  now: number,
  t: Theme,
): { mark: string; style: Style; words: string; settled: boolean; failed: boolean } {
  switch (state.kind) {
    case 'running':
      return {
        mark: SPIN[Math.floor(now * 4) % SPIN.length] ?? '◐',
        style: { fg: t.accent },
        words: duration(now - state.since),
        settled: false,
        failed: false,
      }
    case 'exited':
      return state.code === 0
        ? { mark: '✓', style: { fg: t.ok }, words: duration(state.at - started), settled: true, failed: false }
        : {
            mark: '✗',
            style: { fg: t.error },
            words: `exit ${state.code} · ${duration(state.at - started)}`,
            settled: true,
            failed: true,
          }
    case 'signalled': {
      const sig = signalName(state.signal)
      const words =
        state.stopped_by === null
          ? `killed (${sig}) · ${duration(state.at - started)}`
          : `${STOPPED[state.stopped_by]} · ${sig} · ${duration(state.at - started)}`
      return { mark: '■', style: { fg: t.warn }, words, settled: true, failed: false }
    }
    case 'lost':
      return { mark: '?', style: { fg: t.muted }, words: `lost: ${LOST[state.cause]}`, settled: true, failed: false }
    default: {
      const _exhaustive: never = state
      return _exhaustive
    }
  }
}

function lastLines(tail: string, n: number): string[] {
  const lines = sanitize(tail).replace(/\n+$/, '').split('\n')
  return n <= 0 || tail === '' ? [] : lines.slice(-n)
}

/** What the model knows of it: it took the result itself, or it watches for patterns. */
function knows(p: Process, settled: boolean): string {
  const parts: string[] = []
  if (settled && p.output.read) parts.push('Hermes read it')
  if (p.watch.hits > 0) parts.push(`${p.watch.hits} watch match${p.watch.hits === 1 ? '' : 'es'}`)
  if (p.watch.off !== null) parts.push(`watch off: ${p.watch.off}`)
  return parts.join(' · ')
}

/**
 * The process's rows in the transcript, under its tool call: its state on one line; while it runs,
 * its newest output line; when it failed, the last three.
 */
export function processRows(p: Process, now: number, t: Theme, width: number): Line[] {
  const s = processStatus(p.state, p.started_at, now, t)
  const badge = p.backend === 'local' ? '' : ` · ${p.backend}`
  const extra = knows(p, s.settled)
  const head: Line = [
    sp('    ⎿ ', { fg: t.border }),
    sp(`${s.mark} `, s.style),
    sp(p.state.kind === 'running' ? 'running in the background · ' : '', { fg: t.text }),
    sp(s.words, { fg: s.failed ? t.error : s.settled ? t.muted : t.text }),
    ...(badge === '' ? [] : [sp(badge, { fg: t.accent })]),
    ...(extra === '' ? [] : [sp(` · ${extra}`, { fg: t.muted, dim: true })]),
  ]
  const out: Line[] = [head]
  const show = p.state.kind === 'running' ? 1 : s.failed ? 3 : 0
  for (const l of lastLines(p.output.tail, show))
    out.push([sp('      │ ', { fg: t.border }), sp(truncate(l, width - 9), { fg: t.muted })])
  return out
}

/** One process as a single line (the panel's list, a gallery of states). */
export function processLine(p: Process, now: number, t: Theme, width: number, selected = false): Line {
  const s = processStatus(p.state, p.started_at, now, t)
  const where = p.backend === 'local' ? '' : p.backend
  const words = truncate(s.words, 38)
  const extra = s.settled && p.output.read ? ' ◉' : ''
  const right = `${padEnd(words + extra, 40)} ${padEnd(where, 7)}`
  const room = Math.max(10, width - 6 - textWidth(right))
  return [
    sp(selected ? ' ▸ ' : '   ', { fg: t.accent }),
    sp(`${s.mark} `, s.style),
    sp(
      padEnd(truncate(sanitize(p.command).replace(/\s+/g, ' '), room - 1), room),
      selected ? { fg: t.label, bold: true } : { fg: s.settled && !s.failed ? t.muted : t.text },
    ),
    sp(right, { fg: s.failed ? t.error : t.muted }),
  ]
}

/** Live ones first (newest first), then settled ones (newest first): the panel's order. */
export function panelOrder(all: readonly Process[]): Process[] {
  const newest = (a: Process, b: Process): number => b.started_at - a.started_at
  return [
    ...all.filter(p => p.state.kind === 'running').toSorted(newest),
    ...all.filter(p => p.state.kind !== 'running').toSorted(newest),
  ]
}

function chars(n: number): string {
  return n >= 1_000_000
    ? `${(n / 1_000_000).toFixed(1)}M chars`
    : n >= 1000
      ? `${(n / 1000).toFixed(1)}k chars`
      : `${n} chars`
}

/**
 * The processes panel: every process of the session, running ones on top; the selected one's output
 * tail below a rule. Following, the output takes the panel and the list folds to the selected row.
 * `height` is the rows the panel may use.
 */
export function processPanel(
  all: readonly Process[],
  selected: number,
  now: number,
  t: Theme,
  width: number,
  height: number,
  following = false,
): Line[] {
  const order = panelOrder(all)
  const running = order.filter(p => p.state.kind === 'running').length
  const failed = all.filter(p => processStatus(p.state, p.started_at, now, t).failed).length
  const head: Line = [
    sp(' Processes', { fg: t.label, bold: true }),
    sp(`  ${running} running · ${all.length - running} finished${failed > 0 ? ` · ${failed} failed` : ''}`, {
      fg: t.muted,
    }),
  ]
  const keys = following
    ? 'enter list · s stop · esc close '
    : '↑↓ select · enter follow · s stop · esc close '
  const out: Line[] = [
    [
      ...head,
      sp(' '.repeat(Math.max(1, width - lineWidth(head) - textWidth(keys)))),
      sp(keys, { fg: t.muted, dim: true }),
    ],
    [sp('─'.repeat(width), { fg: t.border })],
  ]
  if (order.length === 0) {
    out.push([sp('   No background processes in this conversation yet.', { fg: t.muted })])
    return out
  }
  const listRows = following ? 1 : Math.min(order.length, Math.max(3, Math.floor(height * 0.45)))
  const first = following ? selected : Math.max(0, Math.min(selected - listRows + 1, order.length - listRows))
  order.slice(first, first + listRows).forEach((p, i) => out.push(processLine(p, now, t, width, first + i === selected)))
  const p = order[selected]
  if (p === undefined) return out
  const cut = p.output.truncated ? ' · oldest output dropped' : ''
  const read = p.output.read ? ' · Hermes read it' : ''
  const label = ` ${p.id} · ${truncate(p.cwd, 40)} · ${chars(p.output.seen)}${cut}${read} `
  out.push(
    [],
    [
      sp(following ? '─── following' : '─── output', { fg: t.border }),
      sp(label, { fg: t.muted }),
      sp('─'.repeat(Math.max(0, width - 13 - textWidth(label))), { fg: t.border }),
    ],
  )
  const room = Math.max(1, height - out.length)
  const lines = lastLines(p.output.tail, room)
  if (lines.length === 0) out.push([sp('   (no output yet)', { fg: t.muted, italic: true })])
  for (const l of lines) out.push([sp('   '), sp(truncate(l, width - 4), { fg: t.text })])
  return out
}

function lineWidth(line: Line): number {
  return line.reduce((n, s) => n + textWidth(s.text), 0)
}
