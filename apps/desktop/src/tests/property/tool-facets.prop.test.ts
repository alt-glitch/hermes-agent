/** A hosted app's tool facets in its drawer (main derive-tools.ts facetSummary and ToolPermissionsCard's facet
 *  switch) over generated tool lists: each known facet is one row counting its tools; a facet switch turns
 *  exactly that facet's unlocked tools on or off and leaves every other tool as it was; locked tools are never
 *  written (they are the organisation's). */
import type { ConnectorTool } from '@hermes/wire'
import { expect, test } from 'bun:test'
import fc from 'fast-check'

import { facetChange, facetSummary } from '../../capabilities/connections/tool-facets'

const tool = fc
  .record({
    slug: fc.constantFrom('a', 'b', 'c', 'd', 'e', 'f', 'g', 'h'),
    facet: fc.constantFrom('read', 'write', 'destructive', 'unclassified'),
    disabled: fc.boolean(),
    locked: fc.boolean(),
  })
  .map((row): ConnectorTool => ({ ...row, name: row.slug.toUpperCase(), description: '' }))
const tools = fc.uniqueArray(tool, { selector: row => row.slug, maxLength: 8 })
const offOf = (rows: readonly ConnectorTool[]) =>
  new Set(rows.filter(row => row.disabled).map(row => row.slug))

test('one row per known facet the app has, counting its tools, the most tools first', () => {
  fc.assert(
    fc.property(tools, rows => {
      const summary = facetSummary(rows, offOf(rows))
      const known = new Set(rows.map(row => row.facet).filter(facet => facet !== 'unclassified'))
      expect(new Set<string>(summary.map(row => row.facet))).toEqual(known)
      for (const row of summary) {
        expect(row.total).toBe(rows.filter(item => item.facet === row.facet).length)
        const free = rows.filter(item => item.facet === row.facet && !item.locked)
        expect(row.locked).toBe(free.length === 0)
        expect(row.on).toBe(free.filter(item => !item.disabled).length)
      }
      expect(summary.map(row => row.total)).toEqual(summary.map(row => row.total).toSorted((a, b) => b - a))
    }),
  )
})

test("a facet switch changes only that facet's unlocked tools and never writes a locked one", () => {
  fc.assert(
    fc.property(tools, fc.constantFrom('read', 'write', 'destructive'), fc.boolean(), (rows, facet, on) => {
      const off = offOf(rows)
      const next = new Set(facetChange(rows, off, facet, on))
      for (const row of rows) {
        if (row.locked) expect(next.has(row.slug)).toBe(false)
        else if (row.facet === facet) expect(next.has(row.slug)).toBe(!on)
        else expect(next.has(row.slug)).toBe(off.has(row.slug))
      }
      const after = facetSummary(
        rows.map(row => ({ ...row, disabled: next.has(row.slug) })),
        next,
      ).find(row => row.facet === facet)
      if (after && !after.locked) expect(after.switchState).toBe(on ? 'on' : 'off')
    }),
  )
})
