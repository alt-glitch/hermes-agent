/**
 * How the chat list is ordered and narrowed (main's sidebar filter menu, `filter-menu.tsx`): the
 * order (last activity, start, live state, tokens, cost), which live states show (waiting on the user, working,
 * idle), whether to browse the archive, and whether chats from messaging platforms leave it.
 * One value per window; the default is main's.
 */

import { isJsonArray, parseJson, type Session } from '@hermes/wire'
import { createStore, type ReadStore } from '../core/store'
import { messagingSource, type PlatformLabels } from '../messaging/sources'
import type { ActiveState } from '../session/statuses'

export type Grouping = 'date' | 'profile' | 'project' | 'status'
export type Ordering = 'updated' | 'created' | 'status' | 'tokens' | 'cost'
export type RowDetail = 'preview' | 'updated' | 'profile' | 'tokens' | 'cost' | 'pr'
export type LiveState = ActiveState | 'idle'
export type RowState = Exclude<LiveState, 'running'> | 'unread' | 'draft'

export interface SessionView {
  readonly grouping: Grouping
  readonly profiles: readonly string[]
  readonly cards: boolean
  readonly details: readonly RowDetail[]
  readonly ordering: Ordering
  /** Live states shown; empty: every state. */
  readonly status: readonly RowState[]
  readonly archived: boolean
  readonly hideMessaging: boolean
}

export const DEFAULT_VIEW: SessionView = {
  grouping: 'date',
  profiles: [],
  cards: false,
  details: ['preview', 'updated'],
  ordering: 'updated',
  status: [],
  archived: false,
  hideMessaging: false,
}

export const GROUPINGS: readonly Grouping[] = ['date', 'profile', 'project', 'status']
export const isGrouping = (value: string): value is Grouping => GROUPINGS.some(g => g === value)
export const ORDERINGS: readonly Ordering[] = ['updated', 'created', 'status', 'tokens', 'cost']

export const isOrdering = (value: string): value is Ordering => ORDERINGS.some(o => o === value)

export const isCustomized = (view: SessionView): boolean =>
  view.ordering !== DEFAULT_VIEW.ordering ||
  view.status.length > 0 ||
  view.archived ||
  view.hideMessaging ||
  view.cards ||
  view.details.length !== DEFAULT_VIEW.details.length ||
  DEFAULT_VIEW.details.some(item => !view.details.includes(item)) ||
  !!view.profiles.length ||
  view.grouping !== DEFAULT_VIEW.grouping

export const isMessaging = (session: Session, labels?: PlatformLabels) =>
  !!messagingSource(session.source, labels)

export const tokens = (session: Session): number => session.usage.input_tokens + session.usage.output_tokens

const key: Readonly<Record<Ordering, (session: Session) => number>> = {
  updated: session => session.last_active_at,
  created: session => session.started_at,
  // Status is live. Use recency for ties until useShownRows resolves each chat’s state.
  status: session => session.last_active_at,
  tokens,
  cost: session => session.usage.cost_usd ?? 0,
}

export const compareSessions = (view: SessionView, a: Session, b: Session) =>
  key[view.ordering](b) - key[view.ordering](a) || b.last_active_at - a.last_active_at

/** The resting Portal list keeps routine history under Routines. Pinned runs
 * have a separate shelf, and search can still find them and older archives. */
export const onChatList = (view: SessionView, session: Session) =>
  view.archived ? session.archived : !session.archived && session.source.trim().toLowerCase() !== 'cron'

/** `sessions` in the view's order (largest first, then newest activity) without the ones it hides. */
export const applyView = (
  view: SessionView,
  sessions: readonly Session[],
  labels?: PlatformLabels,
): Session[] =>
  sessions
    .filter(session => onChatList(view, session) && !(view.hideMessaging && isMessaging(session, labels)))
    .toSorted((a, b) => compareSessions(view, a, b))

/** A chat has one status. A running turn takes priority over an unread marker,
 * and either takes priority over a draft waiting in the composer. */
export const rowStatus = (state: LiveState, unread: boolean, draft: boolean): RowState => {
  if (state === 'needs-input') return state
  if (state !== 'idle') return 'working'
  if (unread) return 'unread'
  return draft ? 'draft' : 'idle'
}

const rank: Record<RowState, number> = { 'needs-input': 0, working: 1, unread: 2, draft: 3, idle: 4 }

export const statusRank = (state: LiveState, unread = false, draft = false) =>
  rank[rowStatus(state, unread, draft)]

export const showsState = (view: SessionView, state: LiveState, unread = false, draft = false): boolean =>
  view.status.length === 0 || view.status.includes(rowStatus(state, unread, draft))

type Preferences = Readonly<Record<string, string>>
const PREFIX = 'hermes.desktop.sidebar'
const DETAILS: readonly RowDetail[] = ['preview', 'updated', 'profile', 'tokens', 'cost', 'pr']
const STATES: readonly RowState[] = ['idle', 'working', 'needs-input', 'unread', 'draft']
const strings = (raw: string | undefined): string[] => {
  const items = parseJson(raw ?? '')
  return isJsonArray(items) ? items.filter((item): item is string => typeof item === 'string') : []
}

export const readView = (prefs: Preferences): SessionView => {
  const ordering = prefs[PREFIX + 'SortKey'] ?? ''
  const grouping = prefs[PREFIX + 'Grouping.allProfiles'] ?? prefs[PREFIX + 'Grouping'] ?? ''
  const states = strings(prefs[PREFIX + 'StatusFilter'])
  const details = parseJson(prefs[PREFIX + 'RowMeta'] ?? '')
  return {
    ordering: isOrdering(ordering) ? ordering : DEFAULT_VIEW.ordering,
    grouping:
      prefs[PREFIX + 'AgentsGrouped.allProfiles'] === 'true'
        ? 'project'
        : isGrouping(grouping)
          ? grouping
          : DEFAULT_VIEW.grouping,
    status: STATES.filter(state => states.includes(state)),
    profiles: strings(prefs[PREFIX + 'ProfileFilter']),
    cards: prefs[PREFIX + 'CardRows'] === 'true',
    details: isJsonArray(details) ? DETAILS.filter(item => details.includes(item)) : DEFAULT_VIEW.details,
    archived: prefs[PREFIX + 'ShowArchived'] === 'true',
    hideMessaging: prefs[PREFIX + 'HideMessaging'] === 'true',
  }
}

export const viewSettings = (view: SessionView): Preferences => ({
  [PREFIX + 'SortKey']: view.ordering,
  [PREFIX + 'Grouping.allProfiles']: view.grouping === 'project' ? 'date' : view.grouping,
  [PREFIX + 'AgentsGrouped.allProfiles']: String(view.grouping === 'project'),
  [PREFIX + 'StatusFilter']: JSON.stringify(view.status),
  [PREFIX + 'ProfileFilter']: JSON.stringify(view.profiles),
  [PREFIX + 'CardRows']: String(view.cards),
  [PREFIX + 'RowMeta']: JSON.stringify(view.details),
  [PREFIX + 'ShowArchived']: String(view.archived),
  [PREFIX + 'HideMessaging']: String(view.hideMessaging),
})

/** A window's filters survive restart in the same format as existing Desktop homes.
 * Compare serialized values so changing a single option doesn't clobber another window's choices. */
export const createSessionView = (
  window: {
    readonly prefs: ReadStore<Preferences>
    writePrefs(changes: Preferences): Promise<void>
  },
  onError: (error: unknown) => void,
) => {
  const store = createStore(readView(window.prefs.get()))
  let last = viewSettings(store.get())
  let queue = Promise.resolve()
  store.subscribe(() => {
    const next = viewSettings(store.get())
    const delta = Object.entries(next).filter(([name, value]) => value !== last[name])
    last = next
    if (delta.length) queue = queue.then(() => window.writePrefs(Object.fromEntries(delta))).catch(onError)
  })
  return store
}
