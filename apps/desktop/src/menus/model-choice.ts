/**
 * The model and reasoning effort a turn runs with: what the pills show, what their menus list,
 * and how a pick reaches the server. A pick becomes the default for new chats
 * (`models.set_default`, `config.set agent.reasoning_effort`) and, when a chat is open, that
 * chat's own setting (`sessions.update`), so the very next request uses it either way.
 */

import type { ModelCatalog, ModelChoice, SessionId } from '@hermes/wire'

import type { Services } from '../app/services'
import type { KeyValue } from '../core/kv'
import { modelParts } from '../model/labels'

export const EFFORT_KEY = 'agent.reasoning_effort'
export const DEFAULT_EFFORT = 'medium'

/** The levels the effort menu offers, low to high; `none` is Thinking off. */
export const EFFORTS = ['minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra'] as const

export type Effort = (typeof EFFORTS)[number] | 'none'

export const effortOf = (value: unknown): string =>
  typeof value === 'string' && value.trim() !== '' ? value.trim().toLowerCase() : DEFAULT_EFFORT

export interface ModelRow {
  readonly provider: string
  readonly model: string
  readonly name: string
  readonly tag: string
  readonly current: boolean
  readonly favorite: boolean
}

export interface ModelSection {
  /** A provider's name, or null for the favorites section. */
  readonly provider: string | null
  readonly rows: readonly ModelRow[]
}

const FAVORITES_KEY = 'hermes.desktop.favorite-models'

const favoriteKey = (provider: string, model: string): string => `${provider}::${model}`

/** The starred `provider::model` keys, in the order they were starred (the file main wrote). */
export const readFavorites = (kv: KeyValue): readonly string[] => {
  try {
    const parsed: unknown = JSON.parse(kv.get(FAVORITES_KEY) ?? '[]')
    return Array.isArray(parsed) ? parsed.filter((key): key is string => typeof key === 'string') : []
  } catch {
    return []
  }
}

export const toggleFavorite = (kv: KeyValue, provider: string, model: string): readonly string[] => {
  const key = favoriteKey(provider, model)
  const current = readFavorites(kv)
  const next = current.includes(key) ? current.filter(entry => entry !== key) : [...current, key]
  if (next.length === 0) kv.remove(FAVORITES_KEY)
  else kv.set(FAVORITES_KEY, JSON.stringify(next))
  return next
}

const matches = (row: ModelRow, providerName: string, needle: string): boolean =>
  needle === '' ||
  needle
    .split(/\s+/)
    .every(term => `${row.name} ${row.model} ${providerName}`.toLowerCase().includes(term))

/**
 * The menu's sections: favorites first (in starred order), then every configured provider with
 * its models, each narrowed by the query. A provider with no matching model is left out.
 */
export const modelSections = (
  catalog: ModelCatalog,
  favorites: readonly string[],
  query: string,
): readonly ModelSection[] => {
  const needle = query.trim().toLowerCase()
  const current = catalog.current
  const row = (provider: string, model: string): ModelRow => {
    const parts = modelParts(model)
    return {
      provider,
      model,
      name: parts.name,
      tag: parts.tag,
      current: current?.provider === provider && current.model === model,
      favorite: favorites.includes(favoriteKey(provider, model)),
    }
  }
  const providers = catalog.providers.filter(provider => provider.configured)
  const names = new Map(providers.map(provider => [provider.id, provider.name]))
  const starred = favorites.flatMap(key => {
    const cut = key.indexOf('::')
    const provider = key.slice(0, cut)
    const model = key.slice(cut + 2)
    const known = providers.find(p => p.id === provider)?.models.some(m => m.id === model) ?? false
    return cut > 0 && known ? [row(provider, model)] : []
  })
  const sections: ModelSection[] = []
  const favoriteRows = starred.filter(r => matches(r, names.get(r.provider) ?? '', needle))
  if (favoriteRows.length > 0) sections.push({ provider: null, rows: favoriteRows })
  for (const provider of providers) {
    const rows = provider.models
      .map(model => row(provider.id, model.id))
      .filter(r => matches(r, provider.name, needle))
    if (rows.length > 0) sections.push({ provider: provider.name, rows })
  }
  return sections
}

const openSession = (services: Services): { profile: string; session: SessionId } | null => {
  const route = services.route.get()
  if (route.kind !== 'session') return null
  return { profile: route.owner?.profile ?? services.backends.home(), session: route.session as SessionId }
}

export const chooseModel = async (services: Services, choice: ModelChoice): Promise<void> => {
  const home = services.backends.home()
  const client = await services.backends.client(home)
  const catalog = await client.call('models.set_default', { choice })
  services.models.push(home, catalog)
  const open = openSession(services)
  if (open !== null) {
    const owner = await services.backends.client(open.profile)
    await owner.call('sessions.update', { session: open.session, model: choice })
  }
}

export const chooseEffort = async (services: Services, effort: Effort): Promise<void> => {
  const home = services.backends.home()
  const client = await services.backends.client(home)
  // One key changes, so no revision: another writer's keys are not ours to guard.
  const snapshot = await client.call('config.set', { changes: { [EFFORT_KEY]: effort } })
  services.config.push(home, snapshot)
  const open = openSession(services)
  if (open !== null) {
    const owner = await services.backends.client(open.profile)
    await owner.call('sessions.update', { session: open.session, reasoning: effort })
  }
}

/** Re-read the catalog (a provider was configured elsewhere). */
export const refreshModels = (services: Services): Promise<void> => services.models.load(services.backends.home())
