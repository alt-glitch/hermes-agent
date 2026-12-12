/** A desktop.json tree describes placement. It must never reopen the sender's tabs. */
import { isJsonArray, isJsonObject, type Json, type JsonObject } from '@hermes/wire'
import { isArrangement, type createLayout } from '../panes/layout'
import { leaves, type Split } from '../panes/split'
import { validTree } from './appearance'

type Layout = ReturnType<typeof createLayout>
const side = (id: string) =>
  id === 'files' || id === 'review' || id === 'browser' || id === 'logs' ? id : null

const group = (pane: string) => ({ type: 'group', id: 'grp-' + pane, panes: [pane], active: pane })

const geometry = (tree: Split): Json =>
  tree && { axis: tree.axis, share: tree.share, first: geometry(tree.first), second: geometry(tree.second) }

/** Older clients read the structural groups. Keep exact dimensions and chat splits alongside
 * them so a receiving Portal window can restore the full arrangement, including hidden panels. */
export const exportLayout = (layout: Layout, previous: Json): Json => {
  if (!layout.saved() && validTree(previous)) {
    const original = structuralTree(previous)
    if (original) return original
  }
  const current = layout.snapshot()
  const children = [group('workspace')]
  const weights = [800]
  if (current.chats) {
    children.unshift(group('sessions'))
    weights.unshift(current.chatWidth)
  }
  if (current.side) {
    children.push(group(current.side))
    weights.push(current.fileWidth)
  }
  if (current.flipped) {
    weights.reverse()
    children.reverse()
  }
  const tree =
    children.length === 1
      ? group('workspace')
      : { type: 'split', id: 'root', orientation: 'row', children, weights }
  return { ...tree, portal: { ...current, splits: geometry(current.splits ?? null) } }
}

// Project only structural names from legacy trees. Empty groups, live sessions,
// preview paths and route tiles have no meaning on the receiving machine.
const structuralTree = (tree: Json): JsonObject | null => {
  if (!isJsonObject(tree)) return null
  const id = typeof tree['id'] === 'string' && /^[\w-]+$/.test(tree['id']) ? tree['id'] : 'group'
  const panes = tree['panes']
  if (tree['type'] === 'group' && isJsonArray(panes)) {
    const keep = panes.filter(
      (pane): pane is string =>
        typeof pane === 'string' && (pane === 'sessions' || pane === 'workspace' || !!side(pane)),
    )
    const active = tree['active']
    const first = keep[0]
    return first
      ? {
          type: 'group',
          id,
          panes: keep,
          active: typeof active === 'string' && keep.includes(active) ? active : first,
        }
      : null
  }
  const original = tree['children']
  const sizes = tree['weights']
  if (!isJsonArray(original) || !isJsonArray(sizes)) return null
  const children: JsonObject[] = []
  const weights: number[] = []
  original.forEach((child, index) => {
    const node = structuralTree(child)
    const weight = sizes[index]
    if (node && typeof weight === 'number') {
      children.push(node)
      weights.push(weight)
    }
  })
  return children.length > 1
    ? { type: 'split', id, orientation: tree['orientation'] ?? 'row', children, weights }
    : (children[0] ?? null)
}

export const importLayout = (layout: Layout, tree: Json): void => {
  if (!isJsonObject(tree) || !validTree(tree)) return
  const apply = (next: ReturnType<Layout['snapshot']>) =>
    layout.apply(layout.simple.get() ? { ...next, side: null, status: false } : next)
  const detail: unknown = tree['portal']
  if (detail !== undefined) {
    // A layout change creates one blank chat for each extra leaf. Bound how many
    // an imported archive can request in a single render.
    if (isArrangement(detail) && leaves(detail.splits ?? null) <= 32) apply(detail)
    return
  }
  const panes: string[] = []
  const collect = (node: Json) => {
    if (!isJsonObject(node)) return
    const active = node['active']
    const children = node['children']
    if (node['type'] === 'group' && typeof active === 'string') panes.push(active)
    else if (isJsonArray(children)) children.forEach(collect)
  }
  collect(structuralTree(tree))
  const main = panes.indexOf('workspace')
  if (main < 0 || panes.length < 2) return
  const rail = panes.indexOf('sessions')
  apply({
    ...layout.snapshot(),
    chats: rail >= 0,
    flipped: rail >= 0 ? rail > main : main > 0,
    side: panes.map(side).find(Boolean) ?? null,
  })
}
