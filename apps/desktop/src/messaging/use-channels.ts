import type { UpdateChannel } from '@hermes/wire'
import { useEffect, useState } from 'react'
import { useServices } from '../app/services'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'

/** The page is keyed to the owner. Polling also sees requests and changes from other
 * clients. A missing pairing store must never prevent configuring the platform. */
export const useChannels = (profile: string) => {
  const { backends } = useServices()
  const [resources] = useState(() => {
    const client = () => backends.client(profile)
    const platforms = createResource(async () => (await client()).call('messaging.list'))
    const gateway = createResource(async () => (await client()).call('gateway.status'))
    const pairing = createResource(async () => (await client()).call('pairing.list'))
    const refresh = () => Promise.all([platforms.load(profile), gateway.load(profile), pairing.load(profile)])
    const update = async (params: UpdateChannel) => {
      const row = await (await client()).call('messaging.update', params)
      const previous = platforms.state.get().value
      if (previous)
        platforms.push(profile, {
          ...previous,
          channels: previous.channels.map(c => (c.platform === row.platform ? row : c)),
        })
      await gateway.load(profile)
    }
    const approve = async (platform: string, request_id: string) => {
      await (await client()).call('pairing.approve', { platform, request_id })
      await pairing.load(profile)
    }
    const revoke = async (platform: string, user: string) => {
      await (await client()).call('pairing.revoke', { platform, user })
      await pairing.load(profile)
    }
    return { platforms, gateway, pairing, refresh, update, approve, revoke }
  })
  useEffect(() => {
    const refresh = () => {
      if (!document.hidden && resources.platforms.state.get().status !== 'loading') void resources.refresh()
    }
    void resources.refresh()
    const timer = window.setInterval(refresh, 5000)
    document.addEventListener('visibilitychange', refresh)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', refresh)
    }
  }, [resources])
  const { platforms, gateway, pairing, ...actions } = resources
  return {
    profile,
    platforms: useStore(platforms.state),
    gateway: useStore(gateway.state),
    pairing: useStore(pairing.state),
    ...actions,
  }
}

export type Channels = ReturnType<typeof useChannels>
