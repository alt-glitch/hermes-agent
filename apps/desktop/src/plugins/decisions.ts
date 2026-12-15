/**
 * A person's on/off choice for each built-in desktop feature that main shipped as a bundled desktop plugin (Agents
 * = `hermes-bots`, Kanban = `kanban`, Radio = `radio`), in main's own storage (`contrib/plugins-store.ts`): the key
 * `hermes.desktop.pluginDecisions.v2`, a JSON object id -> boolean, read from this machine's renderer storage, so
 * a choice made in main carries over. An absent id means no choice: the feature's own default applies (Agents on;
 * Kanban and Radio off in main). The older `hermes.desktop.disabledPlugins.v1` (a list of disabled ids) is read as
 * explicit `false`s when no v2 record exists, as main migrates it.
 */

import type { KeyValue } from '../core/kv'
import { createStore, type ReadStore } from '../core/store'

export const DECISIONS_KEY = 'hermes.desktop.pluginDecisions.v2'
export const LEGACY_DISABLED_KEY = 'hermes.desktop.disabledPlugins.v1'

/** The built-in features with a switch, by main's plugin id, with main's default. */
export const BUILT_IN_FEATURES = {
  'hermes-bots': {
    name: 'Agents',
    description:
      'Bot Mode — a one-chat-per-agent roster with avatars, routines, group chats, and bot-to-bot messaging. Ships with the app; disable here if unwanted.',
    defaultEnabled: true,
  },
  kanban: {
    name: 'Kanban',
    description:
      'Multi-agent task board — board page, sidebar entry, and a live in-flight count in the status bar.',
    defaultEnabled: false,
  },
  radio: {
    name: 'Radio',
    description: 'Free live radio with pinned stations, search, and an audio-reactive waveform.',
    defaultEnabled: false,
  },
} as const

export type BuiltInFeature = keyof typeof BUILT_IN_FEATURES

/** The features the Market lists. Radio has no build in this version yet; its stored choice is kept for it. */
export const SHOWN_FEATURES: readonly BuiltInFeature[] = ['hermes-bots', 'kanban']

const parse = (raw: string): unknown => {
  try {
    return JSON.parse(raw)
  } catch {
    return null // a damaged record reads as no choices, as in main
  }
}

/** Every explicit choice (absent = none). Values that are not booleans are not choices. */
export const readDecisions = (kv: KeyValue): Readonly<Record<string, boolean>> => {
  const raw = kv.get(DECISIONS_KEY)
  if (raw !== null) {
    const value = parse(raw)
    if (typeof value !== 'object' || value === null || Array.isArray(value)) return {}
    return Object.fromEntries(Object.entries(value).filter(([, on]) => typeof on === 'boolean'))
  }
  const legacy = kv.get(LEGACY_DISABLED_KEY)
  const disabled = legacy === null ? null : parse(legacy)
  return Array.isArray(disabled)
    ? Object.fromEntries(disabled.filter(id => typeof id === 'string').map(id => [id, false]))
    : {}
}

/** Whether each feature shows: the person's choice, else its default. */
export const activeFeatures = (kv: KeyValue): Readonly<Record<BuiltInFeature, boolean>> => {
  const chosen = readDecisions(kv)
  return {
    'hermes-bots': chosen['hermes-bots'] ?? BUILT_IN_FEATURES['hermes-bots'].defaultEnabled,
    kanban: chosen['kanban'] ?? BUILT_IN_FEATURES.kanban.defaultEnabled,
    radio: chosen['radio'] ?? BUILT_IN_FEATURES.radio.defaultEnabled,
  }
}

export interface FeatureSwitches {
  /** Follows this window's choices and other windows' (the storage they share). */
  readonly state: ReadStore<Readonly<Record<BuiltInFeature, boolean>>>
  /** Record a choice, keeping every other id's (a v1 list becomes the v2 record on the first write). */
  set(id: BuiltInFeature, enabled: boolean): void
}

export const createFeatureSwitches = (kv: KeyValue): FeatureSwitches => {
  const state = createStore(activeFeatures(kv))
  kv.subscribe(key => {
    if (key === DECISIONS_KEY || key === LEGACY_DISABLED_KEY) state.set(activeFeatures(kv))
  })
  return {
    state,
    set: (id, enabled) => {
      kv.set(DECISIONS_KEY, JSON.stringify({ ...readDecisions(kv), [id]: enabled }))
      state.set(activeFeatures(kv))
    },
  }
}
