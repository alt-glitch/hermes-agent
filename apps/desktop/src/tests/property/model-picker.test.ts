import { expect, test } from 'bun:test'
import type { ModelCatalog } from '@hermes/wire'
import { effortKey, effortOf } from '../../model/effort'
import { memoryKeyValue } from '../../core/kv'
import {
  followPicker,
  modelSections,
  readFavorites,
  readRecent,
  rememberModel,
  toggleFavorite,
} from '../../menus/model-choice'

const provider = (id: string, configured = true) => ({
  id,
  name: 'Workspace',
  configured,
  aliases: [],
  auth_type: '',
  key_env: '',
  credential: null,
  models: ['zebra', 'tiny-fast', 'tiny'].map(model => ({
    id: model,
    name: model,
    context_length: null,
    reasoning_levels: [],
  })),
})
const catalog: ModelCatalog = {
  current: { provider: 'lab', model: 'tiny' },
  providers: [provider('lab'), provider('test'), provider('unused', false)],
}

test('favorite, provider and search filters stay independent for duplicate display names', () => {
  const favorites = ['lab::tiny', 'test::zebra', 'unused::tiny']
  const filtered = modelSections(catalog, favorites, 'Tiny workspace', {
    provider: 'lab',
    favoritesOnly: true,
    recent: null,
  })
  expect(filtered.map(section => section.id)).toEqual(['lab'])
  expect(filtered[0]?.rows.map(row => row.model)).toEqual(['tiny-fast', 'tiny'])
  expect(modelSections(catalog, favorites, '').map(section => section.id)).toEqual([null, 'lab', 'test'])
})

test('recent choices preserve the curated catalog and tolerate malformed saved data', () => {
  const kv = memoryKeyValue()
  kv.set('hermes.desktop.modelPicker.recents.v1', '[null,{},{"key":"lab::zebra","at":10}]')
  rememberModel(kv, { provider: 'lab', model: 'tiny' }, 20)
  rememberModel(kv, { provider: 'lab', model: 'tiny' }, 20)
  expect(readRecent(kv)).toEqual([
    { key: 'lab::tiny', at: 20 },
    { key: 'lab::zebra', at: 10 },
  ])
  const result = modelSections(catalog, [], '', {
    provider: null,
    favoritesOnly: false,
    recent: readRecent(kv),
  })
  expect(result[0]?.rows.map(row => row.model)).toEqual(['tiny', 'zebra', 'tiny-fast'])
  expect(result[1]?.rows.map(row => row.model)).toEqual(['tiny', 'tiny-fast', 'zebra'])
  expect(catalog.providers[0]?.models[0]?.id).toBe('zebra')
})

test('an explicit model override owns draft effort even when disabled', () => {
  expect(effortKey({ reasoning_effort: false })).toBe('model.reasoning_effort')
  expect(effortKey({ reasoning_effort: null })).toBe('agent.reasoning_effort')
  expect(effortKey('legacy')).toBe('agent.reasoning_effort')
  expect(effortOf(false)).toBe('none')
  expect(effortOf({ enabled: false, effort: 'high' })).toBe('none')
  expect(effortOf({ effort: 'high' })).toBe('high')
})

test('a stale picker asking to star or unstar applies that action once and keeps other edits', () => {
  const kv = memoryKeyValue()
  toggleFavorite(kv, 'lab', 'tiny', false)
  toggleFavorite(kv, 'test', 'tiny', false)
  expect(toggleFavorite(kv, 'lab', 'tiny', false)).toEqual(['lab::tiny', 'test::tiny'])
  toggleFavorite(kv, 'lab', 'tiny', true)
  expect(toggleFavorite(kv, 'lab', 'tiny', true)).toEqual(['test::tiny'])
  expect(readFavorites(kv)).toEqual(['test::tiny'])
  toggleFavorite(kv, 'test', 'tiny', true)
  expect(kv.get('hermes.desktop.favorite-models')).toBeNull()
})

test('a malformed favorite list yields unique rows and preserves temporarily hidden providers', () => {
  const kv = memoryKeyValue()
  const key = 'hermes.desktop.favorite-models'
  kv.set(key, '["lab::tiny",null,"test::tiny","","lab::tiny",{},42,"unused::tiny"]')
  const favorites = readFavorites(kv)
  expect(modelSections(catalog, favorites, '')[0]?.rows.map(row => row.provider)).toEqual(['lab', 'test'])
  expect(favorites).toEqual(['lab::tiny', 'test::tiny', 'unused::tiny'])
  kv.set(key, '{')
  expect(readFavorites(kv)).toEqual([])
})

test('an open picker follows sibling window changes only until it closes', () => {
  const listeners = new Set<(key: string) => void>()
  const kv = {
    ...memoryKeyValue(),
    subscribe(listener: (key: string) => void) {
      listeners.add(listener)
      return () => void listeners.delete(listener)
    },
  }
  const changes: string[] = []
  const close = followPicker(
    kv,
    keys => changes.push(...keys),
    recent => changes.push(...recent.map(item => item.key)),
  )
  toggleFavorite(kv, 'test', 'tiny', false)
  rememberModel(kv, { provider: 'lab', model: 'zebra' }, 20)
  kv.set('unrelated', '1')
  for (const key of kv.keys('')) for (const listener of listeners) listener(key)
  expect(changes).toEqual(['test::tiny', 'lab::zebra'])
  close()
  expect(listeners.size).toBe(0)
})
