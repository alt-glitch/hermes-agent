/** Entry follows the focused pane even when a settings page covers the chat. The HUD can
 * start a different chat, so use its closing profile and session together on return. */

import { isProfileId } from '@hermes/desktop-ipc'
import { parseId } from '@hermes/wire'
import { useEffect } from 'react'

import { useServices, type Services } from '../app/services'

export const openHud = ({
  bridge,
  workspace,
  toasts,
}: Pick<Services, 'bridge' | 'workspace' | 'toasts'>): void => {
  const { profile, route } = workspace.tabs.active.get()
  if (!isProfileId(profile)) return
  void bridge
    .invoke('hud.open', {
      profile,
      ...(route.kind === 'session' ? { sessionId: route.session } : {}),
    })
    .catch((error: unknown) => {
      toasts.show({
        kind: 'error',
        title: 'Could not open HUD',
        message: error instanceof Error ? error.message : String(error),
      })
    })
}

export const HudHandoff = () => {
  const { bridge, backends, workspace } = useServices()
  useEffect(
    () =>
      bridge.on('hud.changed', state => {
        if (state.open || state.sessionId === null) return
        const session = parseId('SessionId', state.sessionId)
        if (session === null) return
        const connection = backends.connection
        const profile = state.profile ?? backends.home()
        const owner = connection === 'local' && profile === backends.home() ? null : { connection, profile }
        workspace.tabs.open({ kind: 'session', session, owner })
      }),
    [bridge, backends, workspace],
  )
  return null
}
