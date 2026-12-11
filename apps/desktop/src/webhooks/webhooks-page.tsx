/**
 * Webhooks: the gateway's HTTP receiver and its subscriptions. The receiver is a gateway platform
 * switched on in config (`platforms.webhook.enabled`, what main's Enable writes), so Enable works on
 * `config.set`; the gateway picks it up when it restarts, and the wire has no restart or webhook
 * subscription verbs yet (waiting on the gateway lead): the subscription list is empty and the
 * controls that would need them are drawn disabled, as main draws them while it cannot act.
 */

import { Globe, Plus, RefreshCw } from 'lucide-react'
import { useEffect, useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { OverlayFrame } from '../overlay/frame'
import { PanelEmpty, PanelHeader } from '../overlay/panel'
import { pick } from '../settings/store'
import './webhooks.css'

const ENABLED_KEY = 'platforms.webhook.enabled'

/** An icon as main draws it: named for the accessibility tree in classic, hidden in portal. */
const iconProps = (portal: boolean) => (portal ? { 'aria-hidden': true } : { role: 'img' })

export const WebhooksPage = () => {
  const { t, look, settings, backends } = useServices()
  const portal = useStore(look, value => value.shell === 'portal')
  const home = backends.home()
  useEffect(() => settings.open(home), [settings, home])
  const config = useStore(settings.config(home).state)
  const enabled = config.value === null ? null : pick(config.value.values, ENABLED_KEY) === true
  const [enabling, setEnabling] = useState(false)
  const [restartNeeded, setRestartNeeded] = useState(false)
  const [failed, setFailed] = useState(false)

  const enable = async (): Promise<void> => {
    setEnabling(true)
    setFailed(false)
    // The settings store keeps a failed write's message rather than throwing it.
    await settings.write(home, ENABLED_KEY, true)
    const written = settings.lastWrite.get()
    const refused = written.status === 'failed' && written.key === ENABLED_KEY
    setFailed(refused)
    setRestartNeeded(!refused)
    setEnabling(false)
  }

  return (
    <OverlayFrame closeLabel={t.t('common.close')}>
      <div className="panel">
        <PanelHeader
          hideInClassic
          portalTitle={t.t('features.pageFrame.webhooksTitle')}
          subtitle={t.t('webhooks.hint')}
          title={t.t('webhooks.subscriptions', { count: 0 })}
        />
        {enabled === false && (
          <div className="webhooks-alert" role="alert">
            <Globe className="webhooks-alert-icon" {...iconProps(portal)} />
            <div className="webhooks-alert-title">{t.t('webhooks.disabledTitle')}</div>
            <div className="webhooks-alert-body">
              <p>{t.t('webhooks.disabledBody')}</p>
              {failed && (
                <p className="webhooks-alert-error">{t.t('webhooks.restartFailed', { detail: '' })}</p>
              )}
              <button
                className="webhooks-button"
                disabled={enabling}
                onClick={() => void enable()}
                type="button"
              >
                <Globe {...iconProps(portal)} />
                {enabling ? t.t('webhooks.enabling') : t.t('webhooks.enable')}
              </button>
            </div>
          </div>
        )}
        {enabled === true && restartNeeded && (
          <div className="webhooks-alert" role="alert">
            <RefreshCw className="webhooks-alert-icon" {...iconProps(portal)} />
            <div className="webhooks-alert-body">
              <p>{t.t('webhooks.restartNeeded')}</p>
              <button className="webhooks-button" data-variant="secondary" disabled type="button">
                <RefreshCw {...iconProps(portal)} />
                {t.t('webhooks.restartGateway')}
              </button>
            </div>
          </div>
        )}
        <PanelEmpty
          action={
            <button className="webhooks-button" disabled type="button">
              <Plus {...iconProps(portal)} />
              {t.t('webhooks.newSubscription')}
            </button>
          }
          description={t.t('webhooks.empty')}
          icon="globe"
        />
      </div>
    </OverlayFrame>
  )
}
