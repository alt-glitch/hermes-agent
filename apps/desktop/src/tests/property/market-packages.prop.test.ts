/** The Market's plugin rows with this computer's desktop plugins (main plugin-packages.ts mergePluginPackages)
 *  over generated agent plugins, catalogue offers and desktop plugins: each desktop plugin shows exactly once,
 *  joined to the agent plugin of the same package name or as its own installed row; an agent plugin keeps its
 *  row; nothing shows twice. */
import type { PluginInfo, PluginOffer } from '@hermes/wire'
import { expect, test } from 'bun:test'
import fc from 'fast-check'

import { isInstalled, mergeEntries } from '../../capabilities/market/entries'
import type { DesktopPlugin } from '../../plugins/runtime'

const id = fc.constantFrom('trail', 'companion', 'hermes-tern', 'spotify', 'my-plugin')
const agent = id.map((name): PluginInfo => ({
  id: name,
  name,
  description: '',
  version: '1',
  source: 'user',
  state: 'enabled',
  enabled: true,
  compatible: true,
  revision: 'r',
  problems: [],
  tools: [],
  capabilities: [],
  settings: [],
  desktop_page: '',
}))
const offer = id.map((name): PluginOffer => ({
  id: name,
  title: name,
  description: '',
  tier: 'community',
  category: '',
  version: '',
  maintainer: '',
  tools: [],
  repository: '',
  subdir: '',
  ref: '',
  image: '',
  docs_url: '',
  screenshots: [],
  unavailable: '',
}))
const desktop = fc
  .record({ id, state: fc.constantFrom<DesktopPlugin['state']>('disabled', 'active', 'changed') })
  .map(({ id: name, state }): DesktopPlugin => ({
    id: name,
    name: name.toUpperCase(),
    path: `/plugins/${name}/plugin.js`,
    source: '',
    digest: 'd',
    approval: null,
    state,
    slots: [],
  }))
const unique = <T extends { id: string }>(arb: fc.Arbitrary<T>) =>
  fc.uniqueArray(arb, { selector: row => row.id, maxLength: 5 })

test('each desktop plugin shows once, joined to its agent plugin or as its own installed row', () => {
  fc.assert(
    fc.property(unique(agent), unique(offer), unique(desktop), (agents, offers, desktops) => {
      const rows = mergeEntries(agents, offers, [], desktops)
      const mine = new Set(agents.map(plugin => plugin.id))
      for (const plugin of desktops) {
        const holders = rows.filter(row => row.desktop?.id === plugin.id)
        expect(holders).toHaveLength(1)
        const [row] = holders
        expect(row?.id).toBe(mine.has(plugin.id) ? plugin.id : `desktop:${plugin.id}`)
        expect(row && isInstalled(row)).toBe(true)
      }
      expect(rows.filter(row => row.installed).map(row => row.id)).toEqual(agents.map(plugin => plugin.id))
      expect(new Set(rows.map(row => row.id)).size).toBe(rows.length)
    }),
  )
})
