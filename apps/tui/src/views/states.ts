/**
 * A tool call's mark in each of its states (product.md §4) and a failed turn's line by error kind
 * (§2): what went wrong in words, and the one thing to do about it.
 */

import type { Line, Span, Style } from '../text/styled'
import { truncate } from '../text/width'
import { sanitize } from '../text/sanitize'
import type { Theme } from '../view/theme'
import { duration } from './process'
import type { ToolCallState, TurnError } from './values'

const sp = (text: string, style: Style = {}): Span => ({ text, style })
const SPIN = ['◐', '◓', '◑', '◒']

export function toolMark(
  state: ToolCallState,
  now: number,
  t: Theme,
): { mark: string; style: Style; after: string } {
  switch (state.kind) {
    case 'pending':
      return { mark: '·', style: { fg: t.muted }, after: '' }
    case 'awaiting_approval':
      return { mark: '?', style: { fg: t.warn, bold: true }, after: 'waiting for your answer' }
    case 'running':
      return {
        mark: SPIN[Math.floor(now * 4) % SPIN.length] ?? '◐',
        style: { fg: t.accent },
        after: duration(now - state.since),
      }
    case 'succeeded':
      return { mark: '●', style: { fg: t.ok }, after: state.duration_s < 1 ? '' : duration(state.duration_s) }
    case 'failed':
      return { mark: '✗', style: { fg: t.error }, after: state.error }
    case 'denied':
      return {
        mark: '⊘',
        style: { fg: t.warn },
        after: state.by === 'user' ? 'denied by you' : 'denied by policy',
      }
    case 'interrupted':
      return { mark: '■', style: { fg: t.muted }, after: 'interrupted' }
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
  state: ToolCallState,
  now: number,
  t: Theme,
  width: number,
): Line {
  const m = toolMark(state, now, t)
  const failed = state.kind === 'failed'
  const room = Math.max(
    8,
    width - 6 - name.length - (failed ? Math.min(40, m.after.length + 2) : m.after.length + 2),
  )
  return [
    sp('  '),
    sp(`${m.mark} `, m.style),
    sp(name, { fg: state.kind === 'interrupted' || state.kind === 'denied' ? t.muted : t.text, bold: true }),
    sp(` ${truncate(sanitize(preview), room)}`, { fg: t.muted, strike: state.kind === 'denied' }),
    sp(m.after === '' ? '' : `  ${truncate(m.after, 40)}`, {
      fg: failed ? t.error : state.kind === 'awaiting_approval' ? t.warn : t.muted,
    }),
  ]
}

const ACTION: Record<TurnError['kind'], (e: TurnError) => string> = {
  auth: e => `sign in again: hermes auth add ${e.provider}`,
  auth_permanent: e => `the key for ${e.provider} was refused: hermes auth`,
  billing: e => `${e.provider} needs credit: /billing`,
  rate_limit: e =>
    e.retry_after === null
      ? 'try again shortly, or /model'
      : `retrying in ${Math.ceil(e.retry_after)}s · esc to stop`,
  overloaded: () => 'the provider is overloaded: retry, or /model to switch',
  timeout: () => 'no answer in time: retry with Up then Enter',
  context_overflow: () => 'the conversation is too long: /compress, or /new',
  model_not_found: () => 'that model is not offered: /model to pick another',
  other: () => '',
}

const TITLE: Record<TurnError['kind'], string> = {
  auth: 'Not signed in',
  auth_permanent: 'Key refused',
  billing: 'Out of credit',
  rate_limit: 'Rate limited',
  overloaded: 'Provider overloaded',
  timeout: 'Timed out',
  context_overflow: 'Context full',
  model_not_found: 'Model not found',
  other: 'The turn failed',
}

/** A failed turn: what happened (by kind, with the provider's words dimmed) and what to do. */
export function turnErrorRows(e: TurnError, t: Theme, width: number): Line[] {
  const waiting = e.kind === 'rate_limit' && e.retry_after !== null
  const mark = waiting ? '⏱' : '✗'
  const action = ACTION[e.kind](e)
  const out: Line[] = [
    [
      sp('  '),
      sp(`${mark} `, { fg: waiting ? t.warn : t.error }),
      sp(TITLE[e.kind], { fg: waiting ? t.warn : t.error, bold: true }),
      sp(` · ${e.provider}`, { fg: t.muted }),
      ...(action === ''
        ? []
        : [sp('  →  ', { fg: t.muted }), sp(truncate(action, width - 30), { fg: t.text })]),
    ],
  ]
  const words = sanitize(e.message).replace(/\s+/g, ' ')
  if (words !== '') out.push([sp('    '), sp(truncate(words, width - 6), { fg: t.muted, dim: true })])
  return out
}
