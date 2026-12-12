/** Manual ordering is local to a window's gateway. Portal orders each agent independently.
 * A persisted id here never grants access to a chat, it only ranks already visible rows. */
import { isJsonArray, isJsonObject, parseJson, type JsonObject, type Project } from '@hermes/wire'
import { useState, type DragEvent, type KeyboardEvent } from 'react'
import { useServices, type Services } from '../app/services'
import { owner, ownerKey } from '../core/ids'
import { useStore } from '../core/react'
import { runAction } from '../menus/session-actions'
import { agentKey, AGENT_ORDER, PIN_ORDER } from './agent-list'
import { rowKey, type ProfileSession } from './every-profile'

const ORDER = 'hermes.desktop.historyOrder.v1'
const AGENTS = 'hermes.desktop.portalSidebar.agentChatOrder.v1'
const PROJECTS = 'hermes.desktop.portalSidebar.projectOrderByAgent.v1'
const PIN_TYPE = 'application/x-hermes-portal-pin'
const PROJECT_TYPE = 'application/x-hermes-portal-project'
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
  const legacy = agent === null ? undefined : record(prefs[AGENTS])[agentKey(connection, agent)]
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
  const { backends, prefs } = services
  const all = { ...record(prefs.get()[ORDER]) }
  for (const agent of agents) all[scope(backends.connection, agent)] = { at: 0, ids: [] }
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
  const { backends, prefs, clock } = services
  const connection = backends.connection
  const agent = profile ?? backends.home()
  const manual = useStore(services.sessionView, view => view.ordering === 'updated')
  const saved = orderFor(useStore(prefs), connection, agent)
  const { entries, sections, positionsById } = arrangeRows(rows, connection, saved)
  const move = (from: string, to: string | undefined, shown?: ReadonlySet<string>) => {
    const group = sections.get(from)
    if (!to || to === from || !group || !group.includes(to)) return
    const reordered = moveShown(group, from, to, shown)
    const visible = new Set(group)
    const ids = [...reordered, ...saved.ids.filter(id => !visible.has(id))]
    const at = rows.reduce(
      (max, row) => (row.kind === 'row' ? Math.max(max, row.item.session.last_active_at * 1000) : max),
      clock(),
    )
    const all = { ...record(prefs.get()[ORDER]) }
    all[scope(connection, agent)] = { ids, at }
    void runAction(services, 'common.error', () => services.writePrefs({ [ORDER]: JSON.stringify(all) }))
  }
  const handlers = useReorder(TYPE, id => sections.get(id), move)
  const order = (item: ProfileSession, shown?: ReadonlySet<string>) => {
    if (!manual) return undefined
    const key = rowKey(connection, item)
    return handlers(key, positionsById.get(key) ?? -1, shown)
  }
  return { entries: manual ? entries : rows, order }
}

/** The source takes the target's slot. Dragging down lands after the target. */
const moved = (ids: readonly string[], from: string, to: string) => {
  const next = [...ids]
  next.splice(ids.indexOf(from), 1)
  next.splice(ids.indexOf(to), 0, from)
  return next
}

/** A drag into a lifted chat changes just the visible slots. */
export function moveShown(group: readonly string[], from: string, to: string, shown?: ReadonlySet<string>) {
  if (!shown) return moved(group, from, to)
  if (!shown.has(from) || !shown.has(to)) return group
  const change = moved(
    group.filter(key => shown.has(key)),
    from,
    to,
  )
  let index = 0
  return group.map(key => (shown.has(key) ? (change[index++] ?? key) : key))
}

/** Keep hidden projects in their saved slots during a search. New projects follow
 * the stored ones in backend order. The preference key matches existing homes. */
export const projectOrder = (
  raw: string | undefined,
  connection: string,
  profile: string,
  ids: readonly string[],
) => {
  return sidebarOrder(raw, agentKey(connection, profile), ids)
}

export const sidebarOrder = (raw: string | undefined, key: string, ids: readonly string[]) => {
  const owners = record(raw)
  const previous = owners[key]
  const saved = isJsonArray(previous) ? previous.filter((id): id is string => typeof id === 'string') : []
  const all = [...new Set([...saved, ...ids])]
  const known = new Set(ids)
  const visible = all.filter(id => known.has(id))
  const change = (from: string, to: string | undefined) => {
    if (!to || to === from || !known.has(from) || !known.has(to)) return
    const next = moved(visible, from, to)
    let i = 0
    const updated = all.map(id => (known.has(id) ? (next[i++] ?? id) : id))
    return JSON.stringify({ ...owners, [key]: updated })
  }
  return { visible, change }
}

export interface SidebarOrder {
  readonly drag: OrderHandlers
  readonly up?: () => void
  readonly down?: () => void
}

export const useProjectOrder = (
  profile: string,
  groups: ReadonlyMap<Project, readonly ProfileSession[]>,
  searching: boolean,
) => {
  const { backends } = useServices()
  const rows = new Map<string, [Project, readonly ProfileSession[]]>()
  for (const [project, chats] of groups) {
    if (!searching || chats.length) rows.set(project.id, [project, chats])
  }
  const key = agentKey(backends.connection, profile)
  const ordered = useSidebarOrder(PROJECTS, PROJECT_TYPE, key, [...rows.keys()])
  return ordered.flatMap(({ id, order }) => {
    const entry = rows.get(id)
    return entry ? [{ project: entry[0], members: entry[1], projectOrder: order }] : []
  })
}

export const usePinOrder = (rows: readonly ProfileSession[], searching: boolean) => {
  const { backends, sessionView, kv } = useServices()
  const manual = useStore(sessionView, view => view.ordering === 'updated')
  const connection = backends.connection
  const all = new Map(rows.map(row => [rowKey(connection, row), row]))
  const ids = [...all.keys()]
  // Legacy pins only rank already confirmed local chats. Never turn an
  // unresolved id from another window or gateway into a pin operation.
  if (manual && connection === 'local') {
    const value = parseJson(kv.get('hermes.desktop.pinnedSessions') ?? '')
    if (isJsonArray(value)) {
      const rank = new Map(value.map((key, index) => [key, index]))
      const position = (key: string) => rank.get(all.get(key)?.session.id ?? '') ?? value.length
      ids.sort((a, b) => position(a) - position(b))
    }
  }
  const arranged = useSidebarOrder(PIN_ORDER, PIN_TYPE, connection, ids)
  if (!manual) return rows.map(row => ({ ...row, reorder: undefined }))
  return arranged.flatMap(({ id, order }) => {
    const row = all.get(id)
    return row ? [{ ...row, reorder: searching ? undefined : order?.drag }] : []
  })
}

export const useAgentOrder = (machine: string, ids: readonly string[]) =>
  useSidebarOrder(AGENT_ORDER, 'application/x-hermes-portal-agent', machine, ids)

const useSidebarOrder = (setting: string, type: string, scopeKey: string, ids: readonly string[]) => {
  const services = useServices()
  const raw = useStore(services.prefs, prefs => prefs[setting])
  const { visible, change } = sidebarOrder(raw, scopeKey, ids)
  const move = (from: string, to: string | undefined) => {
    const next = change(from, to)
    if (next)
      void runAction(services, 'common.error', () =>
        services.writePrefs({ [setting]: next }, { [setting]: raw ?? null }),
      )
  }
  const handlers = useReorder(type, id => (visible.includes(id) ? visible : undefined), move)
  return visible.map((id, index) => {
    const drag = handlers(id, index)
    const order: SidebarOrder | undefined = drag && {
      drag,
      ...(index > 0 && { up: () => move(id, visible[index - 1]) }),
      ...(index + 1 < visible.length && { down: () => move(id, visible[index + 1]) }),
    }
    return { id, order }
  })
}

const useReorder = (
  type: string,
  groupFor: (id: string) => readonly string[] | undefined,
  move: (from: string, to: string | undefined, shown?: ReadonlySet<string>) => void,
) => {
  const [drag, setDrag] = useState<{ from: string; over?: string } | null>(null)
  return (id: string, index: number, shown?: ReadonlySet<string>): OrderHandlers | undefined => {
    const group = groupFor(id)
    if (!group || group.length < 2) return
    const accepts = drag && drag.from !== id && groupFor(drag.from) === group
    return {
      draggable: true,
      'aria-keyshortcuts': 'Alt+ArrowUp Alt+ArrowDown',
      'data-order-target':
        accepts && drag.over === id ? (group.indexOf(drag.from) > index ? 'before' : 'after') : undefined,
      onDragStart: event => {
        event.stopPropagation()
        event.dataTransfer.setData(type, type === TYPE || type === PIN_TYPE ? 'move' : id)
        event.dataTransfer.effectAllowed = 'move'
        setDrag({ from: id })
      },
      onDragEnd: () => setDrag(null),
      onDragOver: event => {
        if (!accepts || !event.dataTransfer.types.includes(type)) return
        event.stopPropagation()
        event.preventDefault()
        if (drag.over !== id) setDrag({ from: drag.from, over: id })
      },
      onDrop: event => {
        if (!accepts || !event.dataTransfer.types.includes(type)) return
        event.stopPropagation()
        event.preventDefault()
        setDrag(null)
        move(drag.from, id, shown)
      },
      onKeyDown: event => {
        if (!event.altKey || !['ArrowUp', 'ArrowDown'].includes(event.key)) return
        event.preventDefault()
        const choices = shown ? group.filter(key => shown.has(key)) : group
        const at = shown ? choices.indexOf(id) : index
        move(id, choices[at + (event.key === 'ArrowUp' ? -1 : 1)], shown)
      },
    }
  }
}
