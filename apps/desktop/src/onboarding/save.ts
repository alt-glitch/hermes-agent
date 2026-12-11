/**
 * Saving a provider from the key form. A pasted key goes to `.env` under its own name, and the
 * profile's model points at that provider; a local or self-hosted endpoint is config (`custom`
 * with its URL and optional key), because the runtime reads the endpoint from config, not `.env`.
 */

import type { WireClient } from '@hermes/wire'

import { KEY_OPTIONS, type KeyDraft, type OptionId } from './flow'

export const saveKey = async (client: WireClient, option: OptionId, draft: KeyDraft): Promise<void> => {
  const model = draft.model.trim()
  const value = draft.value.trim()
  if (option === 'local') {
    const key = draft.endpointKey.trim()
    await client.call('config.set', {
      changes: {
        'model.provider': 'custom',
        'model.default': model,
        'model.base_url': value,
        'model.api_key': key === '' ? null : key,
      },
    })
    return
  }
  const entry = KEY_OPTIONS.find(candidate => candidate.id === option)
  if (entry === undefined) throw new Error(`no provider ${option}`)
  await client.call('secrets.set', { name: entry.envKey, value })
  // An endpoint left from another provider would send this one's requests elsewhere.
  await client.call('config.set', {
    changes: {
      'model.provider': option,
      'model.default': model,
      'model.base_url': null,
      'model.api_key': null,
    },
  })
}
