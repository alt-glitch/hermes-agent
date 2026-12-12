/** The learning period belongs to this computer. The two tools are offered per active agent. */
import { field, isJsonArray, isJsonObject, parseJson } from '@hermes/wire'

export const TOURS_KEY = 'hermes.desktop.tours.v1'
export const TIPS_KEY = 'hermes.desktop.tips.rotation.v1'
export const RETIRED_KEY = 'hermes.desktop.tips.retired.v1'
export const SHOWN_KEY = 'hermes.desktop.tips.shownAt.v1'
export const LIFETIME_KEY = 'hermes.desktop.tutorials.lifetime.v1'
const MONTH = 30 * 24 * 60 * 60_000

type Prefs = Readonly<Record<string, string>>
export const guidanceChoice = (on: boolean) => ({ [TIPS_KEY]: String(on), [TOURS_KEY]: String(on) })

/** Upgrade older installations using the first sighting. Once expired, a later opt-in must stick. */
export const lifetimeChange = (prefs: Prefs, now: number): Prefs | undefined => {
  const stored = parseJson(prefs[LIFETIME_KEY] ?? '')
  if (field(stored, 'autoDisabled') === true) return
  const start = field(stored, 'startedAt')
  const known = typeof start === 'number' && start > 0 && start <= now
  let startedAt = known ? start : now
  if (!known) {
    const shown = parseJson(prefs[SHOWN_KEY] ?? '')
    if (isJsonObject(shown))
      for (const date of Object.values(shown))
        if (typeof date === 'number' && date > 0 && date < startedAt) startedAt = date
  }
  const autoDisabled = now - startedAt >= MONTH
  if (known && !autoDisabled) return
  return {
    [LIFETIME_KEY]: JSON.stringify({ startedAt, autoDisabled }),
    ...(autoDisabled && guidanceChoice(false)),
  }
}

/** Silence on a new install leaves a hand-edited config.yaml alone. */
export const explicitGuidance = (tips?: string, tours?: string) => {
  const changes: Record<string, boolean> = {}
  if (tips === 'true' || tips === 'false') changes['display.in_app_tips'] = tips === 'true'
  if (tours === 'true' || tours === 'false') changes['display.in_app_tours'] = tours === 'true'
  return changes
}

export const retiredTips = (raw: string | undefined) => {
  const ids = parseJson(raw ?? '')
  return isJsonArray(ids) ? ids.filter(id => typeof id === 'string') : []
}

export const spentCount = (retired: string | undefined, shown: string | undefined) => {
  const ledger = parseJson(shown ?? '')
  const seen = new Set(retiredTips(retired))
  if (isJsonObject(ledger))
    for (const [id, when] of Object.entries(ledger)) if (typeof when === 'number' && when > 0) seen.add(id)
  return seen.size
}

export const resetTips = {
  [RETIRED_KEY]: null,
  [SHOWN_KEY]: null,
  'hermes.desktop.tips.last.v1': null,
  'hermes.desktop.tips.next.v1': null,
}
