/**
 * Delegated agents, drawn from the delegation tree (product.md §6): under the tool call that
 * delegated, a summary line and one line per child, depth-indented, with what each is doing now;
 * a child that delegated in turn shows its own children (the tree is a join on the child's
 * session). Settled children say how they ended; a failed one says why.
 */

import type { Child, ChildState, Delegation } from '@hermes/wire'
import type { Line, Span, Style } from '../text/styled'
import { padEnd, textWidth, truncate } from '../text/width'
import { sanitize } from '../text/sanitize'
import type { Theme } from '../view/theme'
import { duration } from './process'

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
      return { mark: '■', style: { fg: t.warn }, words: 'interrupted', live: false }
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

interface ChildOptions {
  readonly now: number
  readonly theme: Theme
  readonly width: number
  readonly selected?: Child
}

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
    const visit = (d: Delegation, depth: number, seen: ReadonlySet<string>) => {
      out.push({ kind: 'tree', tree: d, depth })
      d.children.forEach((child, i) => {
        out.push({ kind: 'child', tree: d, child, depth, last: i === d.children.length - 1 })
        for (const sub of this.sub(child.session))
          if (!seen.has(sub.id)) visit(sub, depth + 1, new Set([...seen, sub.id]))
      })
    }
    for (const root of this.roots) visit(root, 0, new Set([root.id]))
    return out
  }
}

export type Walked =
  | { readonly kind: 'tree'; readonly tree: Delegation; readonly depth: number }
  | {
      readonly kind: 'child'
      readonly tree: Delegation
      readonly child: Child
      readonly depth: number
      readonly last: boolean
    }

export interface TreeOptions extends ChildOptions {
  /** The delegations a child's own session made (the tree is a join). */
  readonly sub: (session: string) => readonly Delegation[]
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
      sp(summary(d), { fg: t.muted }),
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
    out.push(...childRows(c, indent, last, o))
    if (c.session === null || depth + 1 >= o.depth) return
    for (const sub of o.sub(c.session)) out.push(...level(sub, indent + (last ? '   ' : '│  '), depth + 1, o))
  })
  if (hidden > 0)
    out.push([
      sp(`${indent}└─ `, { fg: t.border }),
      sp(`… ${hidden} more settled`, { fg: t.muted, italic: true }),
    ])
  return out
}

export function childRows(c: Child, indent: string, last: boolean, o: ChildOptions): Line[] {
  const t = o.theme
  const s = childStatus(c.state, o.now, t)
  const branch = o.selected === c ? '▸  ' : last ? '└─ ' : '├─ '
  const under = indent + (last ? '   ' : '│  ')
  const meta = [
    c.model ? sanitize(c.model).replace(/\s+/g, ' ') : null,
    'duration_s' in c.state ? duration(c.state.duration_s) : c.state.kind === 'queued' ? 'queued' : null,
  ]
    .filter(Boolean)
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
      case 'succeeded':
        return { text: c.state.summary, style: { fg: t.muted, italic: true } }
      case 'failed':
        return { text: c.state.error, style: { fg: t.error } }
      case 'interrupted':
        return { text: c.state.summary ?? s.words, style: { fg: t.warn } }
      case 'timed_out':
        return { text: c.state.error || s.words, style: { fg: t.warn } }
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
  return out
}
