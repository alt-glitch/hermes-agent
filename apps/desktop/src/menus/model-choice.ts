/** One picker owner for both reads and writes, even when focus moves to a sibling pane. */
import {
  field,
  isJsonArray,
  parseJson,
  type ModelCatalog,
  type ModelChoice,
  type Session,
  type SessionId,
} from '@hermes/wire'

import { useEffect, useState } from 'react'

import type { Services } from '../app/services'
import type { KeyValue } from '../core/kv'
import { EFFORTS, effortKey, isLevel } from '../model/effort'
import { modelParts } from '../model/labels'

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
    // A model that declares no levels offers every effort (main `declaredEffortChoices`).
    levels: supported.length ? supported.filter(isLevel) : [...EFFORTS],
    // main offers the Thinking toggle unless the model says it cannot turn reasoning off.
    canDisable: supported.length === 0 || supported.includes('none'),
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
  readonly id: string | null
  /** A provider's name, or null for the favorites section. */
  readonly provider: string | null
  readonly rows: readonly ModelRow[]
}

interface Recent {
  readonly key: string
  readonly at: number
}

const RECENT_KEY = 'hermes.desktop.modelPicker.recents.v1'
const RECENT_LIMIT = 24

export const readRecent = (kv: KeyValue): readonly Recent[] => {
  const data = parseJson(kv.get(RECENT_KEY) ?? '')
  if (!isJsonArray(data)) return []
  const seen = new Set<string>()
  return data
    .flatMap(item => {
      const key = field(item, 'key')
      const at = field(item, 'at')
      if (typeof key !== 'string' || typeof at !== 'number' || seen.has(key)) return []
      seen.add(key)
      return [{ key, at }]
    })
    .toSorted((a, b) => b.at - a.at)
    .slice(0, RECENT_LIMIT)
}

export const rememberModel = (kv: KeyValue, choice: ModelChoice, at: number): void => {
  const key = favoriteKey(choice.provider, choice.model)
  const other = readRecent(kv).filter(item => item.key !== key && item.at <= at)
  kv.set(RECENT_KEY, JSON.stringify([{ key, at }, ...other].slice(0, RECENT_LIMIT)))
}

export interface ModelFilters {
  readonly provider: string | null
  readonly favoritesOnly: boolean
  readonly recent: readonly Recent[] | null
}

const FAVORITES_KEY = 'hermes.desktop.favorite-models'

const favoriteKey = (provider: string, model: string): string => `${provider}::${model}`

/** The starred `provider::model` keys, in the order they were starred (the file main wrote). */
export const readFavorites = (kv: KeyValue): readonly string[] => {
  const data = parseJson(kv.get(FAVORITES_KEY) ?? '')
  if (!isJsonArray(data)) return []
  return [...new Set(data.filter((key): key is string => typeof key === 'string' && key.length > 0))]
}

export const followPicker = (
  kv: KeyValue,
  favorites: (keys: readonly string[]) => void,
  recent: (items: readonly Recent[]) => void,
) =>
  kv.subscribe(key => {
    if (key === FAVORITES_KEY) favorites(readFavorites(kv))
    if (key === RECENT_KEY) recent(readRecent(kv))
  })

/** Another window may have already made the change shown on this button. */
export const toggleFavorite = (
  kv: KeyValue,
  provider: string,
  model: string,
  wasFavorite: boolean,
): readonly string[] => {
  const key = favoriteKey(provider, model)
  const current = readFavorites(kv)
  if (current.includes(key) !== wasFavorite) return current
  const next = wasFavorite ? current.filter(entry => entry !== key) : [...current, key]
  if (next.length === 0) kv.remove(FAVORITES_KEY)
  else kv.set(FAVORITES_KEY, JSON.stringify(next))
  return next
}

/** Provider groups the user folded in the model menu (main store/provider-collapse.ts): one
 * global presentation choice, never pruned when a profile's catalog lacks a provider. */
const COLLAPSED_KEY = 'hermes.desktop.collapsed-providers'

const readCollapsed = (kv: KeyValue): readonly string[] => {
  const data = parseJson(kv.get(COLLAPSED_KEY) ?? '')
  return isJsonArray(data) ? data.filter((id): id is string => typeof id === 'string') : []
}

/** The folded providers and a toggle. The kv reports only other windows' writes, so the toggle
 * also moves this window's copy; a heading click folds its group at once. */
export const useCollapsedProviders = (kv: KeyValue): readonly [readonly string[], (id: string) => void] => {
  const [value, setValue] = useState(() => readCollapsed(kv))
  useEffect(
    () =>
      kv.subscribe(key => {
        if (key === COLLAPSED_KEY) setValue(readCollapsed(kv))
      }),
    [kv],
  )
  const toggle = (id: string): void => {
    const current = readCollapsed(kv)
    const next = current.includes(id) ? current.filter(s => s !== id) : [...current, id]
    kv.set(COLLAPSED_KEY, JSON.stringify(next))
    setValue(next)
  }
  return [value, toggle]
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
  filters?: ModelFilters,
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
  const recent = new Map(filters?.recent?.map(({ key }, index) => [key, index]))
  const rank = (r: ModelRow) => recent.get(favoriteKey(r.provider, r.model)) ?? RECENT_LIMIT
  const starred = new Map<string, ModelRow>()
  const sections: ModelSection[] = []
  for (const provider of catalog.providers) {
    if (!provider.configured || (filters?.provider && filters.provider !== provider.id)) continue
    const rows: ModelRow[] = []
    for (const model of provider.models) {
      const item = row(provider.id, model.id)
      if (!matches(item, provider.name, needle)) continue
      if (item.favorite) starred.set(favoriteKey(provider.id, model.id), item)
      if (
        filters?.favoritesOnly &&
        !item.favorite &&
        !favorites.includes(favoriteKey(provider.id, model.id.replace(/-fast$/i, '')))
      )
        continue
      rows.push(item)
    }
    if (filters?.recent) rows.sort((a, b) => rank(a) - rank(b) || a.model.localeCompare(b.model))
    if (rows.length > 0) sections.push({ id: provider.id, provider: provider.name, rows })
  }
  if (starred.size && !filters?.favoritesOnly) {
    const rows = favorites.flatMap(key => starred.get(key) ?? [])
    sections.unshift({ id: null, provider: null, rows })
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
  const model = services.settings.config(profile).state.get().value?.values['model']
  const result = await services.settings.write(profile, effortKey(model), effort)
  if (result.status === 'failed') throw new Error(result.message)
}
