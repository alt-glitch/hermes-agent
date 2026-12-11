/**
 * Delegated agents, drawn from the delegation tree (product.md §6): under the tool call that
 * delegated, a summary line and one line per child, depth-indented, with what each is doing now;
 * a child that delegated in turn shows its own children (the tree is a join on the child's
 * session). Settled children say how they ended; a failed one says why.
 */

import type { Usage } from '@hermes/wire'
import type { Line, Span, Style } from '../text/styled'
import { padEnd, textWidth, truncate } from '../text/width'
import { sanitize } from '../text/sanitize'
import type { Theme } from '../view/theme'
import { duration } from './process'
import type { Child, ChildState, Delegation } from './values'

const sp = (text: string, style: Style = {}): Span => ({ text, style })
const SPIN = ['◐', '◓', '◑', '◒']

export function childStatus(
  state: ChildState,
  now: number,
  t: Theme,
): { mark: string; style: Style; words: string; live: boolean } {
  switch (state.kind) {
    case 'queued':
      return { mark: '◌', style: { fg: t.muted }, words: 'queued', live: true }
    case 'running': {
      const doing =
        state.activity === null
          ? 'working'
          : state.activity === 'thinking'
            ? 'thinking'
            : `${state.activity.tool} ${state.activity.preview}`
      return {
        mark: SPIN[Math.floor(now * 4) % SPIN.length] ?? '◐',
        style: { fg: t.accent },
        words: `${doing} · ${duration(now - state.since)}`,
        live: true,
      }
    }
    case 'succeeded':
      return { mark: '✓', style: { fg: t.ok }, words: 'done', live: false }
    case 'failed':
      return { mark: '✗', style: { fg: t.error }, words: 'failed', live: false }
    case 'cancelled':
      return {
        mark: '■',
        style: { fg: t.warn },
        words:
          state.by === 'user' ? 'stopped by you' : state.by === 'model' ? 'stopped by its parent' : 'stopped',
        live: false,
      }
    case 'timed_out':
      return { mark: '⏱', style: { fg: t.warn }, words: 'timed out', live: false }
    case 'lost':
      return { mark: '?', style: { fg: t.muted }, words: 'lost', live: false }
    default: {
      const _exhaustive: never = state
      return _exhaustive
    }
  }
}

function tokens(u: Usage | null): string {
  if (u === null) return ''
  const n = u.input_tokens + u.output_tokens
  return n >= 1000 ? `${(n / 1000).toFixed(n >= 100_000 ? 0 : 1)}k tok` : `${n} tok`
}

/** "3 agents · 1 running · 1 done · 1 failed": the counts that are not zero, in a fixed order. */
export function summary(d: Delegation, now: number, t: Theme): string {
  const counts = new Map<string, number>()
  for (const c of d.children) {
    const w = childStatus(c.state, now, t)
    const key = c.state.kind === 'running' ? 'running' : w.words
    counts.set(key, (counts.get(key) ?? 0) + 1)
  }
  const order = [
    'running',
    'queued',
    'done',
    'failed',
    'stopped by you',
    'stopped by its parent',
    'stopped',
    'timed out',
    'lost',
  ]
  const parts = order.filter(k => (counts.get(k) ?? 0) > 0).map(k => `${counts.get(k)} ${k}`)
  const n = d.children.length
  return [`${n} agent${n === 1 ? '' : 's'}`, ...parts].join(' · ')
}

export interface TreeOptions {
  readonly now: number
  readonly theme: Theme
  readonly width: number
  /** The delegation a child's own session started, if any (the tree is a join). */
  readonly sub: (session: string) => Delegation | undefined
  /** Children shown per level before "… N more"; settled ones fold first. */
  readonly perLevel: number
  readonly depth: number
}

/** The tree under the delegating tool call. */
export function delegationRows(d: Delegation, o: TreeOptions): Line[] {
  const t = o.theme
  const out: Line[] = [
    [
      sp('    '),
      sp(d.mode === 'background' ? '◇ ' : '◆ ', { fg: t.accent }),
      sp(summary(d, o.now, t), { fg: t.muted }),
      ...(d.mode === 'background' ? [sp('  in the background', { fg: t.muted, dim: true })] : []),
    ],
  ]
  out.push(...level(d, '    ', 0, o))
  return out
}

function level(d: Delegation, indent: string, depth: number, o: TreeOptions): Line[] {
  const t = o.theme
  const live = d.children.filter(c => childStatus(c.state, o.now, t).live || c.state.kind === 'failed')
  const rest = d.children.filter(c => !live.includes(c))
  const shown = [...live, ...rest].slice(0, o.perLevel).toSorted((a, b) => a.index - b.index)
  const hidden = d.children.length - shown.length
  const out: Line[] = []
  shown.forEach((c, i) => {
    const last = i === shown.length - 1 && hidden === 0
    out.push(...childRows(c, indent, last, depth, o))
  })
  if (hidden > 0)
    out.push([
      sp(`${indent}└─ `, { fg: t.border }),
      sp(`… ${hidden} more settled`, { fg: t.muted, italic: true }),
    ])
  return out
}

function childRows(c: Child, indent: string, last: boolean, depth: number, o: TreeOptions): Line[] {
  const t = o.theme
  const s = childStatus(c.state, o.now, t)
  const branch = last ? '└─ ' : '├─ '
  const under = indent + (last ? '   ' : '│  ')
  const meta = [c.state.kind === 'queued' ? 'queued' : '', c.model, tokens(c.usage)]
    .filter(x => x !== '')
    .join(' · ')
  const goalRoom = Math.max(12, o.width - textWidth(indent) - 5 - textWidth(meta) - 2)
  const goal = padEnd(truncate(sanitize(c.goal).replace(/\s+/g, ' '), goalRoom), goalRoom)
  const out: Line[] = [
    [
      sp(indent + branch, { fg: t.border }),
      sp(`${s.mark} `, s.style),
      sp(goal, { fg: s.live && c.state.kind !== 'queued' ? t.label : t.muted }),
      sp('  '),
      sp(meta, { fg: t.muted, dim: true }),
    ],
  ]
  const detail = ((): { text: string; style: Style } | null => {
    switch (c.state.kind) {
      case 'running':
        return { text: s.words, style: { fg: t.text } }
      case 'succeeded': {
        const files = c.state.artifacts.length > 0 ? `  → ${c.state.artifacts.join(', ')}` : ''
        return { text: c.state.summary + files, style: { fg: t.muted, italic: true } }
      }
      case 'failed':
        return { text: c.state.error, style: { fg: t.error } }
      case 'cancelled':
      case 'timed_out':
      case 'lost':
        return { text: s.words, style: { fg: t.warn } }
      case 'queued':
        return null
      default: {
        const _exhaustive: never = c.state
        return _exhaustive
      }
    }
  })()
  if (detail !== null)
    out.push([
      sp(under + '  ', { fg: t.border }),
      sp(truncate(sanitize(detail.text).replace(/\s+/g, ' '), o.width - textWidth(under) - 3), detail.style),
    ])
  const sub = c.session === null ? undefined : o.sub(c.session)
  if (sub !== undefined && depth + 1 < o.depth) out.push(...level(sub, under, depth + 1, o))
  else if (c.children_count > 0)
    out.push([
      sp(under + '  ', { fg: t.border }),
      sp(`+ ${c.children_count} agent${c.children_count === 1 ? '' : 's'} of its own`, {
        fg: t.muted,
        dim: true,
      }),
    ])
  return out
}
