import type { Services } from '../app/services'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { appearancePrefs, modeChanges, profileMode, MODES } from '../profiles/appearance'
import { MODE_KEY } from './layout'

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

const themeOwner = (services: Services, name: string) =>
  services.backends.connection === 'local' ? name : 'default'

const chooseMode = (services: Services, profile: string, mode: string) => {
  const current = services.prefs.get()
  const changes = modeChanges(appearancePrefs(current, services.kv), themeOwner(services, profile), mode)
  void services.writePrefs(changes, { [MODES]: current[MODES] ?? null }).catch((error: unknown) => {
    services.toasts.show({ kind: 'error', message: error instanceof Error ? error.message : String(error) })
  })
}

export const useColorMode = (): [string, (mode: string) => void] => {
  const services = useServices()
  const profile = useStore(services.workspace.tabs.active, tab => tab.profile)
  const value = useStore(services.prefs, saved =>
    profileMode(appearancePrefs(saved, services.kv), themeOwner(services, profile)),
  )
  return [value, mode => chooseMode(services, profile, mode)]
}

export const toggleTheme = (services: Services) =>
  chooseMode(
    services,
    services.workspace.tabs.active.get().profile,
    services.look.get().theme === 'dark' ? 'light' : 'dark',
  )
