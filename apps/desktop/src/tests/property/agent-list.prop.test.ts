import { expect, test } from 'bun:test'
import fc from 'fast-check'

import {
  AGENT_ORDER,
  agentChanges,
  agentKey,
  rankAgents,
  expandedAgent,
  hiddenAgents,
  HIDDEN,
} from '../../sessions/agent-list'
import { sidebarOrder } from '../../sessions/order'
import { holds } from './support/holds'
import { sessionAt } from './support/server-model'

test('rename, delete and re-create leave a namesake on another machine untouched', () => {
  const first = '[null,"work"]'
  const second = '["remote","work"]'
  const saved = {
    [HIDDEN]: JSON.stringify([first, second]),
    [AGENT_ORDER]: JSON.stringify({ local: [first], remote: [second] }),
    'hermes.desktop.sidebarAgentExpanded.v1': JSON.stringify({ [first]: false, [second]: false }),
    'hermes.desktop.portalSidebar.projectOrderByAgent.v1': JSON.stringify({
      [first]: ['a', 'b'],
      [second]: ['c'],
    }),
  }
  const moved = { ...saved, ...agentChanges(saved, 'local', 'work', 'office') }
  const office = '[null,"office"]'
  expect(hiddenAgents(moved[HIDDEN])).toEqual(new Set([office, second]))
  expect(expandedAgent(moved, 'local', 'work')).toBe(true)
  expect(expandedAgent(moved, 'local', 'office')).toBe(false)
  expect(moved[AGENT_ORDER]).toBe(JSON.stringify({ local: [office], remote: [second] }))
  const removed = { ...moved, ...agentChanges(moved, 'local', 'office') }
  expect(hiddenAgents(removed[HIDDEN])).toEqual(new Set([second]))
  expect(expandedAgent(removed, 'local', 'office')).toBe(true)
  expect(expandedAgent(removed, 'remote', 'work')).toBe(false)
  expect(removed['hermes.desktop.portalSidebar.projectOrderByAgent.v1']).toBe(
    JSON.stringify({ [second]: ['c'] }),
  )
  expect(removed[AGENT_ORDER]).toBe(JSON.stringify({ local: [], remote: [second] }))
})

test('moving visible agents never moves a hidden slot or another machine', () => {
  holds(
    fc.property(fc.array(fc.boolean(), { minLength: 3, maxLength: 60 }), flags => {
      const ids = flags.map((_, i) => agentKey('local', 'agent' + i))
      const active = ids.filter((_, i) => flags[i])
      const remote = ids.map((_, i) => agentKey('remote', 'agent' + i))
      const first = active[0]
      const last = active.at(-1)
      if (!first || !last || first === last) return
      const raw = JSON.stringify({ local: ids, remote })
      const changed = sidebarOrder(raw, 'local', active).change(last, first)
      const restored = sidebarOrder(changed, 'local', ids).visible
      expect(restored.filter((_, i) => flags[i])).toEqual([last, ...active.slice(0, -1)])
      expect(restored.filter((_, i) => !flags[i])).toEqual(ids.filter((_, i) => !flags[i]))
      expect(sidebarOrder(changed, 'remote', remote.toReversed()).visible).toEqual(remote)
    }),
    80,
  )
})

test('renaming an agent moves its pin positions without adopting matching chat ids in other profiles', () => {
  const key = 'hermes.desktop.portalSidebar.pinOrderByMachine.v1'
  const initial = {
    [key]: JSON.stringify({
      local: ['local/work/1', 'local/default/1', 'local/workspace/1', 'local/work/2'],
      lab: ['lab/work/1'],
    }),
  }
  const moved = agentChanges(initial, 'local', 'work', 'team')
  expect(moved[key]).toBe(
    JSON.stringify({
      local: ['local/team/1', 'local/default/1', 'local/workspace/1', 'local/team/2'],
      lab: ['lab/work/1'],
    }),
  )
  const removed = agentChanges(moved, 'local', 'team')
  expect(removed[key]).toBe(
    JSON.stringify({ local: ['local/default/1', 'local/workspace/1'], lab: ['lab/work/1'] }),
  )
})

test('New chat prioritizes the viewed agent, then frequency weighted by age, then display name and id', () => {
  const profiles = ['beta', 'new', 'alice', 'bob', 'old', 'current', 'alpha'].map(name => ({
    name,
    display_name: name === 'alice' ? 'Zelda' : name === 'bob' ? 'Andy' : null,
  }))
  const week = 7 * 86400
  const now = 6 * week
  const history = (profile: string, ages: number[]) =>
    ages.map((weeks, index) => ({
      profile,
      session: { ...sessionAt(index, 1), last_active_at: now - weeks * week },
    }))
  const listed = new Map([
    ['new', history('new', [0])],
    ['old', history('old', [3, 3])],
    ['alpha', history('alpha', [1, 1, 1])],
  ])
  const ordered = (viewed: string) => rankAgents(profiles, viewed, listed, now * 1000).map(item => item.name)
  expect(ordered('current')).toEqual(['current', 'alpha', 'new', 'old', 'bob', 'beta', 'alice'])
  expect(ordered('gone')).toEqual(['alpha', 'new', 'old', 'bob', 'beta', 'current', 'alice'])
})
