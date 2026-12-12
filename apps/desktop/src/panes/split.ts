/** Each leaf is one strip of chats. Templates contain only this geometry,
 * so applying a template can never open another profile's sessions. */
export type Axis = 'columns' | 'rows'
export type Split = null | {
  readonly axis: Axis
  readonly share: number
  readonly first: Split
  readonly second: Split
}

export const pair = (axis: Axis): Split => ({ axis, share: 50, first: null, second: null })
export const leaves = (tree: Split): number => (tree ? leaves(tree.first) + leaves(tree.second) : 1)

/** Validate localStorage before descending through or drawing a saved layout. */
export const isSplit = (data: unknown, depth = 0): data is Split =>
  data === null ||
  (depth < 16 &&
    typeof data === 'object' &&
    'axis' in data &&
    (data.axis === 'columns' || data.axis === 'rows') &&
    'share' in data &&
    typeof data.share === 'number' &&
    data.share > 0 &&
    data.share < 100 &&
    'first' in data &&
    isSplit(data.first, depth + 1) &&
    'second' in data &&
    isSplit(data.second, depth + 1))

export const splitAt = (tree: Split, index: number, axis: Axis): Split => {
  if (!tree) return pair(axis)
  const count = leaves(tree.first)
  return index < count
    ? { ...tree, first: splitAt(tree.first, index, axis) }
    : { ...tree, second: splitAt(tree.second, index - count, axis) }
}

export const removeAt = (tree: Split, index: number): Split => {
  if (!tree) return null
  const count = leaves(tree.first)
  if (index < count) return tree.first ? { ...tree, first: removeAt(tree.first, index) } : tree.second
  return tree.second ? { ...tree, second: removeAt(tree.second, index - count) } : tree.first
}
