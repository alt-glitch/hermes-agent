/** The window's root: the shell the user chose, around the route's page. */

import { useServices } from './services'
import { useStore } from '../core/react'
import { ClassicShell } from '../shell/classic/classic-shell'
import { PortalShell } from '../shell/portal/portal-shell'

export const App = () => {
  const { look } = useServices()
  const shell = useStore(look, value => value.shell)
  return shell === 'portal' ? <PortalShell /> : <ClassicShell />
}
