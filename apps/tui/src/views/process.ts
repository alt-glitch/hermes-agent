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

const LOST: Record<LostCause, string> = {
  backend_gone: 'its sandbox went away',
  owner_died: 'Hermes stopped while it ran',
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

function lastLines(tail: string, n: number): string[] {
  const lines = sanitize(tail).replace(/\n+$/, '').split('\n')
  return n <= 0 ? [] : lines.slice(-n)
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
  const running = all.filter(p => p.state.kind === 'running').length
  const failed = all.filter(p => p.state.kind === 'exited' && p.state.code !== 0).length
  const head: Line = [
    sp(' Processes', { fg: t.label, bold: true }),
    sp(`  ${running} running · ${all.length - running} finished${failed > 0 ? ` · ${failed} failed` : ''}`, {
      fg: t.muted,
    }),
  ]
  const keys = '↑↓ select · x stop · tab agents · esc close '
  const out: Line[] = [
    [
      ...head,
      sp(' '.repeat(Math.max(1, width - lineWidth(head) - textWidth(keys)))),
      sp(keys, { fg: t.muted, dim: true }),
    ],
    [sp('─'.repeat(width), { fg: t.border })],
  ]
  const listRows = Math.min(all.length, Math.max(3, Math.floor(height * 0.45)))
  const first = Math.max(0, selected - listRows + 1)
  all.slice(first, first + listRows).forEach((p, i) => {
    const s = processStatus(p.state, p.started_at, now, t)
    const on = first + i === selected
    const where = p.backend === 'local' || width < 88 ? '' : ' ' + sanitize(p.backend)
    const right = truncate(s.words + where, Math.max(8, width - 20))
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
  const p = all[selected]
  if (p === undefined) return out
  const size = `${p.output.seen} chars`
  const label = ` ${p.id} · ${truncate(sanitize(p.cwd), 40)} · ${size}${p.output.truncated || p.output.tail_cut > 0 ? ' (tail)' : ''} `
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
