/** The window's root: the shell the user chose, around the route's page. */

import { useServices } from './services'
import { useStore } from '../core/react'
import { PortalShell } from '../shell/portal/portal-shell'

export const App = () => {
  const { look } = useServices()
  const shell = useStore(look, value => value.shell)
  // The classic shell is not drawn yet; it falls back to the portal shell until it is.
  return shell === 'portal' ? <PortalShell /> : <PortalShell />
}
