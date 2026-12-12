import type { Services } from '../app/services'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { MODE_KEY, RAIL_KEY, THEME_KEY } from './layout'

export const useProfileRail = (): boolean => {
  const { look, prefs, profiles, backends, workspace } = useServices()
  const simple = useStore(look, value => value.simple)
  const saved = useStore(prefs, values => values[RAIL_KEY] !== 'false')
  const multiple = useStore(profiles.state, state => (state.value?.profiles.length ?? 0) > 1)
  const override = useStore(workspace.layout.railOverride)
  return simple ? (override ?? (multiple || backends.connection !== 'local')) : saved
}

const store = (services: Services, key: string, value: string) => {
  void services.writePrefs({ [key]: value }).catch((error: unknown) => {
    services.toasts.show({ kind: 'error', message: error instanceof Error ? error.message : String(error) })
  })
}

export const toggleRail = (services: Services) => {
  const { look, prefs, profiles, backends, workspace } = services
  if (!look.get().simple) return store(services, RAIL_KEY, String(prefs.get()[RAIL_KEY] === 'false'))
  const multiple = (profiles.state.get().value?.profiles.length ?? 0) > 1
  workspace.layout.railOverride.update(value => !(value ?? (multiple || backends.connection !== 'local')))
}

export const toggleMode = (services: Services) =>
  store(services, MODE_KEY, services.look.get().simple ? 'advanced' : 'simple')

export const toggleTheme = (services: Services) =>
  store(services, THEME_KEY, services.look.get().theme === 'dark' ? 'light' : 'dark')
