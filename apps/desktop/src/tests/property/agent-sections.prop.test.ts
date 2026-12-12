import { expect, test } from 'bun:test'
import fc from 'fast-check'
import type { Profile } from '@hermes/wire'
import { rosterSections, sectionGroups, sectionsKey, sectionsPreference } from '../../profiles/section-model'
import { holds } from './support/holds'

const agent = (name: string, id: string, title: string): Profile => ({
  name,
  path: '/test/' + name,
  active: false,
  model: null,
  display_name: null,
  description: null,
  revision: 0,
  pinned: false,
  groups: [],
  color: null,
  shape: null,
  avatar_revision: null,
  screen_auto_open: false,
  section: id ? { id, name: title } : null,
})

test('existing headings stay in order through interrupted and complete renames on another machine', () => {
  const saved = JSON.stringify([
    null,
    { id: 'a', name: 'Clients' },
    { id: 'b', name: 'Work' },
    { id: 'a', name: 'stale' },
  ])
  const first = agent('one', 'a', 'Customers')
  const old = agent('two', 'a', 'Clients')
  const remote = agent('three', 'c', 'Personal')
  const sections = rosterSections(saved, [first, old, remote])
  expect(sections.map(s => s.name)).toEqual(['Clients', 'Work', 'Personal'])
  expect(rosterSections(saved, [first, remote]).map(s => s.name)).toEqual(['Customers', 'Work', 'Personal'])
  expect(rosterSections(saved, [agent('old', 'a', '')])).toEqual(sections.slice(0, 2))
  expect(sectionsKey('local')).toBe('hermes.plugin.hermes-bots.bot-sections-v1')
  expect(sectionsKey('work')).not.toBe(sectionsKey('local'))
  expect(sectionsPreference('local')).toStartWith('hermes.desktop.')
  expect(sectionsPreference('work')).not.toBe(sectionsPreference('local'))
})

test('every visible profile appears once, in its current section or unassigned, preserving user order', () => {
  holds(
    fc.property(fc.array(fc.constantFrom('a', 'b', 'unknown', ''), { maxLength: 50 }), ids => {
      const agents = ids.map((id, i) => agent(String(i), id, ''))
      const sections = [
        { id: 'b', name: 'Desk' },
        { id: 'a', name: 'Desk' },
      ]
      const rows = sectionGroups(agents, sections, item => item)
      expect(rows.map(row => row.section?.id ?? null)).toEqual(['b', 'a', null])
      expect(rows[0]?.items).toEqual(agents.filter(item => item.section?.id === 'b'))
      expect(rows[1]?.items).toEqual(agents.filter(item => item.section?.id === 'a'))
      expect(rows[2]?.items).toEqual(agents.filter(item => !item.section || item.section.id === 'unknown'))
      expect(rows.flatMap(row => row.items)).toHaveLength(agents.length)
    }),
    100,
  )
})
