/**
 * A hosted app's tools by what they can do (main `connectors/derive-tools.ts` facetSummary/facetTools and the
 * drawer's facet switch in `redesign/connection-sheet-parts.tsx` ToolPermissionsCard): one row per facet the app
 * declares (Read, Write, Destructive), how many of its tools are on, and the disabled list a facet switch saves.
 * A tool the organisation locked is never switched from here; its state stays what the organisation set.
 */

import type { ConnectorTool } from '@hermes/wire'

export type ToolFacet = 'read' | 'write' | 'destructive'

const FACETS: readonly ToolFacet[] = ['read', 'write', 'destructive']

export interface FacetRow {
  readonly facet: ToolFacet
  readonly total: number
  readonly on: number
  /** Nothing here can change: every tool of the facet is locked. */
  readonly locked: boolean
  readonly switchState: 'on' | 'off' | 'mixed'
}

const switchable = (tools: readonly ConnectorTool[], facet: string) =>
  tools.filter(tool => tool.facet === facet && !tool.locked)

/** main's facetSummary: the known facets the app has, the most tools first (ties by name). A facet's switch is on
 *  when every switchable tool is on, off when none is, mixed between. */
export const facetSummary = (tools: readonly ConnectorTool[], off: ReadonlySet<string>): FacetRow[] =>
  FACETS.map(facet => {
    const all = tools.filter(tool => tool.facet === facet)
    const on = all.filter(tool => !tool.locked && !off.has(tool.slug)).length
    const free = switchable(tools, facet).length
    return {
      facet,
      total: all.length,
      on,
      locked: free === 0,
      switchState: on === 0 ? 'off' : on === free ? 'on' : 'mixed',
    } satisfies FacetRow
  })
    .filter(row => row.total > 0)
    .toSorted((a, b) => b.total - a.total || a.facet.localeCompare(b.facet))

/** The member's disabled list after turning every switchable tool of *facet* on or off; every other tool keeps
 *  its state, and locked tools are left to the organisation. */
export const facetChange = (
  tools: readonly ConnectorTool[],
  off: ReadonlySet<string>,
  facet: string,
  on: boolean,
): string[] => {
  const next = new Set(tools.filter(tool => !tool.locked && off.has(tool.slug)).map(tool => tool.slug))
  for (const tool of switchable(tools, facet)) {
    if (on) next.delete(tool.slug)
    else next.add(tool.slug)
  }
  return [...next].toSorted()
}
