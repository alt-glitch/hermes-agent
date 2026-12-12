import type { LiveVoiceStatus } from '@hermes/wire'
import { useEffect, useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'

/** Ask the owning profile when the menu opens or a setting changes. A late reply for
 * another profile cannot change the displayed selection or readiness. */
export const useLiveStatus = (profile: string): LiveVoiceStatus | null => {
  const { backends, settings } = useServices()
  const revision = useStore(settings.config(profile).state, state => state.value?.revision)
  const [last, setLast] = useState<{ profile: string; status: LiveVoiceStatus } | null>(null)
  useEffect(() => {
    let current = true
    const load = async () => {
      const client = await backends.client(profile)
      const status = await client.call('voice.live_status')
      if (current) setLast({ profile, status })
    }
    void load().catch(() => {
      if (current) setLast(null)
    })
    return () => {
      current = false
    }
  }, [backends, profile, revision])
  return last?.profile === profile ? last.status : null
}
