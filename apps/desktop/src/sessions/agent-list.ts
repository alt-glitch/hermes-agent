/** Portal's original preferences identify each agent by [machine, profile].
 * The local machine is null in owner keys and "local" in machine lists. */
import { agentName } from '../profiles/label'
import type { ProfileSession } from './every-profile'
import { type Profile, isJsonArray, isJsonObject, parseJson } from '@hermes/wire'
import { owner, ownerKey } from '../core/ids'
import type { Services } from '../app/services'
import { runAction } from '../menus/session-actions'

export const PIN_ORDER = 'hermes.desktop.portalSidebar.pinOrderByMachine.v1'
export const AGENT_ORDER = 'hermes.desktop.portalSidebar.agentOrderByMachine.v1'
export const HIDDEN = 'hermes.desktop.hiddenSidebarAgents.v1'
export const HIDDEN_OPEN = 'hermes.desktop.hiddenSidebarAgentsExpanded.v1'
export const PINNED_OPEN = 'hermes.desktop.portalSidebar.pinnedOpen.global.v1'
const EXPANDED = 'hermes.desktop.sidebarAgentExpanded.v1'
type Preferences = Readonly<Record<string, string>>

export const agentKey = (connection: string, profile: string) =>
  JSON.stringify([connection === 'local' ? null : connection, profile])

const record = (raw?: string) => {
  const value = parseJson(raw ?? '')
  return isJsonObject(value) ? value : {}
}

export const hiddenAgents = (raw?: string) => {
  const saved = parseJson(raw ?? '')
  return new Set(isJsonArray(saved) ? saved.filter((key): key is string => typeof key === 'string') : [])
}

const commit = (services: Services, key: string, value: unknown) => {
  const expected = services.prefs.get()[key] ?? null
  void runAction(services, 'common.error', () =>
    services.writePrefs({ [key]: JSON.stringify(value) }, { [key]: expected }),
  )
}

export const showSection = (
  services: Services,
  key: typeof HIDDEN_OPEN | typeof PINNED_OPEN,
  open: boolean,
) => commit(services, key, open)

export const hideAgent = (services: Services, profile: string, hide: boolean) => {
  const key = agentKey(services.backends.connection, profile)
  const hidden = hiddenAgents(services.prefs.get()[HIDDEN])
  if (hide) hidden.add(key)
  else hidden.delete(key)
  commit(services, HIDDEN, [...hidden])
}

export const expandedSidebarRow = (prefs: Preferences, key: string) => record(prefs[EXPANDED])[key] !== false

export const expandedAgent = (prefs: Preferences, connection: string, profile: string) =>
  expandedSidebarRow(prefs, agentKey(connection, profile))

export const expandSidebarRow = (services: Services, key: string, open: boolean) => {
  commit(services, EXPANDED, { ...record(services.prefs.get()[EXPANDED]), [key]: open })
}

/** Renaming a profile moves only that machine's controls. Removing it frees
 * those slots so a new agent with the same name starts visible. */
export const agentChanges = (prefs: Preferences, connection: string, name: string, to?: string) => {
  const from = agentKey(connection, name)
  const target = to ? agentKey(connection, to) : null
  const changes: Record<string, string> = {}
  const replace = (ids: readonly string[]) => [
    ...new Set(ids.flatMap(id => (id === from ? (target ? [target] : []) : [id]))),
  ]
  const hidden = hiddenAgents(prefs[HIDDEN])
  if (hidden.has(from)) changes[HIDDEN] = JSON.stringify(replace([...hidden]))
  const order = record(prefs[AGENT_ORDER])
  const list = order[connection]
  if (isJsonArray(list) && list.includes(from))
    changes[AGENT_ORDER] = JSON.stringify({
      ...order,
      [connection]: replace(list.filter((key): key is string => typeof key === 'string')),
    })
  const pins = record(prefs[PIN_ORDER])
  const slots = pins[connection]
  const prefix = ownerKey(owner(connection, name)) + '/'
  if (isJsonArray(slots) && slots.some(key => typeof key === 'string' && key.startsWith(prefix))) {
    const changed = slots.flatMap(key => {
      if (typeof key !== 'string' || !key.startsWith(prefix)) return [key]
      return to ? [ownerKey(owner(connection, to)) + '/' + key.slice(prefix.length)] : []
    })
    changes[PIN_ORDER] = JSON.stringify({ ...pins, [connection]: [...new Set(changed)] })
  }
  for (const key of [
    EXPANDED,
    'hermes.desktop.portalSidebar.agentChatOrder.v1',
    'hermes.desktop.portalSidebar.projectOrderByAgent.v1',
    'hermes.desktop.portalSidebar.agentShowAll.v1',
  ]) {
    const entries = record(prefs[key])
    const previous = entries[from]
    if (previous === undefined) continue
    const updated = { ...entries }
    delete updated[from]
    if (target) updated[target] = previous
    changes[key] = JSON.stringify(updated)
  }
  return changes
}

/** Prefer the current agent, then frequently and recently used ones, using
 * only chats already on this machine's shelves. A week-old chat counts half. */
export const rankAgents = (
  profiles: readonly Pick<Profile, 'name' | 'display_name'>[],
  viewed: string,
  listed: ReadonlyMap<string, readonly ProfileSession[]>,
  now: number,
) =>
  profiles
    .map(({ name, display_name }) => {
      let score = 0
      for (const { session } of listed.get(name) ?? []) {
        const weeks = Math.max(0, now / 1000 - session.last_active_at) / (7 * 86400)
        score += 1 / (1 + weeks)
      }
      return { name, label: agentName(name, display_name), score }
    })
    .toSorted(
      (a, b) =>
        Number(b.name === viewed) - Number(a.name === viewed) ||
        b.score - a.score ||
        a.label.localeCompare(b.label) ||
        a.name.localeCompare(b.name),
    )
