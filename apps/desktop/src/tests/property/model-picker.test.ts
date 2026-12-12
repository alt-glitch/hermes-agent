import { expect, test } from 'bun:test'
import type { ModelCatalog } from '@hermes/wire'
import { effortKey, effortOf } from '../../model/effort'
import { memoryKeyValue } from '../../core/kv'
import { modelSections, readRecent, rememberModel } from '../../menus/model-choice'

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
