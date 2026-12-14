/**
 * A turn's end, drawn once as the last row of the turn in the transcript (designer SPEC §7.2): an answer muted
 * with its clock, calls and output; a stop, a cut or the budget in amber with what did it; a failure says so
 * (its error block is drawn with it). Only for turns this client saw run: a reopened conversation's turns end
 * without one, as main's REPL footer is only in the scrollback that printed it.
 */

import type { Event } from '@hermes/wire'
import type { Finished } from '../state/session'
import type { Line, Span, Style } from '../text/styled'
import type { Theme } from '../view/theme'
import { took } from './process'

const sp = (text: string, style: Style = {}): Span => ({ text, style })
const plural = (n: number, word: string): string => `${n} ${word}${n === 1 ? '' : 's'}`

/** Tokens as main's status line writes them: `15`, `10k`, `256k`, `1M`. */
export function compact(n: number): string {
  if (n >= 1_000_000) return `${Number((n / 1_000_000).toFixed(n >= 10_000_000 ? 0 : 1))}M`
  if (n >= 1000) return `${Math.round(n / 1000)}k`
  return String(n)
}

/** Output tokens in a turn's end line: `850`, `1.2k`, `12k`, `1.5M`. */
function outTokens(n: number): string {
  return n >= 1000 && n < 10_000 ? `${(n / 1000).toFixed(1)}k` : compact(n)
}

/**
 * The turn ended because the person stopped it: the server's cancel reason for a user stop is `interrupted`, or
 * no words at all when the stop came before the model was asked (while the message's context was read).
 */
export function byPerson(outcome: Finished['outcome'], error: string | null): boolean {
  return outcome === 'interrupted' && (error === null || error === 'interrupted')
}

/** The end row's words and marks, after the two-column gutter. */
export function ended(f: Finished, t: Theme): Line {
  // The clock a call's row uses: `0.4s` under 10 s (never `0s` or `0.0s`), then `12s`, `1m 15s`.
  const time = took(f.took)
  if (f.error === null && f.outcome === 'answered') {
    const parts = [
      time,
      ...(f.tools > 0 ? [plural(f.tools, 'tool')] : []),
      ...(f.output > 0 ? [`${outTokens(f.output)} out`] : []),
    ]
    return [sp('✓ ', { fg: t.ok }), sp(parts.join(' · '), { fg: t.muted })]
  }
  const amber = (words: string): Line => [sp('■ ', { fg: t.warn }), sp(`${words} · ${time}`, { fg: t.warn })]
  switch (f.outcome) {
    case 'interrupted': // stopped by something else (a shutdown, a loop): its words are the notice under it
      return amber(byPerson(f.outcome, f.error) ? 'stopped by you' : 'stopped')
    case 'lost':
      return amber('lost with the backend')
    case 'truncated':
      return amber('cut at the output limit')
    case 'budget':
      return amber(`stopped at the turn budget (${plural(f.tools, 'tool')})`)
    case 'answered':
    case 'failed':
      return [sp('✗ ', { fg: t.error }), sp(`failed · ${time}`, { fg: t.muted })]
    default: {
      const _exhaustive: never = f.outcome
      return _exhaustive
    }
  }
}

/** What the terminal's title and a desktop notification say when *e* happens in the conversation called *name*. */
export function signalOf(e: Event, name: string): { readonly title?: string; readonly notify?: string } {
  if (e.kind === 'turn.started') return { title: `⏳ ${name}` }
  if (e.kind === 'prompt.opened') return { title: `⚠ ${name}`, notify: 'Hermes is waiting for your answer' }
  if (e.kind !== 'turn.finished') return {}
  const notify = byPerson(e.outcome, e.error)
    ? 'Hermes stopped'
    : e.error === null && e.outcome === 'answered'
      ? 'Hermes finished'
      : 'Hermes stopped with an error'
  return { title: `✓ ${name}`, notify }
}
