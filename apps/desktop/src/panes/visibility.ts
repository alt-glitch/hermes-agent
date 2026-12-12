import type { Services } from '../app/services'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { MODE_KEY, THEME_KEY } from './layout'

const COLLAPSED = 'hermes.desktop.globalNavCollapsed.v1'
export const RAIL_WIDTH = 'hermes.desktop.globalNavWidth.v1'

// An explicit Portal setting wins over a migrated profile rail preference.
const expanded = (values: Readonly<Record<string, string>>) =>
  values[COLLAPSED] === undefined
    ? values['hermes.desktop.profileRailVisible'] !== 'false'
    : values[COLLAPSED] !== 'true'

export const useProfileRail = (): boolean => {
  return useStore(useServices().prefs, expanded)
}

const store = (services: Services, values: Record<string, string>) => {
  void services.writePrefs(values).catch((error: unknown) => {
    services.toasts.show({ kind: 'error', message: error instanceof Error ? error.message : String(error) })
  })
}

export const toggleRail = (services: Services) =>
  store(services, { [COLLAPSED]: String(expanded(services.prefs.get())) })

export const setRailWidth = (services: Services, width: number | null) =>
  store(
    services,
    width === null ? { [COLLAPSED]: 'true' } : { [COLLAPSED]: 'false', [RAIL_WIDTH]: String(width) },
  )

export const toggleMode = (services: Services) =>
  store(services, { [MODE_KEY]: services.look.get().simple ? 'advanced' : 'simple' })

export const toggleTheme = (services: Services) =>
  store(services, { [THEME_KEY]: services.look.get().theme === 'dark' ? 'light' : 'dark' })
