/** One picker owner for both reads and writes, even when focus moves to a sibling pane. */
import {
  isJsonObject,
  type Json,
  type ModelCatalog,
  type ModelChoice,
  type Session,
  type SessionId,
} from '@hermes/wire'

import type { Services } from '../app/services'
import type { KeyValue } from '../core/kv'
import { modelParts } from '../model/labels'

export const EFFORT_KEY = 'agent.reasoning_effort'
const EFFORTS = ['minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra'] as const
type Level = (typeof EFFORTS)[number]
const isLevel = (level: string): level is Level => EFFORTS.some(name => name === level)

export const effortOf = (value: Json | undefined): string => {
  if (isJsonObject(value)) {
    if (value['enabled'] === false) return 'none'
    value = value['effort']
  }
  const level = String(value ?? '')
    .trim()
    .toLowerCase()
  if (['false', 'none', 'disabled'].includes(level)) return 'none'
  return isLevel(level) ? level : 'medium'
}

export const modelSelection = (
  catalog: ModelCatalog | null,
  header: Session | null,
  defaultEffort: string,
) => {
  const current = header?.model
    ? { model: header.model, provider: header.provider || catalog?.current?.provider || '' }
    : (catalog?.current ?? null)
  const provider = catalog?.providers.find(
    p => p.id === current?.provider || p.aliases.includes(current?.provider ?? ''),
  )
  const supported = provider?.models.find(m => m.id === current?.model)?.reasoning_levels ?? []
  return {
    current,
    catalog: catalog && { ...catalog, current },
    effort: header?.reasoning ?? defaultEffort,
    pinned: header !== null && header.reasoning !== null,
    levels: supported.filter(isLevel),
    canDisable: supported.includes('none'),
  }
}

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
  needle.split(/\s+/).every(term => `${row.name} ${row.model} ${providerName}`.toLowerCase().includes(term))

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

interface PickerTarget {
  readonly profile: string
  readonly session: SessionId | null
}

export const chooseModel = async (
  services: Services,
  { profile, session }: PickerTarget,
  choice: ModelChoice,
): Promise<void> => {
  const client = await services.backends.client(profile)
  if (session !== null) {
    await client.call('sessions.update', { session, model: choice })
    return
  }
  const catalog = await client.call('models.set_default', { choice })
  services.modelCatalog(profile).push(profile, catalog)
  await services.settings.config(profile).load(profile)
}

export const chooseEffort = async (
  services: Services,
  { profile, session }: PickerTarget,
  effort: string,
): Promise<void> => {
  if (session !== null) {
    const client = await services.backends.client(profile)
    await client.call('sessions.update', { session, reasoning: effort })
    return
  }
  const result = await services.settings.write(profile, EFFORT_KEY, effort)
  if (result.status === 'failed') throw new Error(result.message)
}
