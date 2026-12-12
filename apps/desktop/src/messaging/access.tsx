import type { PairingUser } from '@hermes/wire'
import { useState } from 'react'
import { useServices } from '../app/services'
import { ConfirmDialog } from '../menus/dialogs'
import { restartGateway } from '../settings/gateway'
import { profileLabel } from '../settings/scope'
import { Button } from '../ui/button'
import type { Channels } from './use-channels'

export const Restart = ({ data }: { readonly data: Channels }) => {
  const services = useServices()
  const { t } = services
  const [confirm, setConfirm] = useState(false)
  return (
    <div className="msg-notice" role="status">
      {t.t('messaging.restartNeeded')}
      <Button type="button" size="sm" onClick={() => setConfirm(true)}>
        {t.t('messaging.restartNow')}
      </Button>
      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        title={t.t('commandCenter.restartGateway')}
        description={profileLabel(data.profile) + ' · ' + t.t('messaging.restartToApply')}
        busyLabel={t.t('messaging.restarting')}
        confirmLabel={t.t('messaging.restartNow')}
        failedLabel={t.t('messaging.restartFailedManual')}
        onConfirm={async () => {
          if (!(await restartGateway(services, data.profile))) throw new Error('Restart failed')
          await data.refresh()
        }}
      />
    </div>
  )
}

const Account = ({ data, person }: { readonly data: Channels; readonly person: PairingUser }) => {
  const { t, toasts } = useServices()
  const [confirm, setConfirm] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const { platform, request_id, user } = person
  const name = person.name || user
  const approve = async () => {
    if (!request_id || busy) return
    setBusy(true)
    setError('')
    try {
      await data.approve(platform, request_id)
      toasts.show({
        kind: 'success',
        title: t.t('messaging.approvedUser', { name }),
        message: t.t('messaging.approvedHint'),
      })
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : t.t('messaging.failedApprove', { name }))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div>
      <div className="msg-line">
        <div>
          <b>{name}</b>
          {person.name && <span className="msg-subtitle"> {user}</span>}
          <div className="msg-subtitle">{new Date(person.timestamp * 1000).toLocaleString(t.locale)}</div>
        </div>
        {request_id !== null ? (
          <Button size="sm" type="button" disabled={busy} onClick={() => void approve()}>
            {t.t(busy ? 'messaging.approving' : 'messaging.approve')}
          </Button>
        ) : (
          <Button
            size="sm"
            type="button"
            variant="destructiveOutline"
            aria-label={t.t('messaging.revokeAria', { name })}
            onClick={() => setConfirm(true)}
          >
            {t.t('messaging.revoke')}
          </Button>
        )}
      </div>
      {error && <div role="alert">{error}</div>}
      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        title={t.t('messaging.revokeTitle')}
        description={t.t('messaging.revokeDesc', { name: name + ' (' + user + ')' })}
        confirmLabel={t.t('messaging.revoke')}
        busyLabel={t.t('messaging.revoking')}
        failedLabel={t.t('messaging.failedRevoke', { name })}
        onConfirm={async () => {
          await data.revoke(platform, user)
          toasts.show({ kind: 'success', message: t.t('messaging.revokedUser', { name }) })
        }}
      />
    </div>
  )
}

export const Access = ({ data, platform }: { readonly data: Channels; readonly platform: string }) => {
  const { t } = useServices()
  const users = data.pairing.value?.users.filter(u => u.platform === platform) ?? []
  return (
    <>
      {data.pairing.status === 'failed' && <div role="alert">{String(data.pairing.error)}</div>}
      {[true, false].map(waiting => {
        const people = users.filter(u => !!u.request_id === waiting)
        return (
          people.length > 0 && (
            <section className="msg-fields" key={String(waiting)}>
              <h3>
                {t.t(waiting ? 'messaging.pendingRequests' : 'messaging.approvedUsers', {
                  count: people.length,
                })}
              </h3>
              {people.map(p => (
                <Account key={p.request_id ?? p.user} person={p} data={data} />
              ))}
            </section>
          )
        )
      })}
    </>
  )
}
