/**
 * Webhooks: the gateway's HTTP receiver and its subscriptions (main's app/webhooks/index.tsx). The receiver
 * is a gateway platform switched on in config (`platforms.webhook.enabled`, what Enable writes), then the
 * gateway restarts to bind it; subscriptions are the profile's store (`webhooks.*`, the file `hermes webhook`
 * writes), which the running receiver reloads, so they need no restart. Master list beside the selected
 * subscription; a new one's secret is shown once.
 */

import type { CreateWebhook, WebhookRoute, Webhooks } from '@hermes/wire'
import { useMemo, useState } from 'react'

import { useServices } from '../app/services'
import { ConfirmDialog } from '../menus/dialogs'
import { OverlayFrame } from '../overlay/frame'
import {
  PanelAddButton,
  PanelBody,
  PanelDetail,
  PanelEmpty,
  PanelHeader,
  PanelList,
  PanelListRow,
  PanelMeta,
  PanelPill,
  PanelSectionLabel,
} from '../overlay/panel'
import { usePageRead } from '../overlay/read'
import { useRefreshShortcut } from '../overlay/refresh'
import { Alert, AlertDescription, AlertTitle } from '../ui/alert'
import { Button } from '../ui/button'
import { PixelIcon } from '../ui/pixel-icon'
import { CopyValue, CreateDialog, deliverLabel, type Created } from './webhook-create'
import './webhooks.css'

const ENABLED_KEY = 'platforms.webhook.enabled'
/** main gives a restarted receiver a moment to bind before reading again. */
const REBIND_MS = 4000

const failure = (error: unknown): string => (error instanceof Error ? error.message : String(error))

export const WebhooksPage = () => {
  const { t, settings, backends, toasts } = useServices()
  const home = backends.home()
  const client = () => backends.client(home)
  const page = usePageRead<Webhooks>(async () => (await client()).call('webhooks.list', {}))
  useRefreshShortcut(() => void page.reload())
  const data = page.state.value
  const [query, setQuery] = useState('')
  const [selected, setSelected] = useState<string | null>(null)
  const [enabling, setEnabling] = useState(false)
  const [restartNeeded, setRestartNeeded] = useState(false)
  const [restartError, setRestartError] = useState<string | null>(null)
  const [restarting, setRestarting] = useState(false)
  const [createOpen, setCreateOpen] = useState(false)
  const [created, setCreated] = useState<Created | null>(null)
  const [pendingDelete, setPendingDelete] = useState<string | null>(null)

  const subscriptions = useMemo(() => data?.subscriptions ?? [], [data])
  const visible = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (q === '') return subscriptions
    return subscriptions.filter(sub =>
      [sub.name, sub.description, sub.deliver, ...sub.events].some(value => value.toLowerCase().includes(q)),
    )
  }, [query, subscriptions])
  // The detail always shows a subscription: the selected one, else the first visible.
  const shown = visible.find(sub => sub.name === selected) ?? visible[0] ?? null

  /** Restart the gateway so the receiver binds; false (and the error shown) when it could not. */
  const restart = async (): Promise<boolean> => {
    try {
      await (await client()).call('gateway.restart', {})
    } catch (error) {
      const detail = `: ${failure(error)}`
      setRestartNeeded(true)
      setRestartError(t.t('webhooks.restartFailed', { detail }))
      return false
    }
    setRestartNeeded(false)
    setRestartError(null)
    setTimeout(() => void page.reload(), REBIND_MS)
    return true
  }

  const enable = async () => {
    setEnabling(true)
    setRestartNeeded(false)
    setRestartError(null)
    const written = await settings.write(home, ENABLED_KEY, true)
    if (written.status === 'failed') {
      toasts.show({ kind: 'error', message: t.t('webhooks.restartFailed', { detail: '' }) })
    } else {
      await page.reload()
      if (await restart()) toasts.show({ kind: 'success', message: t.t('webhooks.enabledRestarting') })
      else toasts.show({ kind: 'error', message: t.t('webhooks.restartFailed', { detail: '' }) })
    }
    setEnabling(false)
  }

  const restartNow = async () => {
    setRestarting(true)
    await restart()
    setRestarting(false)
  }

  const create = async (request: CreateWebhook): Promise<boolean> => {
    try {
      const made = await (await client()).call('webhooks.create', request)
      toasts.show({ kind: 'success', message: t.t('webhooks.created') })
      setCreated({ url: made.route.url, secret: made.secret })
      setSelected(made.route.name)
      void page.reload()
      return true
    } catch (error) {
      toasts.show({ kind: 'error', message: t.t('webhooks.createFailed', { detail: failure(error) }) })
      return false
    }
  }

  const toggle = async (sub: WebhookRoute) => {
    const enabled = !sub.enabled
    try {
      await (await client()).call('webhooks.set_enabled', { name: sub.name, enabled })
      toasts.show({
        kind: 'success',
        message: enabled
          ? t.t('webhooks.enabled', { name: sub.name })
          : t.t('webhooks.disabled', { name: sub.name }),
      })
    } catch {
      toasts.show({ kind: 'error', message: t.t('webhooks.toggleFailed', { name: sub.name, enabled }) })
    }
    await page.reload()
  }

  const remove = async () => {
    if (pendingDelete === null) return
    await (await client()).call('webhooks.delete', { name: pendingDelete })
    toasts.show({ kind: 'success', title: t.t('webhooks.deleted'), message: pendingDelete })
    void page.reload()
  }

  const openCreate = () => {
    setCreated(null)
    setCreateOpen(true)
  }
  const enabled = data?.enabled ?? false
  const banners = (
    <>
      {data !== null && !enabled && (
        <Alert className="mb-4" variant="warning">
          <PixelIcon name="globe" />
          <AlertTitle>{t.t('webhooks.disabledTitle')}</AlertTitle>
          <AlertDescription>
            <p>{t.t('webhooks.disabledBody')}</p>
            <Button className="mt-1" disabled={enabling} onClick={() => void enable()} size="sm">
              <PixelIcon name="globe" />
              {enabling ? t.t('webhooks.enabling') : t.t('webhooks.enable')}
            </Button>
          </AlertDescription>
        </Alert>
      )}
      {restartNeeded && (
        <Alert className="mb-4" variant="warning">
          <PixelIcon name="warning-diamond" />
          <AlertDescription>
            <p>{restartError ?? t.t('webhooks.restartNeeded')}</p>
            <Button
              className="mt-1"
              disabled={restarting}
              onClick={() => void restartNow()}
              size="sm"
              variant="secondary"
            >
              <PixelIcon name="refresh" />
              {restarting ? t.t('webhooks.restartingGateway') : t.t('webhooks.restartGateway')}
            </Button>
          </AlertDescription>
        </Alert>
      )}
    </>
  )

  return (
    <OverlayFrame closeLabel={t.t('common.close')}>
      <div className="panel">
        <PanelHeader subtitle={t.t('webhooks.hint')} title={t.t('features.pageFrame.webhooksTitle')} />
        {data === null ? (
          page.state.status === 'failed' ? (
            <PanelEmpty description={t.t('webhooks.loadFailed')} />
          ) : (
            <PanelEmpty description={t.t('webhooks.loading')} />
          )
        ) : subscriptions.length === 0 ? (
          <>
            {banners}
            <PanelEmpty
              action={
                <Button disabled={!enabled || enabling} onClick={openCreate} size="sm">
                  <PixelIcon name="plus" />
                  {t.t('webhooks.newSubscription')}
                </Button>
              }
              description={t.t('webhooks.empty')}
            />
          </>
        ) : (
          <>
            {banners}
            <PanelBody>
              <PanelList search={{ label: t.t('webhooks.search'), value: query, onChange: setQuery }}>
                {visible.map(sub => (
                  <PanelListRow
                    active={shown?.name === sub.name}
                    key={sub.name}
                    lead={<span className="webhooks-dot" data-enabled={sub.enabled} />}
                    menu={[
                      {
                        kind: 'item',
                        key: 'toggle',
                        icon: sub.enabled ? 'circle-slash' : 'check',
                        label: sub.enabled ? t.t('webhooks.disableRow') : t.t('webhooks.enableRow'),
                        onSelect: () => void toggle(sub),
                      },
                      {
                        kind: 'item',
                        key: 'delete',
                        icon: 'trash',
                        label: t.t('webhooks.delete'),
                        tone: 'danger',
                        onSelect: () => setPendingDelete(sub.name),
                      },
                    ]}
                    onSelect={() => setSelected(sub.name)}
                    title={sub.name}
                  />
                ))}
                {visible.length === 0 && <p className="webhooks-none">{t.t('webhooks.empty')}</p>}
                <PanelAddButton label={t.t('webhooks.newSubscription')} onClick={openCreate} />
              </PanelList>
              {shown === null ? <PanelEmpty description={t.t('webhooks.empty')} /> : <Detail sub={shown} />}
            </PanelBody>
          </>
        )}
      </div>
      <CreateDialog
        created={created}
        onClose={() => {
          setCreateOpen(false)
          setCreated(null)
        }}
        onCreate={create}
        open={createOpen}
      />
      <ConfirmDialog
        busyLabel={t.t('webhooks.deleting')}
        confirmLabel={t.t('webhooks.delete')}
        description={`${t.t('webhooks.deleteDescPrefix')}${pendingDelete ?? ''}${t.t('webhooks.deleteDescSuffix')}`}
        failedLabel={t.t('webhooks.deleteFailed', { name: pendingDelete ?? '' })}
        onConfirm={remove}
        onOpenChange={open => {
          if (!open) setPendingDelete(null)
        }}
        open={pendingDelete !== null}
        title={t.t('webhooks.deleteTitle')}
      />
    </OverlayFrame>
  )
}

const pills = (items: readonly string[]) => (
  <span className="webhooks-pills">
    {items.map(item => (
      <PanelPill key={item}>{item}</PanelPill>
    ))}
  </span>
)

const Detail = ({ sub }: { readonly sub: WebhookRoute }) => {
  const { t } = useServices()
  return (
    <PanelDetail>
      <header className="webhooks-detail-head">
        <div className="webhooks-detail-title">
          <h3>{sub.name}</h3>
          {sub.deliver_only && <PanelPill tone="warn">{t.t('webhooks.deliverOnly')}</PanelPill>}
        </div>
        <PanelMeta
          rows={[
            { label: t.t('webhooks.fieldDeliver'), value: deliverLabel(t, sub.deliver) },
            {
              label: t.t('webhooks.fieldEvents'),
              value: sub.events.length === 0 ? t.t('webhooks.all') : pills(sub.events),
            },
            ...(sub.skills.length > 0
              ? [{ label: t.t('webhooks.fieldSkills'), value: pills(sub.skills) }]
              : []),
          ]}
        />
        <CopyValue value={sub.url} />
      </header>
      {sub.description !== '' && (
        <div className="webhooks-section">
          <PanelSectionLabel>{t.t('webhooks.fieldDescription')}</PanelSectionLabel>
          <p className="webhooks-text">{sub.description}</p>
        </div>
      )}
      {sub.prompt !== '' && (
        <div className="webhooks-section">
          <PanelSectionLabel>{t.t('webhooks.fieldPrompt')}</PanelSectionLabel>
          <pre className="webhooks-block">{sub.prompt}</pre>
        </div>
      )}
    </PanelDetail>
  )
}
