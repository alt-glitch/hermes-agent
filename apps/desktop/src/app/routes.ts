/**
 * Where the app is: one `Route` value parsed once from the location hash (`#/settings?tab=...`)
 * and printed back by one formatter. Paths and their query keys are what users bookmark and what
 * deep links name, so they are kept exactly as they were.
 */

import { isId, type SessionId } from '@hermes/wire'
import { derive, type ReadStore } from '../core/store'

export const PAGES = [
  'settings',
  'command-center',
  'session-import',
  'connections',
  'capabilities',
  'messaging',
  'webhooks',
  'artifacts',
  'cron',
  'inbox',
  'groups',
  'profiles',
  'agents',
  'starmap',
  'design-system',
  'move-to-cloud',
  'kanban',
] as const

export type Page = (typeof PAGES)[number]

/**
 * Where a page draws in the portal shell (main: `isOverlayView`, and the Chats panel collapsed
 * beside any page that is not a chat, `contrib/surfaces.tsx` SidebarSurface):
 * - `overlay`: a card over the shell, with its own close control;
 * - `frame`: the page fills the frame beside the rail, without the Chats panel or the tab strip;
 * - `chat`: a chat-like page drawn in the conversation pane, beside the Chats panel.
 */
export type Placement = 'overlay' | 'frame' | 'chat'

const PLACEMENT: Readonly<Record<Page, Placement>> = {
  settings: 'overlay',
  'command-center': 'overlay',
  'session-import': 'overlay',
  connections: 'frame',
  capabilities: 'frame',
  messaging: 'frame',
  webhooks: 'overlay',
  artifacts: 'overlay',
  cron: 'overlay',
  inbox: 'frame',
  groups: 'chat',
  profiles: 'overlay',
  agents: 'overlay',
  starmap: 'overlay',
  'design-system': 'frame',
  'move-to-cloud': 'frame',
  kanban: 'frame',
}

export const placementOf = (page: Page): Placement => PLACEMENT[page]

/** Pages drawn as a card over the shell rather than inside the workspace. */
export const OVERLAY_PAGES: ReadonlySet<Page> = new Set(PAGES.filter(page => PLACEMENT[page] === 'overlay'))

/** Who owns a session when it is not the default local profile. */
export interface Owner {
  readonly connection: string
  readonly profile: string
}

export type Route =
  | { readonly kind: 'new-chat' }
  | { readonly kind: 'session'; readonly session: SessionId; readonly owner: Owner | null }
  | { readonly kind: 'page'; readonly page: Page; readonly query: Readonly<Record<string, string>> }
  /** A path a plugin registered; shown by the plugin host. */
  | { readonly kind: 'extension'; readonly path: string }

const PAGE_SET: ReadonlySet<string> = new Set(PAGES)

const isPage = (segment: string): segment is Page => PAGE_SET.has(segment)

const ownerFrom = (params: URLSearchParams): Owner | null => {
  const connection = params.get('connection')?.trim() ?? ''
  const profile = params.get('profile')?.trim() ?? ''
  if (connection !== '' && connection !== 'local') return { connection, profile: profile || 'default' }
  if (profile !== '') return { connection: 'local', profile }
  return null
}

/** Parse a hash (with or without `#`). Anything unknown lands on a new chat. */
export const parseRoute = (hash: string, extensions: ReadonlySet<string> = new Set()): Route => {
  const raw = hash.replace(/^#/, '') || '/'
  const cut = raw.indexOf('?')
  const path = cut === -1 ? raw : raw.slice(0, cut)
  const params = new URLSearchParams(cut === -1 ? '' : raw.slice(cut + 1))
  if (path === '/' || path === '/new') return { kind: 'new-chat' }
  if (
    extensions.has(path) ||
    /^\/plugins\/[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}\/[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}$/.test(path)
  )
    return { kind: 'extension', path }
  const segment = path.slice(1)
  if (isPage(segment)) return { kind: 'page', page: segment, query: Object.fromEntries(params) }
  const legacy = /^\/sessions\/([^/]+)$/.exec(path)
  const id = legacy?.[1] ?? (path.startsWith('/') && !segment.includes('/') ? segment : '')
  if (id === '') return { kind: 'new-chat' }
  let decoded: string
  try {
    decoded = decodeURIComponent(id)
  } catch {
    return { kind: 'new-chat' }
  }
  // A location is outside data: only text that can be a session id names one.
  return isId('SessionId', decoded)
    ? { kind: 'session', session: decoded, owner: ownerFrom(params) }
    : { kind: 'new-chat' }
}

/** The hash path for a route (without `#`). */
export const formatRoute = (route: Route): string => {
  switch (route.kind) {
    case 'new-chat':
      return '/'
    case 'extension':
      return route.path
    case 'page': {
      const query = new URLSearchParams(route.query).toString()
      return query === '' ? `/${route.page}` : `/${route.page}?${query}`
    }
    case 'session': {
      // A session named like a page (`settings`) or `new` keeps the long form, or it would print
      // as that page and come back as one (T22: found by the any-hash property, `/sessions/settings`).
      const id = encodeURIComponent(route.session)
      const named = isPage(route.session) || route.session === 'new' || route.session === 'sessions'
      const base = named ? `/sessions/${id}` : `/${id}`
      const owner = route.owner
      if (owner === null) return base
      if (owner.connection !== 'local')
        return `${base}?${new URLSearchParams({ connection: owner.connection, profile: owner.profile })}`
      return `${base}?${new URLSearchParams({ profile: owner.profile })}`
    }
  }
}

/** Which rail destination a route belongs to. */
export type Area = 'chat' | Page | 'extension'

export const areaOf = (route: Route): Area =>
  route.kind === 'page' ? route.page : route.kind === 'extension' ? 'extension' : 'chat'

interface Navigation {
  readonly route: ReadStore<Route>
  navigate(route: Route): void
}

/** An old window hash must never resume a session on another machine. An unqualified
 * link opens on the current machine. New remote links always name their owner. */
export const scopedNavigation = (window: Navigation, connection: string, home: string): Navigation => ({
  route: derive(window.route, (route): Route =>
    route.kind === 'session' && route.owner !== null && route.owner.connection !== connection
      ? { kind: 'new-chat' }
      : route,
  ),
  navigate: route => {
    if (route.kind !== 'session') return window.navigate(route)
    if (route.owner !== null && route.owner.connection !== connection) return
    if (route.owner !== null || connection === 'local') return window.navigate(route)
    window.navigate({ ...route, owner: { connection, profile: home } })
  },
})
