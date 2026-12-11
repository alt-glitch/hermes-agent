/** Opening a chat from a list row, and whether it is the one open now. */

import { useServices } from '../app/services'
import { useStore } from '../core/react'

export const useOpenSession = (profile: string, session: string): { selected: boolean; go: () => void } => {
  const { route, navigate, backends } = useServices()
  const selected = useStore(route, r => r.kind === 'session' && r.session === session)
  const owner = profile === backends.home() ? null : { connection: 'local', profile }
  return { selected, go: () => navigate({ kind: 'session', session, owner }) }
}
