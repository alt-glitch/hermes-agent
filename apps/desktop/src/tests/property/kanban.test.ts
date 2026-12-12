import { expect, test } from 'bun:test'

import { boardKeys } from '../../kanban/preferences'

test('Kanban pins and the selected board follow the gateway, preserving original local storage', () => {
  expect(boardKeys('local')).toEqual({
    selection: 'hermes.plugin.kanban.boardSlug',
    pins: 'hermes.plugin.kanban.pinnedBoards',
  })
  const preferences = new Map<string, string>()
  const connections = ['local', 'studio', 'ops']
  for (const connection of connections) {
    const { selection, pins } = boardKeys(connection)
    preferences.set(selection, connection + '-work')
    preferences.set(pins, JSON.stringify(['default', connection]))
  }
  for (const connection of connections) {
    const { selection, pins } = boardKeys(connection)
    expect(preferences.get(selection)).toBe(connection + '-work')
    expect(preferences.get(pins)).toBe(JSON.stringify(['default', connection]))
  }
})
