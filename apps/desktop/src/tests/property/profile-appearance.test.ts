import { expect, test } from 'bun:test'

import { memoryKeyValue } from '../../core/kv'
import { AVATARS, avatarFor } from '../../profiles/avatar'
import {
  appearanceFor,
  appearancePrefs,
  COLORS,
  importAppearance,
  moveAppearance,
  profileTint,
} from '../../profiles/appearance'

test('legacy avatar settings move with a rename and clear on deletion, only for the selected machine', () => {
  const kv = memoryKeyValue()
  kv.set(AVATARS, JSON.stringify({ work: { index: 92 }, 'office:work': { index: 42, color: '#b0124f' } }))
  kv.set(COLORS, JSON.stringify({ work: '#00f279' }))
  const prefs = appearancePrefs({}, kv)
  const changes = moveAppearance(prefs, 'office', 'work', 'editor')
  const renamed = appearancePrefs(changes, kv)
  expect(profileTint(renamed, 'work')).toBe('#00f279')
  expect(avatarFor('office', 'editor', undefined, renamed[AVATARS] ?? null, null)).toEqual({
    cell: 42,
    inverted: false,
    mask: 'pink',
  })
  const moved = { ...renamed, ...moveAppearance(renamed, 'local', 'work', 'desk') }
  expect(appearanceFor(moved, 'desk', null, 'local').profile_color).toBe('#00f279')
  expect(profileTint(moved, 'work')).toBeNull()
  const deleted = appearancePrefs({ ...moved, ...moveAppearance(moved, 'local', 'desk') }, kv)
  expect(profileTint(deleted, 'desk')).toBeNull()
  expect(JSON.parse(deleted[AVATARS] ?? '')).toEqual({ 'office:editor': { index: 42, color: '#b0124f' } })
})

test('a portable color reflects the latest profile and never overwrites another machine on import', () => {
  const prefs = {
    [AVATARS]: JSON.stringify({ desk: { color: '#b0124f' }, 'office:desk': { index: 42, color: '#00f279' } }),
    [COLORS]: JSON.stringify({ desk: '#6d28d9' }),
    'hermes.desktop.layoutTree.v2': JSON.stringify({ type: 'group', panes: ['chat'], active: 'chat' }),
  }
  const overlay = appearanceFor(prefs, 'desk', '#a33f00', 'local')
  expect(overlay.profile_color).toBe('#a33f00')
  expect(overlay.layout_tree).not.toBeNull()
  const imported = { ...prefs, ...importAppearance(prefs, 'desk', overlay, 'local') }
  expect(appearanceFor(imported, 'desk', null, 'local').profile_color).toBe('#a33f00')
  expect(appearanceFor(imported, 'desk', null, 'office').profile_color).toBe('#00f279')
  const remoteChanges = importAppearance(prefs, 'desk', overlay, 'office')
  expect(Object.keys(remoteChanges)).toEqual([AVATARS])
  const remote = { ...prefs, ...remoteChanges }
  expect(appearanceFor(remote, 'desk', null, 'local').profile_color).toBe('#b0124f')
  expect(appearanceFor(remote, 'desk', null, 'office')).toEqual({
    profile_color: '#a33f00',
    mode: 'system',
    skin: 'portal',
    themes: {},
    layout_tree: null,
  })
})
