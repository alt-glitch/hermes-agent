/**
 * Mount a window: its look and words first (no backend needed), then the boot screens while the
 * backend starts, installs or fails, then the app on the services the boot built.
 */

import { StrictMode, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'

import { App } from '../app/app'
import { followTranslucency } from '../appearance/translucency'
import {
  createServices,
  createWindow,
  ServicesContext,
  type AppDeps,
  type Look,
  type Services,
} from '../app/services'
import { BootRoot } from '../boot/boot'
import { runBoot } from '../boot/driver'
import { RemoteSetup } from '../boot/remote'
import { useStore } from '../core/react'
import type { ReadStore } from '../core/store'
import { IconShell } from '../ui/pixel-icon'
import '../ui/base.css'
import '../ui/glass.css'

export const hashLocation = (target: Window): AppDeps['location'] => ({
  read: () => target.location.hash,
  write: hash => {
    target.location.hash = hash
  },
  subscribe: listener => {
    target.addEventListener('hashchange', listener)
    return () => target.removeEventListener('hashchange', listener)
  },
})

/** Hand the services down with the current translator, so a language or shell switch re-renders
 *  every view in place (nothing remounts, focus stays where it was). */
const Provide = ({ services }: { readonly services: Services }) => {
  const t = useStore(services.translator)
  return (
    <ServicesContext value={t === services.t ? services : { ...services, t }}>
      <App />
    </ServicesContext>
  )
}

/** Every icon below draws in the window's shell's set (`ui/pixel-icon.tsx`). */
const WithIconShell = ({
  look,
  children,
}: {
  readonly look: ReadStore<Look>
  readonly children: ReactNode
}) => <IconShell.Provider value={useStore(look, current => current.shell)}>{children}</IconShell.Provider>

export const mount = async (element: HTMLElement, deps: AppDeps): Promise<void> => {
  const basics = await createWindow(deps)
  const root = document.documentElement
  const paint = (): void => {
    const look = basics.look.get()
    root.dataset['shell'] = look.shell
    root.dataset['theme'] = look.theme
    // Native controls (a select's menu, scrollbars) take the same appearance, as main sets it.
    root.style.colorScheme = look.theme
  }
  paint()
  basics.look.subscribe(paint)
  followTranslucency({
    bridge: deps.bridge,
    root,
    prefs: basics.prefs,
    appearance: {
      get: () => basics.look.get().theme,
      subscribe: listener => basics.look.subscribe(listener),
    },
  })
  const speak = (): void => {
    const locale = basics.translator.get().locale
    root.lang = locale
    root.dir = locale === 'ar' ? 'rtl' : 'ltr'
  }
  speak()
  basics.translator.subscribe(speak)
  document.title = 'Hermes'
  const boot = runBoot(deps.bridge, () => createServices(deps, basics), deps.clock)
  createRoot(element).render(
    <StrictMode>
      <WithIconShell look={basics.look}>
        <BootRoot
          app={services => <Provide services={services} />}
          basics={basics}
          boot={boot}
          remote={back => <RemoteSetup bridge={basics.bridge} onBack={back} t={basics.t} />}
        />
      </WithIconShell>
    </StrictMode>,
  )
}
