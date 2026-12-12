/**
 * Where in settings the user is: the tab (`?tab=`) and the sub-page (`?page=`), parsed once from
 * the route's query. These names are in users' saved links and deep links, so they are kept as
 * they were, including the `connections` alias of `gateway`.
 */

import type { Route } from '../app/routes'
import { appearanceField, type SettingId } from './targets'

export const SETTINGS_TABS = [
  'config:model',
  'config:chat',
  'config:appearance',
  'config:workspace',
  'config:safety',
  'config:browser',
  'config:memory',
  'config:voice',
  'config:advanced',
  'providers',
  'gateway',
  'web-access',
  'keybinds',
  'keys',
  'vault',
  'notifications',
  'billing',
  'usage',
  'system',
  'sessions',
  'backup',
  'plugins',
  'about',
] as const

export type SettingsTab = (typeof SETTINGS_TABS)[number]

export type SettingsView = SettingsTab | 'home'

const TAB_SET: ReadonlySet<string> = new Set(SETTINGS_TABS)
const ALIASES = new Map<string, SettingsTab>([
  ['connections', 'gateway'],
  ['appearance', 'config:appearance'],
])

/**
 * Main keeps three tabs' sub-views in their own parameter (`index.tsx` `useRouteEnumParam`):
 * Providers `pview`, Tools & Keys `kview`, Billing `bview`; every other tab uses `page`.
 */
const SUBVIEW_PARAMS: Partial<Record<SettingsTab, 'pview' | 'kview' | 'bview'>> = {
  providers: 'pview',
  keys: 'kview',
  billing: 'bview',
}

const pageParam = (tab: SettingsTab): string => SUBVIEW_PARAMS[tab] ?? 'page'

export interface SettingsPlace {
  readonly view: SettingsView
  /** The sub-page id the link named, if any; the page decides what an unknown one means. */
  readonly page: string | null
  readonly setting?: SettingId
}

export const parsePlace = (query: Readonly<Record<string, string>>): SettingsPlace => {
  const raw = query['tab'] ?? ''
  const tab = ALIASES.get(raw) ?? (TAB_SET.has(raw) ? (raw as SettingsTab) : null)
  if (tab === 'config:appearance') {
    const setting = appearanceField(query['setting'])
    if (setting) return { view: tab, page: 'general', setting }
  }
  if (tab !== null) return { view: tab, page: query[pageParam(tab)] ?? query['page'] ?? null }
  return { view: 'home', page: null }
}

export const settingsRoute = (view: SettingsView, page?: string | null): Extract<Route, { kind: 'page' }> => {
  const query: Record<string, string> = {}
  if (view === 'home') return { kind: 'page', page: 'settings', query }
  query['tab'] = view
  if (page !== undefined && page !== null) query[pageParam(view)] = page
  return { kind: 'page', page: 'settings', query }
}
