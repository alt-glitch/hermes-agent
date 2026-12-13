/**
 * Webhooks: the gateway's HTTP receiver and its subscriptions. The receiver is a gateway platform
 * switched on in config (`platforms.webhook.enabled`, what main's Enable writes), so Enable works on
 * `config.set`; the gateway picks it up when it restarts, and the wire has no restart or webhook
 * subscription verbs yet (waiting on the gateway lead): the subscription list is empty and the
 * controls that would need them are drawn disabled, as main draws them while it cannot act.
 */

import { useEffect, useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { OverlayFrame } from '../overlay/frame'
import { PanelEmpty, PanelHeader } from '../overlay/panel'
import { pick } from '../settings/store'
import { Alert, AlertDescription, AlertTitle } from '../ui/alert'
import { Button } from '../ui/button'
import { PixelIcon } from '../ui/pixel-icon'
import './webhooks.css'

const ENABLED_KEY = 'platforms.webhook.enabled'

export const WebhooksPage = () => {
  const { t, settings, backends } = useServices()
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
    const written = await settings.write(home, ENABLED_KEY, true)
    const refused = written.status === 'failed'
    setFailed(refused)
    setRestartNeeded(!refused)
    setEnabling(false)
  }

  return (
    <OverlayFrame closeLabel={t.t('common.close')}>
      <div className="panel">
        <PanelHeader subtitle={t.t('webhooks.hint')} title={t.t('features.pageFrame.webhooksTitle')} />
        {enabled === false && (
          <Alert className="mb-4" variant="warning">
            <PixelIcon name="globe" />
            <AlertTitle>{t.t('webhooks.disabledTitle')}</AlertTitle>
            <AlertDescription>
              <p>{t.t('webhooks.disabledBody')}</p>
              {failed && (
                <p className="webhooks-alert-error">{t.t('webhooks.restartFailed', { detail: '' })}</p>
              )}
              <Button className="mt-1" disabled={enabling} onClick={() => void enable()} size="sm">
                <PixelIcon name="globe" />
                {enabling ? t.t('webhooks.enabling') : t.t('webhooks.enable')}
              </Button>
            </AlertDescription>
          </Alert>
        )}
        {enabled === true && restartNeeded && (
          <Alert className="mb-4" variant="warning">
            <PixelIcon name="warning-diamond" />
            <AlertDescription>
              <p>{t.t('webhooks.restartNeeded')}</p>
              <Button className="mt-1" disabled size="sm" variant="secondary">
                <PixelIcon name="refresh" />
                {t.t('webhooks.restartGateway')}
              </Button>
            </AlertDescription>
          </Alert>
        )}
        <PanelEmpty
          action={
            <Button disabled size="sm">
              <PixelIcon name="plus" />
              {t.t('webhooks.newSubscription')}
            </Button>
          }
          description={t.t('webhooks.empty')}
        />
      </div>
    </OverlayFrame>
  )
}
