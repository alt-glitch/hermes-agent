/** Mount the app for a window once its services are ready. */

import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import { App } from '../app/app'
import { createServices, ServicesContext, type AppDeps, type Services } from '../app/services'
import { useStore } from '../core/react'
import '../ui/base.css'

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

export const mount = async (element: HTMLElement, deps: AppDeps): Promise<void> => {
  const services = await createServices(deps)
  const root = document.documentElement
  const paint = (): void => {
    const look = services.look.get()
    root.dataset['shell'] = look.shell
    root.dataset['theme'] = look.theme
  }
  paint()
  services.look.subscribe(paint)
  const speak = (): void => {
    const locale = services.translator.get().locale
    root.lang = locale
    root.dir = locale === 'ar' ? 'rtl' : 'ltr'
  }
  speak()
  services.translator.subscribe(speak)
  document.title = 'Hermes'
  createRoot(element).render(
    <StrictMode>
      <Provide services={services} />
    </StrictMode>,
  )
}
