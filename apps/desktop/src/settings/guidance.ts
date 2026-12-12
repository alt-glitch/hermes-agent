/** The learning period belongs to this computer. The two tools are offered per active agent. */
import { field, isJsonObject, parseJson } from '@hermes/wire'
import { useEffect, useRef } from 'react'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { pick } from './store'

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

export const useGuidance = () => {
  const { prefs, writePrefs, workspace, settings, backends, clock, toasts } = useServices()
  const profile = useStore(workspace.tabs.active, tab => tab.profile)
  const attached = useStore(backends.attached(profile))
  const tips = useStore(prefs, values => values[TIPS_KEY])
  const tours = useStore(prefs, values => values[TOURS_KEY])
  const lifetime = useStore(prefs, values => values[LIFETIME_KEY])
  const writes = useRef(Promise.resolve())
  useEffect(() => {
    const check = () => {
      const current = prefs.get()
      const change = lifetimeChange(current, clock())
      if (!change) return
      // Another window may already have retired tutorials and accepted a manual opt-in.
      const expected = Object.fromEntries(Object.keys(change).map(key => [key, current[key] ?? null]))
      void writePrefs(change, expected).catch(() => undefined)
    }
    check()
    if (field(parseJson(lifetime ?? ''), 'autoDisabled') === true) return
    const timer = setInterval(check, 30_000)
    return () => clearInterval(timer)
  }, [prefs, clock, lifetime, writePrefs])

  useEffect(() => {
    if (!attached || lifetimeChange(prefs.get(), clock())) return
    const changes = explicitGuidance(tips, tours)
    if (!Object.keys(changes).length) return
    let active = true
    // A rapid second choice must land after the first write. Keep each write on the
    // gateway/profile captured here, and never dial an inactive agent merely to mirror UI.
    const push = async () => {
      if (!active) return
      const config = settings.config(profile)
      await config.load(profile)
      if (!active) return
      const saved = config.state.get().value
      if (saved && Object.entries(changes).every(([key, value]) => pick(saved.values, key) === value)) return
      const result = await settings.writeBatch(profile, changes)
      if (active && result.status === 'failed') toasts.show({ kind: 'error', message: result.message })
    }
    writes.current = writes.current.then(push).catch(error => {
      if (active)
        toasts.show({ kind: 'error', message: error instanceof Error ? error.message : String(error) })
    })
    return () => {
      active = false
    }
  }, [profile, attached, tips, tours, lifetime, prefs, clock, settings, toasts])
}
