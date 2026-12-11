/** Mount the app for a window once its services are ready. */

import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import { App } from '../app/app'
import { createServices, ServicesContext, type AppDeps } from '../app/services'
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

export const mount = async (element: HTMLElement, deps: AppDeps): Promise<void> => {
  const services = await createServices(deps)
  const root = document.documentElement
  const paint = (): void => {
    const look = services.look.get()
    root.dataset['shell'] = look.shell
    root.dataset['theme'] = look.theme
    // Native controls (a select's menu, scrollbars) take the same appearance, as main sets it.
    root.style.colorScheme = look.theme
  }
  paint()
  services.look.subscribe(paint)
  document.documentElement.lang = services.t.locale
  document.documentElement.dir = services.t.locale === 'ar' ? 'rtl' : 'ltr'
  document.title = 'Hermes'
  createRoot(element).render(
    <StrictMode>
      <ServicesContext value={services}>
        <App />
      </ServicesContext>
    </StrictMode>,
  )
}
