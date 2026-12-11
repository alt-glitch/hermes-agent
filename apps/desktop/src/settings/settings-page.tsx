/** The settings overlay page: the route's place drawn in the shell the user chose. */

import type { PageProps } from '../app/pages'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { ClassicSettings } from './classic/classic-settings'
import { PortalSettings } from './portal/portal-settings'
import { parsePlace } from './tabs'

export const SettingsPage = ({ query }: PageProps) => {
  const { look } = useServices()
  const shell = useStore(look, value => value.shell)
  const place = parsePlace(query, shell)
  return shell === 'portal' ? <PortalSettings place={place} /> : <ClassicSettings place={place} />
}
