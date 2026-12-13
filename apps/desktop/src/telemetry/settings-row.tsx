/**
 * Settings › Safety › Privacy: one switch for the answer the first-run offer and `hermes setup`
 * write, for the agent the page applies to. On sets both opt-ins (collect and send), off clears both,
 * through `shared_metrics.set` (writing only `send` would leave collection off: nothing sent). A
 * collect-only answer from before the offer dropped it reads off here: nothing is shared. Optimistic,
 * rolled back on failure; an older backend without the methods keeps the switch, disabled and
 * explained (`main`'s `shared-metrics-settings.tsx`).
 */

import { openLink } from '../app/open-link'
import type { SharedMetricsConsent } from '@hermes/wire'
import { useState } from 'react'

import { useServices } from '../app/services'
import { Toggle } from '../settings/controls'
import { SettingRow } from '../settings/row'
import { useScopedConfig } from '../settings/scope'
import { DOCS_URL, useConsent } from './consent'

export const UsageStatsSetting = ({ profile: fixed }: { readonly profile?: string }) => {
  const services = useServices()
  const { t } = services
  const scoped = useScopedConfig()
  const profile = fixed ?? scoped
  const state = useConsent(profile, true)
  const [shown, setShown] = useState<SharedMetricsConsent | null>(null)
  const consent = shown ?? state.consent
  const label = t.t('sharedMetrics.sendLabel')
  const save = async (on: boolean) => {
    setShown({ enabled: on, send: on, decided: true, reask: false })
    await state.answer({ enabled: on, send: on }, false)
    setShown(null)
  }
  const unavailable = state.loaded && state.consent === null
  return (
    <SettingRow
      control={
        <Toggle
          checked={consent?.send ?? false}
          disabled={consent === null || state.saving}
          label={label}
          onChange={on => void save(on)}
        />
      }
      description={
        <>
          {t.t('sharedMetrics.sendDesc')}{' '}
          <a
            className="s-link"
            href={DOCS_URL}
            onClick={event => {
              event.preventDefault()
              openLink(services, DOCS_URL)
            }}
          >
            {t.t('sharedMetrics.whatIsCollected')}
          </a>
        </>
      }
      label={label}
      status={unavailable ? t.t('sharedMetrics.unavailable') : undefined}
    />
  )
}
