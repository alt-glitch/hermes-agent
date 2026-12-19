/**
 * Provider setup on first run: whether the window needs it, and the steps of the setup card.
 * The card shows while the profile has no usable model and the person has not chosen to set
 * one up later; saving a provider ends it by changing what the backend reports, not by a flag.
 */

import type { ModelCatalog, ProviderEntry } from '@hermes/wire'

/** A registered provider can still be missing its key. Ask about the effective route
 * before opening setup, because an explicit key or a fallback can still serve it. */
/** The first-run setup card: not known yet (catalog or runtime check pending), on screen, or settled. */
export type SetupPhase = 'unknown' | 'shown' | 'settled'

export const needsRouteCheck = (catalog: ModelCatalog): boolean => {
  const active = catalog.providers.find(provider => provider.id === catalog.current?.provider)
  return !active?.configured && active?.credential?.state !== 'cooling'
}

/** "I'll choose a provider later", remembered on this machine (main's key). */
export const SKIPPED_KEY = 'hermes-onboarding-skipped-v1'
/** Whether "Other providers" was left open (main's key). */
export const SHOW_ALL_KEY = 'hermes-onboarding-show-all-v1'

type Featured = 'fireworks' | 'openrouter' | 'openai' | 'gemini' | 'xai' | 'local'

/** A provider a pasted key (or, for `local`, an endpoint URL) sets up. Content from main. */
interface FeaturedOption {
  readonly id: Featured
  readonly name: string
  /** The credential's name in `.env`; `local` writes config instead. */
  readonly envKey: string
  readonly docsUrl: string
  readonly placeholder?: string
}

const KEY_OPTIONS: readonly FeaturedOption[] = [
  {
    id: 'fireworks',
    name: 'Fireworks AI',
    envKey: 'FIREWORKS_API_KEY',
    docsUrl: 'https://app.fireworks.ai/settings/users/api-keys',
  },
  {
    id: 'openrouter',
    name: 'OpenRouter',
    envKey: 'OPENROUTER_API_KEY',
    docsUrl: 'https://openrouter.ai/keys',
  },
  { id: 'openai', name: 'OpenAI', envKey: 'OPENAI_API_KEY', docsUrl: 'https://platform.openai.com/api-keys' },
  {
    id: 'gemini',
    name: 'Google Gemini',
    envKey: 'GEMINI_API_KEY',
    docsUrl: 'https://aistudio.google.com/app/apikey',
  },
  { id: 'xai', name: 'xAI Grok', envKey: 'XAI_API_KEY', docsUrl: 'https://console.x.ai/' },
  {
    id: 'local',
    name: 'Local / custom endpoint',
    envKey: 'OPENAI_BASE_URL',
    docsUrl: 'https://github.com/NousResearch/hermes-agent#bring-your-own-endpoint',
    placeholder: 'http://127.0.0.1:8000/v1',
  },
]

export interface KeyOption {
  readonly id: Featured | 'catalog'
  readonly provider: string
  readonly envKey: string
  readonly name: string
  readonly models: readonly string[]
  readonly docsUrl?: string
  readonly placeholder?: string
}

/** On save, an implicit model must still be offered by the selected route.
 * A typed model may be absent from the advertised list. */
export const sameOption = (selected: KeyOption, available: KeyOption, draft?: KeyDraft): boolean =>
  selected.provider === available.provider &&
  selected.envKey === available.envKey &&
  (!draft ||
    draft.model.trim() !== '' ||
    selected.id === 'local' ||
    (selected.models[0] !== undefined && available.models.includes(selected.models[0])))

const models = (row?: ProviderEntry) => [...new Set(row?.models.map(item => item.id.trim()).filter(Boolean))]

/** Keep the six familiar cards first. A catalog alias sharing a key does not
 * supply models to the route that owns the first card. */
export const keyOptions = (providers: readonly ProviderEntry[]): readonly KeyOption[] => {
  const eligible = providers.filter(
    row =>
      (!row.auth_type || row.auth_type === 'api_key') &&
      /^[a-z0-9][a-z0-9_-]*$/iu.test(row.id) &&
      row.id !== 'custom' &&
      row.id !== 'local' &&
      /^[A-Z][A-Z0-9_]*_(?:KEY|TOKEN)$/u.test(row.key_env),
  )
  const featured: KeyOption[] = []
  for (const option of KEY_OPTIONS) {
    const provider = option.id === 'openai' ? 'openai-api' : option.id
    const row = eligible.find(item => item.key_env === option.envKey && item.id === provider)
    featured.push({ ...option, provider, models: models(row) })
  }
  const seen = new Set(featured.map(option => option.envKey))
  const routes = new Set<string>(featured.map(option => option.provider))
  const others: KeyOption[] = []
  for (const row of eligible) {
    if (seen.has(row.key_env) || routes.has(row.id)) continue
    seen.add(row.key_env)
    routes.add(row.id)
    others.push({
      id: 'catalog',
      provider: row.id,
      envKey: row.key_env,
      name: row.name || row.id,
      models: models(row),
    })
  }
  return [...featured, ...others.toSorted((a, b) => a.name.localeCompare(b.name))]
}

/** What the person typed into the key form. */
export interface KeyDraft {
  /** The key, or the endpoint URL for `local`. */
  readonly value: string
  /** `local` only: the endpoint's own key, if it needs one. */
  readonly endpointKey: string
  readonly model: string
}

export type Flow =
  | { readonly step: 'picker'; readonly showAll: boolean }
  | {
      readonly step: 'key'
      readonly option: KeyOption
      readonly draft: KeyDraft
      readonly saving: boolean
      readonly error: string | null
    }

export type FlowEvent =
  | { readonly type: 'toggle-all' }
  | { readonly type: 'open-key'; readonly option: KeyOption }
  | { readonly type: 'pick'; readonly option: KeyOption }
  | { readonly type: 'edit'; readonly draft: Partial<KeyDraft> }
  | { readonly type: 'save' }
  | { readonly type: 'saved'; readonly error: string | null }
  | { readonly type: 'back'; readonly showAll: boolean }

const EMPTY: KeyDraft = { value: '', endpointKey: '', model: '' }

/** A local endpoint can advertise a model at Connect. Named keys need a route. */
export const canSave = (flow: Extract<Flow, { step: 'key' }>): boolean =>
  flow.draft.value.trim() !== '' &&
  (flow.option.id === 'local' || flow.option.models.length > 0 || flow.draft.model.trim() !== '')

export const reduceFlow = (flow: Flow, event: FlowEvent): Flow => {
  switch (event.type) {
    case 'toggle-all':
      return flow.step === 'picker' ? { step: 'picker', showAll: !flow.showAll } : flow
    case 'open-key':
      return { step: 'key', option: event.option, draft: EMPTY, saving: false, error: null }
    case 'pick':
      return flow.step === 'key' && !flow.saving && !sameOption(flow.option, event.option)
        ? { ...flow, option: event.option, draft: EMPTY, error: null }
        : flow
    case 'edit':
      return flow.step === 'key' && !flow.saving
        ? { ...flow, draft: { ...flow.draft, ...event.draft }, error: null }
        : flow
    case 'save':
      return flow.step === 'key' && !flow.saving && canSave(flow)
        ? { ...flow, saving: true, error: null }
        : flow
    case 'saved':
      return flow.step === 'key' && flow.saving ? { ...flow, saving: false, error: event.error } : flow
    case 'back':
      return flow.step === 'picker' || flow.saving ? flow : { step: 'picker', showAll: event.showAll }
  }
}
