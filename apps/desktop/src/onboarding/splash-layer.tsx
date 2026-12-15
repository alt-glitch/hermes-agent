/**
 * Where the discovery splash lives (main app/discovery/splash-layer.tsx): `SplashLayer`, mounted once
 * by the shell, decides the first launch's splash; `SplashCover` paints it over the chat area, whose
 * content is inert and hidden from assistive tech while it is up (`useSplashCovering`), and closes it
 * on any click in the navigation (the click still goes where it was going).
 */

import { useEffect } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { useSplashTriggers } from './first-splash'
import { SplashView } from './splashes'

/** The navigation a splash gives way to: the rail (docked or in the sheet) and the Chats panel. */
const NAV_REGIONS = '.portal-rail, .portal-chats-panel'

export const SplashLayer = () => {
  useSplashTriggers()
  return null
}

/** Whether a splash covers the chat area. */
export const useSplashCovering = (): boolean => useStore(useServices().splash) !== null

export const SplashCover = () => {
  const { splash } = useServices()
  const shown = useStore(splash)
  // Only a painted splash gives way to the nav: one waiting off the chat (a page, an overlay) is
  // not closed, and so not marked seen, by a click nobody made in front of it.
  useEffect(() => {
    if (shown === null) return
    // Capture: a nav control may stop propagation, or unmount what was clicked.
    const onClick = (event: MouseEvent) => {
      if (event.target instanceof Element && event.target.closest(NAV_REGIONS)) splash.set(null)
    }
    document.addEventListener('click', onClick, true)
    return () => document.removeEventListener('click', onClick, true)
  }, [shown, splash])
  return shown === null ? null : (
    <div className="discovery-splash-layer" data-slot="discovery-splash-layer">
      <SplashView kind={shown.kind} reopened={shown.reason === 'reopened'} />
    </div>
  )
}
