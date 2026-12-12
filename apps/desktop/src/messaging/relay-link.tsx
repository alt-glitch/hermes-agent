/** A one-use Team Gateway code stays on the issuing client. Only an account missing
 * from the snapshot at issue time can turn an inactive code into a successful link. */
import type { MessagingChannel, RelayAccount, RelayInvitation, WireClient } from '@hermes/wire'
import { useCallback, useEffect, useEffectEvent, useState } from 'react'
import { useServices } from '../app/services'
import { useInventory } from '../capabilities/inventory'
import { ConfirmDialog } from '../menus/dialogs'
import { Button } from '../ui/button'
import { Qr } from './qr'

interface Challenge {
  readonly client: WireClient
  readonly invite: RelayInvitation
}

interface Selected {
  readonly client: WireClient
  readonly account: RelayAccount
}

interface Props {
  readonly profile: string
  readonly channel: MessagingChannel
}

const describe = (error: unknown) => (error instanceof Error ? error.message : String(error))

export const RelayLink = ({ profile, channel }: Props) => {
  const { bridge, t, toasts } = useServices()
  const platform = channel.platform
  const label = { platform: channel.label }
  const load = useCallback(
    async (client: WireClient) => ({
      client,
      listing: await client.call('messaging.relayList', { platform }),
    }),
    [platform],
  )
  const { value, disabled, error: unavailable, refresh } = useInventory(profile, load)
  const [challenge, setChallenge] = useState<Challenge | null>(null)
  const [unlink, setUnlink] = useState<Selected | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const managed = value?.listing.managed_by
  const portal = value?.listing.portal_url
  const accounts = value?.listing.accounts ?? []
  const status = useEffectEvent((outcome: 'linked' | 'inactive' | 'expired' | 'refused') => {
    setChallenge(null)
    setError('')
    if (outcome === 'linked') setNotice(channel.label + ' account linked.')
    else if (outcome === 'inactive') setNotice(t.t('messaging.relayLink.noNewAccount', label))
    else
      setError(
        t.t(outcome === 'refused' ? 'messaging.relayLink.refused' : 'messaging.relayLink.expired', label),
      )
    void refresh()
  })
  useEffect(() => {
    if (!challenge || managed !== 'connector') return
    const { client, invite } = challenge
    let stopped = false
    let failures = 0
    let timer: number
    const check = async () => {
      const { state } = await client.call('messaging.relayPoll', { invitation: invite.invitation })
      if (stopped) return
      failures = 0
      if (state === 'pending') schedule()
      else status(state)
    }
    // Only this invitation can schedule its next poll. A cancelled call may
    // still settle on the wire after the user closed its sheet.
    const schedule = () => {
      const remaining = invite.expires_at * 1000 - Date.now()
      timer = window.setTimeout(
        () => {
          if (Date.now() >= invite.expires_at * 1000) return status('expired')
          check().catch(reason => {
            if (stopped) return
            if (++failures < 5) return schedule()
            setChallenge(null)
            setError(describe(reason))
          })
        },
        Math.min(3000, remaining),
      )
    }
    schedule()
    return () => {
      stopped = true
      window.clearTimeout(timer)
    }
  }, [challenge, managed])
  const issue = async () => {
    if (!value || busy || disabled || managed !== 'connector') return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const invite = await value.client.call('messaging.relayInvite', { platform })
      setChallenge({ client: value.client, invite })
    } catch (reason) {
      setError(describe(reason))
      void refresh()
    } finally {
      setBusy(false)
    }
  }
  const open = (url: string) =>
    void bridge.invoke('shell.openExternal', { url }).then(
      opened => opened || setError(t.t('externalOpenFailed.message')),
      () => setError(t.t('externalOpenFailed.message')),
    )
  const invite = challenge?.invite
  return (
    <section className="msg-relay" data-relay={platform}>
      <div className="msg-line">
        <b>{t.t('messaging.relayLink.title')}</b>
        <Button
          type="button"
          size="xs"
          variant="ghost"
          disabled={busy || disabled}
          onClick={() => void refresh()}
        >
          {t.t('common.refresh')}
        </Button>
      </div>
      <div className="msg-subtitle">
        {managed === 'portal' ? t.t('messaging.relayLink.managedIntro') : t.t('messaging.relayLink.badge')}
      </div>
      <div role="note">
        {channel.relay === 'exclusive'
          ? channel.blocked
          : 'Team Gateway account management is available. This gateway cannot relay messages yet.'}
      </div>
      {managed === 'portal' && portal && (
        <Button type="button" size="sm" onClick={() => open(portal)}>
          {t.t('messaging.relayLink.openPortal')}
        </Button>
      )}
      {managed === 'unknown' && <div role="alert">Account management is unavailable. Refresh to retry.</div>}
      {accounts.length > 0 && <b>{t.t('messaging.relayLink.linkedAccounts')}</b>}
      {value &&
        accounts.map(account => (
          <div className="msg-line" key={account.user}>
            <span>
              {account.label} {account.label !== account.user && <small>{account.user}</small>}
            </span>
            {managed === 'connector' && (
              <Button
                type="button"
                size="sm"
                variant="destructiveOutline"
                disabled={busy || disabled || !!challenge}
                onClick={() => setUnlink({ client: value.client, account })}
              >
                {t.t('messaging.relayLink.unlink')}
              </Button>
            )}
          </div>
        ))}
      {managed === 'connector' && !invite && (
        <Button type="button" size="sm" disabled={busy || disabled} onClick={() => void issue()}>
          {t.t(accounts.length ? 'messaging.relayLink.linkAnother' : 'messaging.relayLink.link', label)}
        </Button>
      )}
      {invite && managed === 'connector' && (
        <>
          {invite.bot_url && (
            <>
              <div>{t.t('messaging.relayLink.stepOpen', label)}</div>
              <Qr rows={invite.qr} label={t.t('messaging.relayLink.qrAlt', label)} />
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => invite.bot_url && open(invite.bot_url)}
              >
                {t.t('messaging.relayLink.open', label)}
              </Button>
            </>
          )}
          <div>
            {invite.bot_url ? t.t('messaging.relayLink.stepSend') : 'Send this message to your shared bot.'}
          </div>
          <div className="msg-line">
            <code>{invite.command}</code>
            <Button
              type="button"
              size="xs"
              variant="outline"
              onClick={() => {
                bridge.send('clipboard.writeText', { text: invite.command })
                toasts.show({ kind: 'success', message: t.t('messaging.relayLink.copied') })
              }}
            >
              {t.t('messaging.relayLink.copy')}
            </Button>
          </div>
          <span role="status">{t.t('messaging.relayLink.waiting')}</span>
          <Button type="button" size="sm" variant="ghost" onClick={() => setChallenge(null)}>
            {t.t('common.cancel')}
          </Button>
        </>
      )}
      {notice && <div role="status">{notice}</div>}
      {(unavailable || error) && <div role="alert">{unavailable || error}</div>}
      {unlink && (
        <ConfirmDialog
          open
          onOpenChange={next => !next && setUnlink(null)}
          title={t.t('messaging.relayLink.unlinkConfirmTitle')}
          description={t.t('messaging.relayLink.unlinkConfirmDesc', {
            ...label,
            account: unlink.account.label + ' (' + unlink.account.user + ')',
          })}
          confirmLabel={t.t('messaging.relayLink.unlink')}
          busyLabel={t.t('messaging.saving')}
          failedLabel={t.t('messaging.relayLink.unlinkFailed')}
          onConfirm={async () => {
            try {
              await unlink.client.call('messaging.relayUnlink', { platform, user: unlink.account.user })
              setNotice('')
            } finally {
              await refresh()
            }
          }}
        />
      )}
    </section>
  )
}
