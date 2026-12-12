/**
 * Saving a provider from the key form. A pasted key goes to `.env` under its own name, and the
 * profile's model points at that provider; a local or self-hosted endpoint is config (`custom`
 * with its URL and optional key), because the runtime reads the endpoint from config, not `.env`.
 */

import type { WireClient } from '@hermes/wire'

import { KEY_OPTIONS, type KeyDraft, type OptionId } from './flow'

const discoveredBase = (input: URL, resolved: string) => {
  const next = URL.parse(resolved)
  const path = input.pathname.replace(/\/+$/u, '')
  const alternate = path.toLowerCase().endsWith('/v1') ? path.slice(0, -3) : path + '/v1'
  if (
    !next ||
    next.origin !== input.origin ||
    next.username ||
    next.password ||
    next.search ||
    next.hash ||
    ![path, alternate].includes(next.pathname.replace(/\/+$/u, ''))
  )
    throw new Error('The discovered endpoint does not match the one entered.')
  return next.origin + next.pathname.replace(/\/+$/u, '')
}

export const saveKey = async (
  client: WireClient,
  option: OptionId,
  draft: KeyDraft,
  current: () => boolean,
): Promise<void> => {
  const hello = client.hello
  const checkOwner = () => {
    if (!hello || hello !== client.hello || !current())
      throw new Error('The connection changed during setup. Try again.')
  }
  checkOwner()
  const { revision } = await client.call('config.get', { keys: ['model.provider'] })
  checkOwner()
  const model = draft.model.trim()
  const value = draft.value.trim()
  // Legacy route names are still accepted on load. None belong to a new origin.
  const clearEndpoint = {
    provider: null,
    base_url: null,
    api_base: null,
    'model.api': null,
    'model.url': null,
    'model.baseUrl': null,
    'model.api_base': null,
    'model.apiMode': null,
    'model.transport': null,
    'model.api_key_env': null,
    'model.key_cmd': null,
    'model.keyEnv': null,
    'model.apiKeyEnv': null,
    'model.apiKey': null,
    'model.headers': null,
    'model.key_env': null,
    'model.api_mode': null,
    'model.extra_headers': null,
    'model.default_headers': null,
  }
  if (option === 'local') {
    if (!URL.canParse(value)) throw new Error('Enter a valid HTTP or HTTPS endpoint URL.')
    const url = new URL(value)
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash)
      throw new Error('Use an HTTP or HTTPS endpoint URL without embedded credentials or a query.')
    const key = draft.endpointKey.trim()
    // An explicit model also supports a host without /models, without any probe.
    const probe = model ? null : await client.call('endpoints.probe', { base_url: value, api_key: key })
    checkOwner()
    const selected = model || probe?.models[0]?.trim()
    if (!selected) throw new Error('Enter the model name to continue.')
    await client.call('config.set', {
      revision,
      changes: {
        ...clearEndpoint,
        'model.provider': 'custom',
        'model.default': selected,
        'model.base_url': probe ? discoveredBase(url, probe.base_url) : value,
        'model.api_key': key === '' ? null : key,
      },
    })
    checkOwner()
    return
  }
  const entry = KEY_OPTIONS.find(candidate => candidate.id === option)
  if (entry === undefined) throw new Error(`no provider ${option}`)
  await client.call('secrets.set', { name: entry.envKey, value })
  checkOwner()
  // An endpoint left from another provider would send this one's requests elsewhere.
  await client.call('config.set', {
    revision,
    changes: {
      ...clearEndpoint,
      'model.provider': option === 'openai' ? 'openai-api' : option,
      'model.default': model,
      'model.base_url': null,
      'model.api_key': null,
    },
  })
  checkOwner()
}
