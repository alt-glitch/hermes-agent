/**
 * A background process, drawn from its value in every state (product.md §5 and §Surfaces): one row
 * under the tool call that started it, and the processes panel (`/ps`, Ctrl+B) that lists every
 * process of the session with the selected one's output below. Functions of their arguments only.
 */

import type { Line, Span, Style } from '../text/styled'
import { padEnd, textWidth, truncate } from '../text/width'
import { sanitize } from '../text/sanitize'
import type { Theme } from '../view/theme'
import type { Process, ProcessState, WatchMatch } from './values'

const sp = (text: string, style: Style = {}): Span => ({ text, style })
const SPIN = ['◐', '◓', '◑', '◒']

export function duration(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds))
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m}m ${String(s % 60).padStart(2, '0')}s`
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m`
}

function limit(seconds: number): string {
  return seconds % 3600 === 0 ? `${seconds / 3600}h` : seconds % 60 === 0 ? `${seconds / 60}m` : `${seconds}s`
}

const LOST: Record<'backend_gone' | 'owner_died' | 'unknown', string> = {
  backend_gone: 'its sandbox went away',
  owner_died: 'Hermes stopped while it ran',
  unknown: 'no longer found',
}

/** The state as a mark, its colour, and the words after the command. */
export function processStatus(
  state: ProcessState,
  started: number,
  now: number,
  t: Theme,
): { mark: string; style: Style; words: string; settled: boolean } {
  switch (state.kind) {
    case 'starting':
      return { mark: '⋯', style: { fg: t.muted }, words: 'starting', settled: false }
    case 'running':
      return {
        mark: SPIN[Math.floor(now * 4) % SPIN.length] ?? '◐',
        style: { fg: t.accent },
        words: duration(now - state.since),
        settled: false,
      }
    case 'start_failed':
      return { mark: '✗', style: { fg: t.error }, words: `could not start: ${state.error}`, settled: true }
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
                : `killed (${state.signal})`
      const sig = state.stopped_by === null ? '' : ` · ${state.signal}`
      return {
        mark: '■',
        style: { fg: t.warn },
        words: `${who}${sig} · ${duration(state.at - started)}`,
        settled: true,
      }
    }
    case 'timed_out':
      return {
        mark: '⏱',
        style: { fg: t.warn },
        words: `timed out after ${limit(state.limit_s)}`,
        settled: true,
      }
    case 'lost':
      return { mark: '?', style: { fg: t.muted }, words: `lost: ${LOST[state.cause]}`, settled: true }
    default: {
      const _exhaustive: never = state
      return _exhaustive
    }
  }
}

function lastLines(tail: string, n: number): string[] {
  const lines = sanitize(tail).replace(/\n+$/, '').split('\n')
  return n <= 0 ? [] : lines.slice(-n)
}

/**
 * The process's rows in the transcript, under its tool call: the command and its state on one line;
 * while it runs, its newest output line; when it failed, the last three; a watch match as a notice.
 */
export function processRows(
  p: Process,
  now: number,
  t: Theme,
  width: number,
  match: WatchMatch | null = null,
  under = false,
): Line[] {
  const s = processStatus(p.state, p.started_at, now, t)
  const badge = p.backend === 'local' ? '' : ` · ${p.backend}`
  const words: Span[] = [
    sp(s.words, { fg: s.mark === '✗' ? t.error : s.settled ? t.muted : t.text }),
    ...(badge === '' ? [] : [sp(badge, { fg: t.accent })]),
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
  const show = p.state.kind === 'running' ? 1 : failed || p.state.kind === 'timed_out' ? 3 : 0
  for (const l of lastLines(p.output.tail, show))
    out.push([sp('      │ ', { fg: t.border }), sp(truncate(l, width - 9), { fg: t.muted })])
  if (match !== null)
    out.push([
      sp('      ◆ ', { fg: t.accent }),
      sp(`matched ${match.pattern}: `, { fg: t.muted }),
      sp(truncate(sanitize(match.line).trim(), Math.max(0, width - 20 - textWidth(match.pattern))), {
        fg: t.text,
      }),
    ])
  return out
}

/**
 * The processes panel: every process of the session, newest first, running ones on top; the
 * selected one's output tail below a rule. `height` is the rows the panel may use.
 */
export function processPanel(
  all: readonly Process[],
  selected: number,
  now: number,
  t: Theme,
  width: number,
  height: number,
): Line[] {
  const live = all.filter(p => !processStatus(p.state, p.started_at, now, t).settled)
  const order = [...live, ...all.filter(p => !live.includes(p))]
  const running = live.length
  const failed = all.filter(p => p.state.kind === 'exited' && p.state.code !== 0).length
  const head: Line = [
    sp(' Processes', { fg: t.label, bold: true }),
    sp(`  ${running} running · ${all.length - running} finished${failed > 0 ? ` · ${failed} failed` : ''}`, {
      fg: t.muted,
    }),
  ]
  const keys = '↑↓ select · enter follow · k stop · esc close '
  const out: Line[] = [
    [
      ...head,
      sp(' '.repeat(Math.max(1, width - lineWidth(head) - textWidth(keys)))),
      sp(keys, { fg: t.muted, dim: true }),
    ],
    [sp('─'.repeat(width), { fg: t.border })],
  ]
  const listRows = Math.min(order.length, Math.max(3, Math.floor(height * 0.45)))
  order.slice(0, listRows).forEach((p, i) => {
    const s = processStatus(p.state, p.started_at, now, t)
    const on = i === selected
    const where = p.backend === 'local' ? '' : p.backend
    const right = `${padEnd(truncate(s.words, 36), 36)} ${padEnd(where, 7)}`
    const room = Math.max(10, width - 6 - textWidth(right))
    out.push([
      sp(on ? ' ▸ ' : '   ', { fg: t.accent }),
      sp(`${s.mark} `, s.style),
      sp(
        padEnd(truncate(sanitize(p.command).replace(/\s+/g, ' '), room - 1), room),
        on ? { fg: t.label, bold: true } : { fg: t.text },
      ),
      sp(right, { fg: s.mark === '✗' ? t.error : t.muted }),
    ])
  })
  const p = order[selected]
  if (p === undefined) return out
  const size =
    p.output.bytes_total >= 1024
      ? `${(p.output.bytes_total / 1024).toFixed(1)} KB`
      : `${p.output.bytes_total} B`
  const label = ` ${p.id} · ${truncate(p.cwd, 40)} · ${size}${p.output.truncated ? ' (tail)' : ''} `
  out.push(
    [],
    [
      sp('─── output', { fg: t.border }),
      sp(label, { fg: t.muted }),
      sp('─'.repeat(Math.max(0, width - 10 - textWidth(label))), { fg: t.border }),
    ],
  )
  const room = Math.max(1, height - out.length)
  for (const l of lastLines(p.output.tail, room))
    out.push([sp('   '), sp(truncate(l, width - 4), { fg: t.text })])
  return out
}

function lineWidth(line: Line): number {
  return line.reduce((n, s) => n + textWidth(s.text), 0)
}
