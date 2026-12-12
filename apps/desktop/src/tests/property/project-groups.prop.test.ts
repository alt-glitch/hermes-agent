import { expect, test } from 'bun:test'
import { parseId, type Project } from '@hermes/wire'
import fc from 'fast-check'
import { expandedProject, fileProjects } from '../../sessions/project-groups'
import { holds } from './support/holds'
import { sessionAt } from './support/server-model'

const makeProject = (name: string, folder: string | null): Project => {
  const id = parseId('ProjectId', name)
  const slug = parseId('ProjectSlug', name)
  if (!id || !slug) throw new Error('invalid project')
  return {
    id,
    slug,
    name,
    primary_path: folder,
    archived: false,
    color: null,
    icon: null,
    board_slug: null,
    description: null,
    created_at: 1,
    folders: folder ? [{ path: folder, label: null, is_primary: true, added_at: 1 }] : [],
  }
}

const workspace = makeProject('workspace', '/checkout')
const nested = makeProject('frontend', '/checkout/app')
const notes = makeProject('notes', null)
const projects = [workspace, nested, notes]
const id = (n: number) => {
  const key = parseId('SessionId', 'chat-' + n)
  if (!key) throw new Error('invalid session')
  return key
}

test('a search-only branch inherits an automatic project unless it was detached or explicitly moved', () => {
  const session = { ...sessionAt(1, 1), id: id(1), parent: id(2) }
  const parent = { ...sessionAt(2, 1), id: id(2), cwd: '/checkout/app/src' }
  for (const [project, want] of [
    [null, nested],
    ['', null],
    [notes.id, notes],
  ] as const) {
    const row = { profile: 'work', session: { ...session, project } }
    const result = fileProjects(projects, [row], [parent])
    expect(want ? result.groups.get(want) : result.loose).toEqual([row])
    expect(result.context.get(nested)).toEqual([parent])
  }
  const prefs = { 'hermes.desktop.portalSidebar.projectExpanded.v1': JSON.stringify({ notes: true }) }
  expect(expandedProject(prefs, 'local', 'default', 'notes')).toBe(true)
  expect(expandedProject(prefs, 'local', 'second', 'notes')).toBe(false)
  expect(expandedProject(prefs, 'another', 'default', 'notes')).toBe(false)
})

test('each visible chat occurs once even with missing projects, broken parent links and cyclic branches', () => {
  holds(
    fc.property(
      fc.array(
        fc.record({
          parent: fc.option(fc.nat(24)),
          project: fc.constantFrom(null, '', 'missing', 'workspace', 'frontend', 'notes'),
          cwd: fc.constantFrom(null, '/checkout', '/checkout/app/sub', '/checkout/app-2', '/elsewhere'),
        }),
        { maxLength: 24 },
      ),
      input => {
        const rows = input.map(({ parent, project, cwd }, index) => ({
          profile: 'work',
          session: {
            ...sessionAt(index, 1),
            id: id(index),
            parent: parent === null ? null : id(parent),
            project,
            cwd,
          },
        }))
        const { loose, groups } = fileProjects(projects, rows, [])
        const all = [...loose, ...[...groups.values()].flat()]
        expect(all.length).toBe(rows.length)
        expect(new Set(all)).toEqual(new Set(rows))
        for (const row of loose) expect(projects.some(p => p.id === row.session.project)).toBe(false)
        for (const [entry, members] of groups) {
          for (const row of members) {
            if (row.session.project !== null) expect(String(entry.id)).toBe(row.session.project)
            if (row.session.project === null && row.session.cwd === '/checkout/app-2')
              expect(entry).toBe(workspace)
          }
        }
      },
    ),
    200,
  )
})
