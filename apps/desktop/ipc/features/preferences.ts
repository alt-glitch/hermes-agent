/**
 * The machine's UI preferences (`ui-preferences.json` beside the root Hermes home), shared by
 * every window and by the web app on this machine. Values are strings (often JSON); keys start
 * with `hermes.desktop.`, `hermes-desktop-` or `hermes-onboarding-`.
 *
 * A change may name, per key, the value the window last saw (`base`). When another writer stored
 * something else meanwhile, main rebases the change onto it (`main/preferences-merge.ts`, as
 * `main` does): items and fields the other writer added to a JSON list or record stay, so an
 * edit made on a stale view never drops another window's (T18). A scalar is the writer's choice.
 * A change without `base` sets the value outright; send `base` for every JSON list or record.
 */

import * as s from '../schema.ts'
import { invoke, out, push } from '../define.ts'

export interface PreferencesSnapshot {
  /** One store's lifetime: a store that was deleted or unreadable starts a new generation. */
  readonly generation: string
  readonly revision: number
  readonly values: Readonly<Record<string, string>>
}

export interface PreferencesWritten {
  readonly snapshot: PreferencesSnapshot
  /** Whether the store changed (a new revision); false when every change was a no-op. */
  readonly changed: boolean
}

export const PREFERENCE_KEY = /^(hermes\.desktop\.|hermes-desktop-|hermes-onboarding-)/
const key = s.string({ min: 1, max: 256, pattern: PREFERENCE_KEY })
const value = s.nullable(s.string({ max: 256 * 1024 }))

export const preferencesChannels = {
  'prefs.read': invoke(s.none, out<PreferencesSnapshot>()),
  'prefs.write': invoke(
    s.object({
      changes: s.array(s.object({ key, value, base: s.optional(value), expected: s.optional(value) }), {
        max: 512,
      }),
      /** A window's first contact with a generation: only add keys the store lacks. */
      seed: s.optional(s.boolean),
    }),
    out<PreferencesWritten>(),
  ),
  'prefs.changed': push(out<PreferencesSnapshot>()),
} as const
