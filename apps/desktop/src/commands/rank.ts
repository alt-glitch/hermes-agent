/**
 * How the palette orders what matches a query (main's ranking, as the user sees it): every typed
 * word must appear in a row's label or keywords; a row ranks by how its visible label matches,
 * exact > prefix > whole word > word prefix > substring > every word somewhere in the label >
 * keywords only; groups order by their best row; equal ranks keep the order the table gives.
 */

export interface Rankable {
  readonly label: string
  readonly keywords: readonly string[]
}

export interface RankGroup<T extends Rankable> {
  readonly items: readonly T[]
}

const WORD = /[^\p{L}\p{N}]+/u

/** The rank of one row for a lowercased, trimmed query; 0 when it does not match. */
export const score = (item: Rankable, needle: string): number => {
  const label = item.label.toLowerCase()
  const keys = item.keywords.join(' ').toLowerCase()
  const terms = needle.split(/\s+/).filter(term => term !== '')
  if (terms.some(term => !label.includes(term) && !keys.includes(term))) return 0
  if (label === needle) return 1
  if (label.startsWith(needle)) return 0.9
  const words = label.split(WORD).filter(word => word !== '')
  if (words.includes(needle)) return 0.85
  if (words.some(word => word.startsWith(needle))) return 0.8
  if (label.includes(needle)) return 0.7
  if (terms.every(term => label.includes(term))) return 0.6
  return 0.4
}

/** The groups as the palette shows them for `query`: unchanged when it is blank. */
export const rank = <T extends Rankable, G extends RankGroup<T>>(
  groups: readonly G[],
  query: string,
): G[] => {
  const needle = query.trim().toLowerCase()
  if (needle === '') return [...groups]
  return groups
    .map(group => {
      const scored = group.items
        .map(item => ({ item, rank: score(item, needle) }))
        .filter(entry => entry.rank > 0)
        .toSorted((a, b) => b.rank - a.rank)
      return { group: { ...group, items: scored.map(entry => entry.item) }, best: scored[0]?.rank ?? 0 }
    })
    .filter(entry => entry.best > 0)
    .toSorted((a, b) => b.best - a.best)
    .map(entry => entry.group)
}
