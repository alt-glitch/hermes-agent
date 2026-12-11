/**
 * How the chat list is ordered and narrowed (main's sidebar filter menu, `filter-menu.tsx`): the
 * order (last activity, start, tokens, cost), which live states show (waiting on the user, working,
 * idle), whether archived chats join the list, and whether chats from messaging platforms leave it.
 * One value per window; the default is main's.
 */

import type { Session } from '@hermes/wire'

export type Ordering = 'updated' | 'created' | 'tokens' | 'cost'
export type RowState = 'needs-input' | 'working' | 'idle'

export interface SessionView {
  readonly ordering: Ordering
  /** Live states shown; empty: every state. */
  readonly status: readonly RowState[]
  readonly archived: boolean
  readonly hideMessaging: boolean
}

export const DEFAULT_VIEW: SessionView = {
  ordering: 'updated',
  status: [],
  archived: false,
  hideMessaging: false,
}

export const ORDERINGS: readonly Ordering[] = ['updated', 'created', 'tokens', 'cost']

export const isOrdering = (value: string): value is Ordering => ORDERINGS.some(o => o === value)

export const isCustomized = (view: SessionView): boolean =>
  view.ordering !== DEFAULT_VIEW.ordering || view.status.length > 0 || view.archived || view.hideMessaging

/** Sources a person reaches Hermes through on this machine; any other is a messaging platform. */
const LOCAL_SOURCES: ReadonlySet<string> = new Set([
  'desktop',
  'cli',
  'tui',
  'acp',
  'api',
  'cron',
  'webhook',
  '',
])

export const isMessaging = (session: Session): boolean => !LOCAL_SOURCES.has(session.source)

const tokens = (session: Session): number => session.usage.input_tokens + session.usage.output_tokens

const key: Readonly<Record<Ordering, (session: Session) => number>> = {
  updated: session => session.last_active_at,
  created: session => session.started_at,
  tokens,
  cost: session => session.usage.cost_usd ?? 0,
}

/** `sessions` in the view's order (largest first, then newest activity) without the ones it hides. */
export const applyView = (view: SessionView, sessions: readonly Session[]): Session[] =>
  sessions
    .filter(session => !(view.hideMessaging && isMessaging(session)))
    .toSorted((a, b) => key[view.ordering](b) - key[view.ordering](a) || b.last_active_at - a.last_active_at)

export const showsState = (view: SessionView, state: RowState): boolean =>
  view.status.length === 0 || view.status.includes(state)
