/**
 * Delegated agents, drawn from the delegation tree's wire value (product.md §6): under the tool call
 * that delegated, a summary line and one line per child with what each is doing now, its model, how
 * many tools it has run and for how long; a settled child says how it ended, a failed one why.
 * Folded (the default once a call has more children than fit), live and failed children stay and
 * the rest collapse into "… N more settled". A child's own transcript opens from the agents panel.
 */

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
    case 'running':
      return {
        mark: SPIN[Math.floor(now * 4) % SPIN.length] ?? '◐',
        style: { fg: t.accent },
        words: `${state.activity === null ? 'thinking' : `running ${state.activity}`} · ${duration(now - state.since)}`,
        live: true,
      }
    case 'succeeded':
      return { mark: '✓', style: { fg: t.ok }, words: `done in ${duration(state.duration_s)}`, live: false }
    case 'failed':
      return { mark: '✗', style: { fg: t.error }, words: `failed after ${duration(state.duration_s)}`, live: false }
    case 'interrupted':
      return { mark: '■', style: { fg: t.warn }, words: `interrupted after ${duration(state.duration_s)}`, live: false }
    case 'timed_out':
      return { mark: '⏱', style: { fg: t.warn }, words: `timed out after ${duration(state.duration_s)}`, live: false }
    default: {
      const _exhaustive: never = state
      return _exhaustive
    }
  }
}

const ORDER = ['running', 'queued', 'succeeded', 'failed', 'interrupted', 'timed_out'] as const
const WORD: Record<(typeof ORDER)[number], string> = {
  running: 'running',
  queued: 'queued',
  succeeded: 'done',
  failed: 'failed',
  interrupted: 'interrupted',
  timed_out: 'timed out',
}

/** "3 agents · 1 running · 1 done · 1 failed": the counts that are not zero, in a fixed order. */
export function summary(d: Delegation): string {
  const counts = new Map<string, number>()
  for (const c of d.children) counts.set(c.state.kind, (counts.get(c.state.kind) ?? 0) + 1)
  const parts = ORDER.filter(k => (counts.get(k) ?? 0) > 0).map(k => `${counts.get(k)} ${WORD[k]}`)
  const n = d.children.length
  return [`${n} agent${n === 1 ? '' : 's'}`, ...parts].join(' · ')
}

export interface TreeOptions {
  readonly now: number
  readonly theme: Theme
  readonly width: number
  /** Children shown before "… N more settled"; settled ones that did not fail fold first. */
  readonly perLevel: number
  /** The child under the cursor (the agents panel), if any. */
  readonly selected?: number
  /** Indent of the tree (under a tool call: four columns). */
  readonly indent?: string
}

/** The tree under the delegating tool call (or a delegation in the agents panel). */
export function delegationRows(d: Delegation, o: TreeOptions): Line[] {
  const t = o.theme
  const indent = o.indent ?? '    '
  const out: Line[] = [
    [
      sp(indent),
      sp(d.mode === 'background' ? '◇ ' : '◆ ', { fg: t.accent }),
      sp(summary(d), { fg: t.muted }),
      ...(d.mode === 'background' ? [sp('  in the background', { fg: t.muted, dim: true })] : []),
    ],
  ]
  const keep = (c: Child): boolean => childStatus(c.state, o.now, t).live || c.state.kind !== 'succeeded'
  const kept = d.children.filter(keep)
  const rest = d.children.filter(c => !keep(c))
  const shown = [...kept, ...rest].slice(0, Math.max(o.perLevel, kept.length)).toSorted((a, b) => a.index - b.index)
  const hidden = d.children.length - shown.length
  shown.forEach((c, i) => {
    const last = i === shown.length - 1 && hidden === 0
    out.push(...childRows(c, indent, last, o))
  })
  if (hidden > 0)
    out.push([sp(`${indent}└─ `, { fg: t.border }), sp(`… ${hidden} more settled`, { fg: t.muted, italic: true })])
  return out
}

function childRows(c: Child, indent: string, last: boolean, o: TreeOptions): Line[] {
  const t = o.theme
  const s = childStatus(c.state, o.now, t)
  const branch = last ? '└─ ' : '├─ '
  const under = indent + (last ? '   ' : '│  ')
  const tools = c.state.kind === 'running' ? c.state.tools : 0
  const meta = [c.model ?? '', tools > 0 ? `${tools} tool${tools === 1 ? '' : 's'}` : '']
    .filter(x => x !== '')
    .join(' · ')
  const goalRoom = Math.max(12, o.width - textWidth(indent) - 5 - textWidth(meta) - 2)
  const goal = padEnd(truncate(sanitize(c.goal).replace(/\s+/g, ' '), goalRoom), goalRoom)
  const on = o.selected === c.index
  const out: Line[] = [
    [
      sp(indent + branch, { fg: t.border }),
      sp(`${s.mark} `, s.style),
      sp(goal, on ? { fg: t.label, bold: true, inverse: true } : { fg: s.live && c.state.kind !== 'queued' ? t.label : t.muted }),
      sp('  '),
      sp(meta, { fg: t.muted, dim: true }),
    ],
  ]
  const detail = ((): { text: string; style: Style } | null => {
    switch (c.state.kind) {
      case 'running':
        return { text: s.words, style: { fg: t.text } }
      case 'succeeded':
        return { text: `${s.words} · ${c.state.summary}`, style: { fg: t.muted, italic: true } }
      case 'failed':
        return { text: `${s.words} · ${c.state.error}`, style: { fg: t.error } }
      case 'timed_out':
        return { text: `${s.words} · ${c.state.error}`, style: { fg: t.warn } }
      case 'interrupted':
        return {
          text: c.state.summary === null || c.state.summary === '' ? s.words : `${s.words} · ${c.state.summary}`,
          style: { fg: t.warn },
        }
      case 'queued':
        return { text: 'queued: waits for a free slot', style: { fg: t.muted, dim: true } }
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
  return out
}

/** The agents panel: every delegation of the conversation, newest first; Enter opens a child's transcript. */
export function agentsPanel(
  all: readonly Delegation[],
  selected: { readonly delegation: string; readonly child: number } | null,
  now: number,
  t: Theme,
  width: number,
  height: number,
): Line[] {
  const live = all.reduce((n, d) => n + d.children.filter(c => childStatus(c.state, now, t).live).length, 0)
  const total = all.reduce((n, d) => n + d.children.length, 0)
  const head: Line = [
    sp(' Agents', { fg: t.label, bold: true }),
    sp(`  ${live} working · ${total - live} settled`, { fg: t.muted }),
  ]
  const keys = '↑↓ select · enter open transcript · esc close '
  const out: Line[] = [
    [
      ...head,
      sp(' '.repeat(Math.max(1, width - lineWidth(head) - textWidth(keys)))),
      sp(keys, { fg: t.muted, dim: true }),
    ],
    [sp('─'.repeat(width), { fg: t.border })],
  ]
  if (all.length === 0) {
    out.push([sp('   Nothing delegated in this conversation yet.', { fg: t.muted })])
    return out
  }
  for (const d of all.toSorted((a, b) => b.started_at - a.started_at))
    out.push(
      ...delegationRows(d, {
        now,
        theme: t,
        width,
        perLevel: 1_000,
        indent: ' ',
        ...(selected?.delegation === d.id ? { selected: selected.child } : {}),
      }),
      [],
    )
  return out.slice(0, height)
}

function lineWidth(line: Line): number {
  return line.reduce((n, s) => n + textWidth(s.text), 0)
}
