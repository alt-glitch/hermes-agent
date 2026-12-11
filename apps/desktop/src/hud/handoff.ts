/**
 * The main window's side of HUD mode: open the HUD on the chat in view, and take the chat back
 * when the HUD closes. While the HUD is open the HUD window is the one sending; leaving puts the
 * main window on whatever chat the HUD ended on (main's process hands it back in `hud.changed`).
 */

import { isProfileId } from '@hermes/desktop-ipc'
import { parseId, type SessionId } from '@hermes/wire'
import { useEffect } from 'react'

import type { Route } from '../app/routes'
import type { Services } from '../app/services'
import { useServices } from '../app/services'

/** HUD mode on the chat the window shows (a new chat when it shows none), as its owner's profile. */
export const openHud = ({ bridge, route }: Pick<Services, 'bridge' | 'route'>): void => {
  const here = route.get()
  const params =
    here.kind === 'session'
      ? {
          sessionId: here.session,
          ...(here.owner !== null && isProfileId(here.owner.profile) ? { profile: here.owner.profile } : {}),
        }
      : {}
  void bridge.invoke('hud.open', params).catch(() => undefined)
}

/** Back on the HUD's chat when it closes: the route to it, keeping the owner the window had for it. */
const takeBack = (sessionId: SessionId, current: Route): Route => ({
  kind: 'session',
  session: sessionId,
  owner: current.kind === 'session' && current.session === sessionId ? current.owner : null,
})

export const HudHandoff = () => {
  const { bridge, route, navigate } = useServices()
  useEffect(
    () =>
      bridge.on('hud.changed', state => {
        const session = state.open || state.sessionId === null ? null : parseId('SessionId', state.sessionId)
        if (session !== null) navigate(takeBack(session, route.get()))
      }),
    [bridge, route, navigate],
  )
  return null
}
