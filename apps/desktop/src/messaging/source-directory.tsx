import { createContext, useContext, useEffect, useMemo, type ReactNode } from 'react'
import { useServices } from '../app/services'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import { platformDirectory } from './sources'

const Sources = createContext({ ...platformDirectory([]), inspect: (): void => {} })

export const useSources = () => useContext(Sources)

/** The directory belongs to this window's gateway. Only read the primary connection.
 * Resolve configured but stopped adapters when the user opens Filters. */
export const SourceDirectory = ({ children }: { readonly children: ReactNode }) => {
  const { backends } = useServices()
  const connected = useStore(backends.connected)
  const live = useMemo(
    () =>
      createResource(async () => {
        const { platforms } = await (await backends.client()).call('gateway.status')
        return platforms.map(row => ({ name: row.name, enabled: row.state !== 'disabled' }))
      }),
    [backends],
  )
  const settings = useMemo(
    () =>
      createResource(async () => {
        const { channels } = await (await backends.client()).call('messaging.list')
        return channels.map(row => ({
          name: row.platform,
          label: row.label,
          enabled: row.configured && row.enabled,
        }))
      }),
    [backends],
  )
  useEffect(() => {
    if (connected) void live.load(backends.home())
  }, [connected, live, backends])
  const active = useStore(live.state, state => state.value)
  const configured = useStore(settings.state, state => state.value)
  const sources = useMemo(
    () => ({
      ...platformDirectory([...(active ?? []), ...(configured ?? [])]),
      inspect: () => {
        if (connected) void settings.load(backends.home())
      },
    }),
    [active, configured, settings, connected, backends],
  )
  return <Sources value={sources}>{children}</Sources>
}
