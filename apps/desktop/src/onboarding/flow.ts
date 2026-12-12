/**
 * Provider setup on first run: whether the window needs it, and the steps of the setup card.
 * The card shows while the profile has no usable model and the person has not chosen to set
 * one up later; saving a provider ends it by changing what the backend reports, not by a flag.
 */

import type { ModelCatalog } from '@hermes/wire'

/** A registered provider can still be missing its key. Ask about the effective route
 * before opening setup, because an explicit key or a fallback can still serve it. */
export const needsRouteCheck = (catalog: ModelCatalog): boolean => {
  const active = catalog.providers.find(provider => provider.id === catalog.current?.provider)
  return !active?.configured && active?.credential?.state !== 'cooling'
}

/** "I'll choose a provider later", remembered on this machine (main's key). */
export const SKIPPED_KEY = 'hermes-onboarding-skipped-v1'
/** Whether "Other providers" was left open (main's key). */
export const SHOW_ALL_KEY = 'hermes-onboarding-show-all-v1'

export type OptionId = 'fireworks' | 'openrouter' | 'openai' | 'gemini' | 'xai' | 'local'

/** A provider a pasted key (or, for `local`, an endpoint URL) sets up. Content from main. */
export interface KeyOption {
  readonly id: OptionId
  readonly name: string
  /** The credential's name in `.env`; `local` writes config instead. */
  readonly envKey: string
  readonly docsUrl: string
  readonly placeholder?: string
}

export const KEY_OPTIONS: readonly KeyOption[] = [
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
      readonly option: OptionId
      readonly draft: KeyDraft
      readonly saving: boolean
      readonly error: string | null
    }

export type FlowEvent =
  | { readonly type: 'toggle-all' }
  | { readonly type: 'open-key'; readonly option?: OptionId }
  | { readonly type: 'pick'; readonly option: OptionId }
  | { readonly type: 'edit'; readonly draft: Partial<KeyDraft> }
  | { readonly type: 'save' }
  | { readonly type: 'saved'; readonly error: string | null }
  | { readonly type: 'back'; readonly showAll: boolean }

const EMPTY: KeyDraft = { value: '', endpointKey: '', model: '' }

/** A local endpoint can advertise a model at Connect. Named keys need a route. */
export const canSave = (flow: Extract<Flow, { step: 'key' }>): boolean =>
  flow.draft.value.trim() !== '' && (flow.option === 'local' || flow.draft.model.trim() !== '')

export const reduceFlow = (flow: Flow, event: FlowEvent): Flow => {
  switch (event.type) {
    case 'toggle-all':
      return flow.step === 'picker' ? { step: 'picker', showAll: !flow.showAll } : flow
    case 'open-key':
      return { step: 'key', option: event.option ?? 'fireworks', draft: EMPTY, saving: false, error: null }
    case 'pick':
      return flow.step === 'key' && !flow.saving && flow.option !== event.option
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
