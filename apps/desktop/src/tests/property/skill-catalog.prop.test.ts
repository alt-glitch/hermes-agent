/** The Market's Skills rows (main skill-catalog.tsx installedSkillCatalog) over generated installed skills,
 *  official optional skills and Hub rows: every installed skill is a row, installed by name; a name already
 *  installed is never offered beside it (skills install by name); an offer the backend marks installed is not
 *  offered; one row per identifier; and the featured slider holds only main's curated skills, this week's first. */
import type { Skill, SkillOffer } from '@hermes/wire'
import { expect, test } from 'bun:test'
import fc from 'fast-check'

import { featuredPicks, isInstalled, mergeSkillEntries } from '../../capabilities/market/entries'

const name = fc.constantFrom('hermes-agent', 'codex', 'trip-log', 'notes', 'river-walk', 'pdf', 'claude-code')
const category = fc.constantFrom('autonomous-ai-agents', 'writing', 'travel', '')
const skill = fc
  .record({
    name,
    category,
    enabled: fc.boolean(),
    source: fc.constantFrom<Skill['source']>('bundled', 'user', 'hub', 'plugin', 'external'),
    usage: fc.option(fc.nat(5), { nil: null }),
    locked: fc.boolean(),
    essential: fc.boolean(),
  })
  .map((row): Skill => ({ ...row, description: '', available: true, command: `/${row.name}` }))
const offer = (prefix: string) =>
  fc
    .record({
      name,
      category,
      installed: fc.boolean(),
      source: fc.constantFrom('official', 'github', 'skills-sh'),
    })
    .map((row): SkillOffer => ({
      ...row,
      identifier: `${prefix}/${row.category || 'misc'}/${row.name}`,
      description: '',
      upstream: '',
    }))
const installed = fc.uniqueArray(skill, { selector: row => row.name, maxLength: 6 })
const offers = (prefix: string) => fc.array(offer(prefix), { maxLength: 8 })

test('every installed skill is one installed row; no offer shares an installed name or is marked installed', () => {
  fc.assert(
    fc.property(installed, offers('official'), offers('hub'), (mine, official, hub) => {
      const rows = mergeSkillEntries(mine, official, hub)
      const names = new Set(mine.map(row => row.name))
      expect(rows.filter(isInstalled).map(row => row.skill?.name)).toEqual(mine.map(row => row.name))
      for (const row of rows.filter(entry => !isInstalled(entry))) {
        expect(names.has(row.name)).toBe(false)
        expect(row.skillOffer?.installed).toBe(false)
        expect(row.id).toBe(row.skillOffer?.identifier ?? '')
      }
      expect(new Set(rows.map(row => row.id)).size).toBe(rows.length)
    }),
  )
})

test("an installed skill's source is main's built-in, hub or local; an official optional skill is optional", () => {
  fc.assert(
    fc.property(installed, offers('official'), (mine, official) => {
      const rows = mergeSkillEntries(mine, official)
      for (const row of rows) {
        if (row.skill)
          expect(row.source).toBe(
            row.skill.source === 'bundled' ? 'built-in' : row.skill.source === 'hub' ? 'hub' : 'local',
          )
        else expect(row.source).toBe('optional')
      }
    }),
  )
})

const CURATED = [
  'autonomous-ai-agents/hermes-agent',
  'autonomous-ai-agents/computer-use',
  'autonomous-ai-agents/codex',
  'autonomous-ai-agents/claude-code',
]

test("the skills slider holds only main's curated picks the feed has, each once, rotating weekly", () => {
  fc.assert(
    fc.property(installed, offers('official'), fc.nat(400), (mine, official, week) => {
      const rows = mergeSkillEntries(mine, official)
      const now = week * 7 * 24 * 60 * 60 * 1000
      const picks = featuredPicks(rows, now, 'skills')
      const present = CURATED.flatMap(key => rows.filter(row => `${row.category}/${row.name}` === key))
      expect(picks.toSorted((a, b) => a.id.localeCompare(b.id))).toEqual(
        present.toSorted((a, b) => a.id.localeCompare(b.id)),
      )
      if (present.length) expect(picks[0]).toBe(present[week % present.length])
    }),
  )
})
