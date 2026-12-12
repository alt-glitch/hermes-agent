/** Manual ordering is local to a window's gateway. Portal orders each agent independently.
 * A persisted id here never grants access to a chat, it only ranks already visible rows. */
import { isJsonArray, isJsonObject, parseJson, type JsonObject } from '@hermes/wire'
import { useState, type DragEvent, type KeyboardEvent } from 'react'
import { useServices, type Services } from '../app/services'
import { owner, ownerKey } from '../core/ids'
import { useStore } from '../core/react'
import { runAction } from '../menus/session-actions'
import { rowKey, type ProfileSession } from './every-profile'

const ORDER = 'hermes.desktop.historyOrder.v1'
const AGENTS = 'hermes.desktop.portalSidebar.agentChatOrder.v1'
const CLASSIC = 'hermes.desktop.sessionOrder'
const TYPE = 'application/x-hermes-sidebar-chat'
type Preferences = Readonly<Record<string, string>>
interface Saved {
  readonly ids: readonly string[]
  readonly at: number
}

const record = (raw?: string): JsonObject => {
  const value = parseJson(raw ?? '')
  return isJsonObject(value) ? value : {}
}

const scope = (connection: string, agent: string | null) =>
  agent === null
    ? 'classic/' + encodeURIComponent(connection)
    : 'portal/' + ownerKey(owner(connection, agent))

export const orderFor = (prefs: Preferences, connection: string, agent: string | null): Saved => {
  const saved = record(prefs[ORDER])[scope(connection, agent)]
  if (isJsonObject(saved) && isJsonArray(saved['ids']) && typeof saved['at'] === 'number')
    return { ids: saved['ids'].filter((v): v is string => typeof v === 'string'), at: saved['at'] }

  // Existing Desktop preferences use bare root ids. Classic's unscoped ids are local only.
  const legacy =
    agent === null
      ? undefined
      : record(prefs[AGENTS])[JSON.stringify([connection === 'local' ? null : connection, agent])]
  const classic = agent === null && connection === 'local' && prefs[CLASSIC + '.manual'] === 'true'
  const ids = classic ? parseJson(prefs[CLASSIC] ?? '') : isJsonObject(legacy) ? legacy['ids'] : null
  const at = isJsonObject(legacy) && typeof legacy['at'] === 'number' ? legacy['at'] : 0
  const prefix = ownerKey(owner(connection, agent ?? 'default')) + '/'
  return {
    ids: isJsonArray(ids)
      ? ids.flatMap(v => (typeof v === 'string' ? [prefix + encodeURIComponent(v)] : []))
      : [],
    at,
  }
}

export const resetOrder = (services: Services, agents: readonly string[]) => {
  const { backends, prefs, t } = services
  const all = { ...record(prefs.get()[ORDER]) }
  for (const agent of t.shell === 'portal' ? agents : [null])
    all[scope(backends.connection, agent)] = { at: 0, ids: [] }
  void runAction(services, 'common.error', () => services.writePrefs({ [ORDER]: JSON.stringify(all) }))
}

/** Move only known clusters into each other's slots. New and still-paging chats, as well as
 * chats active since a Portal drag, keep their place in the server's recency order. */
type Entry = { readonly kind: 'divider' } | { readonly kind: 'row'; readonly item: ProfileSession }
export const arrangeRows = <T extends Entry>(rows: readonly T[], connection: string, saved: Saved) => {
  const entries = [...rows]
  const rank = new Map(saved.ids.map((id, index) => [id, index]))
  const sections = new Map<string, string[]>()
  const positionsById = new Map<string, number>()
  let section: string[] = []
  let positions: number[] = []
  const flush = () => {
    const sorted = positions
      .map(i => rows[i])
      .filter((row): row is T & { kind: 'row' } => row?.kind === 'row')
      .toSorted(
        (a, b) => (rank.get(rowKey(connection, a.item)) ?? 0) - (rank.get(rowKey(connection, b.item)) ?? 0),
      )
    positions.forEach((position, i) => {
      const row = sorted[i]
      if (row) entries[position] = row
    })
    positions = []
  }
  rows.forEach((entry, index) => {
    if (entry.kind === 'divider') {
      flush()
      return
    }
    const key = rowKey(connection, entry.item)
    if (rank.has(key) && (!saved.at || entry.item.session.last_active_at * 1000 <= saved.at))
      positions.push(index)
  })
  flush()
  for (const entry of entries) {
    if (entry.kind === 'divider') section = []
    else {
      const id = rowKey(connection, entry.item)
      positionsById.set(id, section.length)
      section.push(id)
      sections.set(id, section)
    }
  }
  return { entries, sections, positionsById }
}

export interface OrderHandlers {
  readonly draggable: true
  readonly 'data-order-target': 'before' | 'after' | undefined
  readonly 'aria-keyshortcuts': string
  onDragStart(event: DragEvent): void
  onDragEnd(): void
  onDragOver(event: DragEvent): void
  onDrop(event: DragEvent): void
  onKeyDown(event: KeyboardEvent): void
}

export const useSessionOrder = <T extends Entry>(rows: readonly T[], profile: string | undefined) => {
  const services = useServices()
  const { backends, prefs, clock, t } = services
  const connection = backends.connection
  const agent = t.shell === 'portal' ? (profile ?? backends.home()) : null
  const saved = orderFor(useStore(prefs), connection, agent)
  const { entries, sections, positionsById } = arrangeRows(rows, connection, saved)
  const [drag, setDrag] = useState<{ from: string; over?: string } | null>(null)
  const move = (from: string, to: string | undefined) => {
    const group = sections.get(from)
    if (!to || to === from || !group || !group.includes(to)) return
    const reordered = [...group]
    reordered.splice(group.indexOf(from), 1)
    reordered.splice(group.indexOf(to), 0, from)
    const visible = new Set(group)
    const ids = [...reordered, ...saved.ids.filter(id => !visible.has(id))]
    const at =
      agent === null
        ? 0
        : rows.reduce(
            (max, row) => (row.kind === 'row' ? Math.max(max, row.item.session.last_active_at * 1000) : max),
            clock(),
          )
    const all = { ...record(prefs.get()[ORDER]) }
    all[scope(connection, agent)] = { ids, at }
    void runAction(services, 'common.error', () => services.writePrefs({ [ORDER]: JSON.stringify(all) }))
  }
  const order = (item: ProfileSession): OrderHandlers | undefined => {
    const id = rowKey(connection, item)
    const group = sections.get(id)
    if (!group || group.length < 2) return
    const index = positionsById.get(id) ?? -1
    const accepts = drag && drag.from !== id && sections.get(drag.from) === group
    return {
      draggable: true,
      'aria-keyshortcuts': 'Alt+ArrowUp Alt+ArrowDown',
      'data-order-target':
        drag?.over === id ? (group.indexOf(drag.from) > index ? 'before' : 'after') : undefined,
      onDragStart: event => {
        event.dataTransfer.setData(TYPE, 'move')
        event.dataTransfer.effectAllowed = 'move'
        setDrag({ from: id })
      },
      onDragEnd: () => setDrag(null),
      onDragOver: event => {
        if (!accepts || !event.dataTransfer.types.includes(TYPE)) return
        event.preventDefault()
        if (drag.over !== id) setDrag({ from: drag.from, over: id })
      },
      onDrop: event => {
        if (!accepts || !event.dataTransfer.types.includes(TYPE)) return
        event.preventDefault()
        setDrag(null)
        move(drag.from, id)
      },
      onKeyDown: event => {
        if (!event.altKey || !['ArrowUp', 'ArrowDown'].includes(event.key)) return
        event.preventDefault()
        move(id, group[index + (event.key === 'ArrowUp' ? -1 : 1)])
      },
    }
  }
  return { entries, order }
}
