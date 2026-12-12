/** Only loose, stored branch groups share the space left under each agent.
 * Project rows, pinned chats and provisional drafts have their own space. */
import type { SessionId } from '@hermes/wire'
import type { Statuses } from '../session/statuses'
import type { BranchGroup } from './branches'

export const BASE_CHATS = 3
export const CHAT_STEP = 10
export const moreChats = (remaining: number) => (remaining <= 12 ? remaining : CHAT_STEP)

type Agent = { readonly name: string; readonly count: number; readonly more: boolean }

/** Divide any spare rows evenly, giving the active agent first choice. */
export function chatLimits(rows: number, agents: readonly Agent[], active: string) {
  const limits = new Map<string, number>()
  const waiting = []
  for (const agent of agents) {
    const { name, count, more } = agent
    limits.set(name, BASE_CHATS)
    rows -= Math.min(count, BASE_CHATS)
    if (count > BASE_CHATS || more) rows--
    if (count > BASE_CHATS) {
      if (name === active) waiting.unshift(agent)
      else waiting.push(agent)
    }
  }
  while (rows > 0) {
    let used = 0
    for (const { name, count } of waiting) {
      const limit = limits.get(name) ?? BASE_CHATS
      if (limit >= count) continue
      limits.set(name, limit + 1)
      used++
      if (--rows === 0) break
    }
    if (!used) break
  }
  // One last row occupies the same space as its Show more button.
  for (const { name, count } of waiting) if (limits.get(name) === count - 1) limits.set(name, count)
  return limits
}

export type Visits = { readonly held: SessionId | null; readonly recent: readonly SessionId[] }

/** Opening a chat beyond the fold keeps it in place after moving on. Show
 * less clears those visits without counting the current selection again. */
export function visits(previous: Visits, opened: SessionId | null, beyond: ReadonlySet<SessionId>): Visits {
  const held = opened === previous.held ? opened : null
  const recent = new Set(previous.recent)
  if (opened && !held) {
    recent.delete(opened)
    const newest = [opened, ...recent].filter(id => beyond.has(id)).slice(0, 2)
    return { held, recent: newest }
  }
  return { held, recent: previous.recent.filter(id => beyond.has(id)) }
}

export const chatSelection = (group: BranchGroup, selected: SessionId | null) =>
  group.item.session.id === selected || group.branches.some(row => row.session.id === selected)

export function visibleChats(
  rows: readonly BranchGroup[],
  limit: number,
  opened: SessionId | null,
  visited: readonly SessionId[],
  live: Statuses,
  now: number,
) {
  const shown = new Set<SessionId>()
  let unread = 0
  for (const [index, group] of rows.entries()) {
    const id = group.item.session.id
    if (index < limit || id === opened || visited.includes(id)) {
      shown.add(id)
      continue
    }
    const members = [group.item, ...group.branches]
    if (members.some(({ session }) => live.has(session.id))) shown.add(id)
    else if (
      unread < 2 &&
      members.some(
        ({ session }) =>
          session.unread &&
          (session.last_active_at <= 0 || now - session.last_active_at * 1000 <= 86_400_000),
      )
    ) {
      shown.add(id)
      unread++
    }
  }
  return shown
}
