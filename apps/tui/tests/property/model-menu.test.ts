/** The model picker starts on the current model, marked; "no key" is said once per provider (designer #22). */
import { expect, test } from 'bun:test'
import type { ModelCatalog, ProviderEntry } from '@hermes/wire'
import { Menu } from '../../src/run/menu'

const provider = (id: string, configured: boolean, models: string[]): ProviderEntry => ({
  id,
  name: id === 'nous' ? 'Nous Portal' : 'custom',
  configured,
  auth_type: '',
  key_env: '',
  aliases: [],
  credential: null,
  models: models.map(m => ({ id: m, name: m, context_length: null, reasoning_levels: [] })),
})

test('the current model is first and marked; a provider without a key says so on one row', () => {
  const catalog: ModelCatalog = {
    current: null,
    providers: [provider('nous', false, ['a', 'b', 'c']), provider('custom', true, ['fake-model'])],
  }
  const menu = Menu.models(catalog, () => {}, null, { provider: 'custom', model: 'fake-model' })
  expect(menu.title).toBe('model · current: fake-model')
  expect(menu.items[0]).toMatchObject({ label: 'fake-model', detail: 'custom · current' })
  expect(menu.items.filter(i => i.detail.includes('(no key)'))).toHaveLength(1)
  // A current model the catalog does not list (a named endpoint's) still heads the list.
  const unlisted = Menu.models(catalog, () => {}, null, { provider: 'mine', model: 'local-llm' })
  expect(unlisted.items[0]).toMatchObject({ label: 'local-llm', detail: 'mine · current' })
})
