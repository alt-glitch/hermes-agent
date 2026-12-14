/**
 * Delegated agents, drawn from the delegation tree (product.md §6): under the tool call that
 * delegated, a summary line and one line per child, depth-indented, with what each is doing now;
 * a child that delegated in turn shows its own children (the tree is a join on the child's
 * session). Settled children say how they ended; a failed one says why.
 */

import type { Child, ChildState, Delegation, StopBy } from '@hermes/wire'
import type { Line, Span, Style } from '../text/styled'
import { padEnd, textWidth, truncate } from '../text/width'
import { sanitize } from '../text/sanitize'
import type { Theme } from '../view/theme'
import { duration, took } from './process'

const sp = (text: string, style: Style = {}): Span => ({ text, style })
const SPIN = ['◐', '◓', '◑', '◒']

/** Who stopped a child (`ChildInterrupted.by`, core R3); a value that cannot say says `stopped` (SPEC §0.3). */
export function stoppedBy(by: StopBy | null): string {
  switch (by) {
    case 'user':
      return 'stopped by you'
    case 'parent':
      return 'stopped by its parent'
    case 'session_close':
      return 'stopped: chat closed'
    case null:
      return 'stopped'
    default: {
      const _exhaustive: never = by
      return _exhaustive
    }
  }
}

export function childStatus(
  state: ChildState,
  now: number,
  t: Theme,
): { mark: string; style: Style; words: string; live: boolean } {
  switch (state.kind) {
    case 'queued':
      return { mark: '◌', style: { fg: t.muted }, words: 'queued', live: true }
    case 'running': {
      const doing = state.activity ?? 'working'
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
    case 'interrupted':
      return { mark: '■', style: { fg: t.warn }, words: stoppedBy(state.by), live: false }
    case 'timed_out':
      return { mark: '⏱', style: { fg: t.warn }, words: 'timed out', live: false }
    default: {
      const _exhaustive: never = state
      return _exhaustive
    }
  }
}

/** "3 agents · 1 running · 1 done · 1 failed": the counts that are not zero, in a fixed order. */
export function summary(d: Delegation): string {
  const counts = new Map<string, number>()
  for (const c of d.children) {
    const key = c.state.kind
    counts.set(key, (counts.get(key) ?? 0) + 1)
  }
  const labels: Record<ChildState['kind'], string> = {
    running: 'running',
    queued: 'queued',
    succeeded: 'done',
    failed: 'failed',
    interrupted: 'interrupted',
    timed_out: 'timed out',
  }
  const parts = Object.entries(labels).flatMap(([status, label]) => {
    const count = counts.get(status)
    return count ? [`${count} ${label}`] : []
  })
  const n = d.children.length
  return [`${n} agent${n === 1 ? '' : 's'}`, ...parts].join(' · ')
}

export interface ChildOptions {
  readonly now: number
  readonly theme: Theme
  readonly width: number
  /** The panel's cursor: this child gets the `▸` column (the panel draws every row with that column). */
  readonly selected?: Child | undefined
  /** The conversation's model: a child's model is shown only when it differs. */
  readonly model?: string | null
  /** Children a stop was asked for that still run: `■ stopping…` until the value says how they ended. */
  readonly stopping?: ReadonlySet<string>
}

/** A row's metadata sits within one reading span: at most 120 columns from the left edge. */
export const READING = 120

/**
 * A conversation's delegations as one tree: a child that delegated in turn has its own `Delegation` whose
 * `parent` is the child's session (every level reaches the watched conversation's stream), so the tree is a
 * join on that, and a tree is found under the `delegate_task` call that made it.
 */
export class Forest {
  private readonly byParent = new Map<string, Delegation[]>()
  private readonly byCall = new Map<string, Delegation>()
  /** The trees no known child made (the conversation's own calls), oldest first. */
  readonly roots: readonly Delegation[]

  constructor(readonly delegations: readonly Delegation[]) {
    const children = new Set<string>()
    for (const d of delegations) {
      this.byParent.set(d.parent, [...(this.byParent.get(d.parent) ?? []), d])
      if (d.call !== null) this.byCall.set(d.call, d)
      for (const c of d.children) if (c.session !== null) children.add(c.session)
    }
    this.roots = delegations.filter(d => !children.has(d.parent))
  }

  /** The delegations a child's session made, oldest first. */
  sub(session: string | null): readonly Delegation[] {
    return session === null ? [] : (this.byParent.get(session) ?? [])
  }

  /** The tree the `delegate_task` call made, if the value says so. */
  made(call: string): Delegation | undefined {
    return this.byCall.get(call)
  }

  /** Depth first: each tree's head, then its children, each followed by the trees that child made. */
  walk(): Walked[] {
    const out: Walked[] = []
    const visit = (d: Delegation, depth: number, indent: string, seen: ReadonlySet<string>) => {
      out.push({ kind: 'tree', tree: d, depth, indent })
      d.children.forEach((child, i) => {
        const last = i === d.children.length - 1
        out.push({ kind: 'child', tree: d, child, depth, indent, last })
        // A child's own delegations hang under it: the parent's rail runs on past them unless it was the last.
        for (const sub of this.sub(child.session))
          if (!seen.has(sub.id))
            visit(sub, depth + 1, indent + (last ? '   ' : '│  '), new Set([...seen, sub.id]))
      })
    }
    for (const root of this.roots) visit(root, 0, '', new Set([root.id]))
    return out
  }
}

/** A row of the walked forest; `indent` is the rails of the levels above it (`│  ` where a level goes on). */
export type Walked =
  | { readonly kind: 'tree'; readonly tree: Delegation; readonly depth: number; readonly indent: string }
  | {
      readonly kind: 'child'
      readonly tree: Delegation
      readonly child: Child
      readonly depth: number
      readonly indent: string
      readonly last: boolean
    }

export interface TreeOptions extends ChildOptions {
  /** The delegations a child's own session made (the tree is a join). */
  readonly sub: (session: string) => readonly Delegation[]
  /** Children shown per level before "… N more"; settled ones fold first. */
  readonly perLevel: number
  readonly depth: number
}

/** How a whole delegation stands, for the `delegate_task` row that heads its tree. */
export interface TreeHead {
  readonly mark: string
  readonly style: Style
  /** `5 agents · 2 running · 2 done · 1 failed` (`· all done` once every child succeeded). */
  readonly words: string
  /** The delegation's own clock: since it started while a child is live, else until the last child ended. */
  readonly seconds: number
  readonly live: boolean
  readonly allDone: boolean
}

export function treeHead(d: Delegation, now: number, t: Theme): TreeHead {
  const live = d.children.some(c => c.state.kind === 'running' || c.state.kind === 'queued')
  const allDone = d.children.length > 0 && d.children.every(c => c.state.kind === 'succeeded')
  const failed = d.children.some(c => c.state.kind === 'failed' || c.state.kind === 'timed_out')
  const ended = Math.max(d.started_at, ...d.children.map(c => ('at' in c.state ? c.state.at : d.started_at)))
  const n = d.children.length
  const words = allDone ? `${n} agent${n === 1 ? '' : 's'} · all done` : summary(d)
  return {
    mark: live ? (SPIN[Math.floor(now * 4) % SPIN.length] ?? '◐') : allDone ? '✓' : failed ? '✗' : '■',
    style: { fg: live ? t.accent : allDone ? t.ok : failed ? t.error : t.warn },
    words: words + (d.mode === 'background' ? ' · background' : ''),
    seconds: Math.max(0, (live ? now : ended) - d.started_at),
    live,
    allDone,
  }
}

/** The children under the `delegate_task` row, each level indented under the child that made it. */
export function treeRows(d: Delegation, o: TreeOptions): Line[] {
  return level(d, '    ', 0, o)
}

function level(d: Delegation, indent: string, depth: number, o: TreeOptions): Line[] {
  const t = o.theme
  // Only children that succeeded fold (into one `… N more done` row): live, failed and stopped ones always show.
  const always = d.children.filter(c => c.state.kind !== 'succeeded')
  const rest = d.children.filter(c => !always.includes(c))
  const shown = [...always, ...rest.slice(0, Math.max(0, o.perLevel - always.length))].toSorted(
    (a, b) => a.index - b.index,
  )
  const hidden = d.children.length - shown.length
  const out: Line[] = []
  shown.forEach((c, i) => {
    const last = i === shown.length - 1 && hidden === 0
    out.push(...childRows(c, indent, last, o))
    if (c.session === null) return
    const below = o.sub(c.session)
    if (below.length === 0) return
    const under = indent + (last ? '   ' : '│  ')
    if (depth + 1 >= o.depth) {
      const n = below.reduce((k, b) => k + b.children.length, 0)
      out.push([
        sp(`${under}└─ `, { fg: t.border }),
        sp(`… ${n} agent${n === 1 ? '' : 's'} below`, { fg: t.muted, italic: true }),
      ])
      return
    }
    for (const sub of below) out.push(...level(sub, under, depth + 1, o))
  })
  if (hidden > 0)
    out.push([
      sp(`${indent}└─ `, { fg: t.border }),
      sp(`… ${hidden} more done`, { fg: t.muted, italic: true }),
    ])
  return out
}

/**
 * One child: rail, mark, goal, and on the right what it is doing (`activity · N tools · clock`) while
 * it runs or how long it took once settled. A second row only for a settled child with something to
 * say: its summary, its error, or that it was stopped. A live child takes one row.
 */
export function childRows(c: Child, indent: string, last: boolean, o: ChildOptions): Line[] {
  const t = o.theme
  const s = childStatus(c.state, o.now, t)
  const stopping = s.live && o.stopping?.has(c.subagent) === true
  const mark = stopping ? { mark: '■', style: { fg: t.warn } } : s
  const width = Math.min(o.width, READING)
  // The panel's selection is the switcher's gold bar, not a mark that replaces the rail.
  const cursor = o.selected === undefined ? '' : o.selected === c ? '▌ ' : '  '
  const branch = last ? '└─ ' : '├─ '
  const under = ' '.repeat(textWidth(cursor)) + indent + (last ? '   ' : '│  ')
  const model = c.model && c.model !== o.model ? sanitize(c.model).replace(/\s+/g, ' ') : null
  const state = c.state
  const doing = ((): string => {
    if (stopping) return 'stopping…'
    switch (state.kind) {
      case 'queued':
        return 'queued'
      case 'running': {
        const tools = `${state.tools} tool${state.tools === 1 ? '' : 's'}`
        return [
          state.activity ?? 'thinking',
          ...(state.tools > 0 ? [tools] : []),
          duration(o.now - state.since),
        ].join(' · ')
      }
      case 'succeeded':
      case 'failed':
      case 'interrupted':
      case 'timed_out':
        return took(state.duration_s)
      default: {
        const _exhaustive: never = state
        return _exhaustive
      }
    }
  })()
  const meta = [model, doing].filter(Boolean).join(' · ')
  const lead = textWidth(cursor + indent + branch) + 2
  const goalRoom = Math.max(8, width - lead - textWidth(meta) - 2)
  const goal = padEnd(truncate(sanitize(c.goal).replace(/\s+/g, ' '), goalRoom), goalRoom)
  const out: Line[] = [
    [
      sp(cursor, { fg: t.accent, bold: true }),
      sp(indent + branch, { fg: t.border }),
      sp(`${mark.mark} `, mark.style),
      sp(goal, { fg: s.live ? t.text : t.muted, ...(o.selected === c ? { bold: true } : {}) }),
      sp('  '),
      sp(meta, { fg: stopping ? t.warn : t.muted }),
    ],
  ]
  const detail = ((): { text: string; style: Style } | null => {
    switch (state.kind) {
      case 'succeeded':
        return state.summary.trim() === ''
          ? null
          : { text: state.summary, style: { fg: t.muted, italic: true } }
      case 'failed':
        return { text: state.error || 'failed', style: { fg: t.error } }
      case 'interrupted':
        return { text: state.summary || stoppedBy(state.by), style: { fg: t.warn } }
      case 'timed_out':
        return { text: state.error || 'timed out', style: { fg: t.warn } }
      case 'queued':
      case 'running':
        return null
      default: {
        const _exhaustive: never = state
        return _exhaustive
      }
    }
  })()
  if (detail !== null)
    out.push([
      sp(under + '  ', { fg: t.border }),
      sp(truncate(sanitize(detail.text).replace(/\s+/g, ' '), width - textWidth(under) - 3), detail.style),
    ])
  return out
}
