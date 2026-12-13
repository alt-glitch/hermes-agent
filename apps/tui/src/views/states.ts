/**
 * A tool call's mark in each of its states (product.md §4: running, waiting on your answer, and the
 * five ends the wire names) with how long it ran, and how a turn ended (§2: the wire's outcome, its
 * error's words, and how long it took).
 */

import type { Line, Span, Style } from '../text/styled'
import { truncate } from '../text/width'
import { sanitize } from '../text/sanitize'
import type { Theme } from '../view/theme'
import { duration } from './process'
import type { CallView, TurnOutcome } from './values'

const sp = (text: string, style: Style = {}): Span => ({ text, style })
const SPIN = ['◐', '◓', '◑', '◒']

/** Seconds as a tool call's time: tenths under ten seconds, whole seconds and minutes above. */
export function took(seconds: number): string {
  return seconds < 10 ? `${seconds.toFixed(1)}s` : duration(seconds)
}

export function toolMark(
  state: CallView,
  now: number,
  t: Theme,
): { mark: string; style: Style; after: string; quiet: boolean } {
  switch (state.kind) {
    case 'running':
      return {
        mark: SPIN[Math.floor(now * 4) % SPIN.length] ?? '◐',
        style: { fg: t.accent },
        after: state.seconds === null ? '' : took(state.seconds),
        quiet: false,
      }
    case 'waiting':
      return { mark: '?', style: { fg: t.warn, bold: true }, after: 'waiting for your answer', quiet: false }
    case 'ended': {
      const time = state.seconds === null ? '' : took(state.seconds)
      const join = (words: string): string => (time === '' ? words : `${words} · ${time}`)
      switch (state.end) {
        case 'succeeded':
          return { mark: '●', style: { fg: t.ok }, after: time, quiet: false }
        case 'failed':
          return { mark: '✗', style: { fg: t.error }, after: join('failed'), quiet: false }
        case 'refused':
          return { mark: '⊘', style: { fg: t.warn }, after: 'refused', quiet: true }
        case 'not_run':
          return { mark: '·', style: { fg: t.muted }, after: 'not run: the turn stopped first', quiet: true }
        case 'interrupted':
          return { mark: '■', style: { fg: t.muted }, after: join('interrupted'), quiet: true }
        default: {
          const _exhaustive: never = state.end
          return _exhaustive
        }
      }
    }
    default: {
      const _exhaustive: never = state
      return _exhaustive
    }
  }
}

/** One tool call as a line: mark, name, what it does, and how it ended. */
export function toolLine(
  name: string,
  preview: string,
  state: CallView,
  now: number,
  t: Theme,
  width: number,
): Line {
  const m = toolMark(state, now, t)
  const failed = state.kind === 'ended' && state.end === 'failed'
  const after = m.after === '' ? '' : `  ${truncate(m.after, 40)}`
  const room = Math.max(8, width - 5 - name.length - after.length)
  return [
    sp('  '),
    sp(`${m.mark} `, m.style),
    sp(name, { fg: m.quiet ? t.muted : t.text, bold: true }),
    sp(` ${truncate(sanitize(preview).replace(/\s+/g, ' '), room)}`, {
      fg: t.muted,
      strike: state.kind === 'ended' && state.end === 'refused',
    }),
    sp(after, { fg: failed ? t.error : state.kind === 'waiting' ? t.warn : t.muted }),
  ]
}

/** How the last turn ended, as the wire says it: outcome, how long it took, the error's own words. */
export interface TurnEnd {
  readonly outcome: TurnOutcome
  readonly error: string | null
  readonly seconds: number
  /** Tool calls the turn made. */
  readonly tools: number
}

const ENDED: Record<TurnOutcome, { mark: string; words: string; tone: 'ok' | 'warn' | 'error' }> = {
  answered: { mark: '✓', words: 'answered', tone: 'ok' },
  interrupted: { mark: '■', words: 'interrupted', tone: 'warn' },
  failed: { mark: '✗', words: 'failed', tone: 'error' },
  budget: { mark: '⏸', words: 'stopped at the turn budget', tone: 'warn' },
  truncated: { mark: '✂', words: 'the reply hit the output limit', tone: 'warn' },
}

/** One line, plus the error's words when it failed. */
export function turnEndRows(e: TurnEnd, t: Theme, width: number): Line[] {
  const k = ENDED[e.outcome]
  const fg = k.tone === 'ok' ? t.ok : k.tone === 'warn' ? t.warn : t.error
  const facts = [took(e.seconds), e.tools > 0 ? `${e.tools} tool call${e.tools === 1 ? '' : 's'}` : '']
    .filter(x => x !== '')
    .join(' · ')
  const out: Line[] = [[sp(`${k.mark} `, { fg }), sp(k.words, { fg: e.outcome === 'answered' ? t.muted : fg }), sp(` · ${facts}`, { fg: t.muted })]]
  const words = e.error === null ? '' : sanitize(e.error).replace(/\s+/g, ' ')
  if (words !== '') out.push([sp('  '), sp(truncate(words, width - 4), { fg: t.muted, dim: true })])
  return out
}
