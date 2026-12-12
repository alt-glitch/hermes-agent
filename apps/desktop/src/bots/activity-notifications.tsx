import type { Profile } from '@hermes/wire'
import { useEffect } from 'react'

import { useServices } from '../app/services'
import { owner, ownerKey } from '../core/ids'
import { useStore } from '../core/react'
import { openChat, runAction } from '../menus/session-actions'
import { profileLabel } from '../profiles/label'
import { activityTracker } from './activity'

const key = 'hermes.desktop.agentActivityToasts.v1'
const legacy = 'hermes.plugin.hermes-bots.activity-toasts'

export const useActivityPreference = () => {
  const services = useServices()
  const saved = useStore(services.prefs, prefs => prefs[key] ?? null)
  return {
    checked: (saved ?? services.kv.get(legacy)) === 'true',
    onChange: (enabled: boolean) =>
      void runAction(services, 'common.error', () =>
        services.writePrefs({ [key]: String(enabled) }, { [key]: saved }),
      ),
  }
}

/** CLI and scheduled deliveries can land without a turn on this window's
 * stream. A slow or disconnected owner must not stall any other agent. */
const WatchAgent = ({ agent }: { readonly agent: Profile }) => {
  const services = useServices()
  const { backends, route, t, toasts } = services
  const profile = agent.name
  const label = profileLabel(agent)
  useEffect(() => {
    const scope = owner(backends.connection, profile)
    const id = 'activity-' + ownerKey(scope)
    const advanced = activityTracker(scope, backends.home())
    let stopped = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const poll = async () => {
      const next = await backends
        .client()
        .then(client => client.call('bots.activity', { profile }))
        .catch(() => null)
      if (stopped) return
      timer = setTimeout(() => void poll(), 5_000)
      if (!next || !advanced(next, route.get())) return
      const session = next.session
      if (!session) return
      void services.sessions(profile).load(profile)
      toasts.show({
        id,
        kind: 'info',
        title: /^Message from/i.test(next.preview) ? `New message for ${label}` : `${label} has new activity`,
        message: next.preview,
        action: {
          label: t.t('features.library.openChat'),
          run: () => openChat(services, { profile, session }),
        },
      })
    }
    void poll()
    return () => {
      stopped = true
      clearTimeout(timer)
      toasts.dismiss(id)
    }
  }, [services, backends, route, t, toasts, profile, label])
  return null
}

export const ActivityNotifications = () => {
  const { profiles } = useServices()
  const { checked } = useActivityPreference()
  const agents = useStore(profiles.state, state => state.value?.profiles)
  return checked && agents?.map(agent => <WatchAgent key={agent.name} agent={agent} />)
}
