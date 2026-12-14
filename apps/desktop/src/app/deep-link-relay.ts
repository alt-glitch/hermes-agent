import { useEffect } from 'react'

import { deepLinkAction, type InstallRequest } from './deep-links'
import { useServices } from './services'

/** Only the main window owns OS links. Bind a review to this window and the
 * profile that was active when it arrived. Only an opaque ID enters history. */
/** Where an install link is reviewed: MCP servers on Connections (main's Apps tab), plugins and
 *  skills in the Hermes Market. */
const installPage = (tab: InstallRequest['tab']): 'connections' | 'capabilities' =>
  tab === 'connectors' ? 'connections' : 'capabilities'

export const DeepLinkRelay = () => {
  const { bridge, backends, workspace, toasts, incomingInstall, route, navigate } = useServices()
  useEffect(() => {
    const leave = route.subscribe(() => {
      const pending = incomingInstall.get()
      const here = route.get()
      if (!pending) return
      if (
        here.kind !== 'page' ||
        here.page !== installPage(pending.request.tab) ||
        here.query['review'] !== pending.id ||
        here.query['tab'] !== pending.request.tab ||
        here.query['agentProfile'] !== pending.profile ||
        here.query['connection'] !== pending.connection
      )
        incomingInstall.set(null)
    })
    const off = bridge.on('app.deepLink', link => {
      const action = deepLinkAction(link)
      if (!action) return
      if ('error' in action) {
        toasts.show({ kind: 'error', message: action.error })
        return
      }
      if ('route' in action) {
        navigate(action.route)
        return
      }
      const id = crypto.randomUUID()
      const profile = workspace.tabs.active.get().profile
      const connection = backends.connection
      incomingInstall.set({ id, profile, connection, request: action })
      navigate({
        kind: 'page',
        page: installPage(action.tab),
        query: { tab: action.tab, connection, agentProfile: profile, review: id },
      })
    })
    bridge.send('app.deepLinkReady')
    return () => {
      off()
      leave()
    }
  }, [bridge, backends, workspace, toasts, incomingInstall, route, navigate])
  return null
}

/** The capabilities page mounts a fresh catalog for each review. Hand its
 * destination one copy, then forget it even if the user navigates back. */
export const useInstallLink = (profile: string, tab: InstallRequest['tab']) => {
  const { backends, route, incomingInstall } = useServices()
  const pending = incomingInstall.get()
  const here = route.get()
  const link =
    pending?.profile === profile &&
    pending.connection === backends.connection &&
    pending.request.tab === tab &&
    here.kind === 'page' &&
    here.page === installPage(tab) &&
    here.query['review'] === pending.id
      ? pending
      : null
  useEffect(() => {
    if (link && incomingInstall.get() === link) incomingInstall.set(null)
  }, [incomingInstall, link])
  return link?.request
}
