import type { MessagingChannel, TelegramInvitation, TelegramStatus, WireClient } from '@hermes/wire'
import { useEffect, useRef, useState } from 'react'
import { useServices } from '../app/services'
import { restartGateway } from '../settings/gateway'
import { profileLabel } from '../settings/scope'
import { Button } from '../ui/button'
import type { Channels } from './use-channels'

interface Session {
  readonly client: WireClient
  readonly invite: TelegramInvitation
}

const discard = ({ client, invite }: Session) => {
  void client.call('messaging.telegramCancel', { pairing: invite.pairing }).catch(() => undefined)
}

const Qr = ({ invite }: { readonly invite: TelegramInvitation }) => {
  const { t } = useServices()
  const size = invite.qr.length
  const path = invite.qr
    .map((line, y) =>
      Array.from(
        line.matchAll(/1+/g),
        run => 'M' + run.index + ' ' + y + 'h' + run[0].length + 'v1H' + run.index + 'z',
      ).join(''),
    )
    .join('')
  return (
    <svg
      className="msg-qr"
      role="img"
      aria-label={t.t('messaging.telegramQr.scanHint')}
      viewBox={'0 0 ' + size + ' ' + size}
      shapeRendering="crispEdges"
    >
      <rect width={size} height={size} fill="white" />
      <path d={path} fill="black" />
    </svg>
  )
}

interface SetupProps {
  readonly data: Channels
  readonly channel: MessagingChannel
  readonly blocked: boolean
  readonly editing: (value: boolean) => void
}

/** Keep the original profile's client for polling and cancellation, even if the user
 * switches gateways while scanning the code. Bot credentials never enter this component. */
export const TelegramSetup = ({ data, channel, blocked, editing }: SetupProps) => {
  const services = useServices()
  const { t, backends, bridge, toasts } = services
  const [session, setSession] = useState<Session | null>(null)
  const [ready, setReady] = useState<TelegramStatus | null>(null)
  const [users, setUsers] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState('')
  const [remaining, setRemaining] = useState(0)
  const mounted = useRef(true)

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])
  useEffect(() => {
    if (!session) return
    const interval = window.setInterval(
      () => setRemaining(Math.max(0, Math.ceil(session.invite.expires_at - Date.now() / 1000))),
      1000,
    )
    return () => {
      window.clearInterval(interval)
      discard(session)
    }
  }, [session])
  useEffect(() => {
    if (!session || ready) return
    const { client, invite } = session
    let live = true
    const poll = async () => {
      try {
        const state = await client.call('messaging.telegramPoll', { pairing: invite.pairing })
        if (!live) return
        setError('')
        if (state.state === 'ready') {
          setReady(state)
          setUsers([state.owner ?? ''])
          return
        }
        if (state.state === 'expired') {
          setSession(null)
          editing(false)
          setError(t.t('messaging.telegramQr.pairingExpired'))
          return
        }
      } catch (reason) {
        if (!live) return
        if (Date.now() >= invite.expires_at * 1000) {
          setSession(null)
          editing(false)
          setError(t.t('messaging.telegramQr.pairingExpired'))
          return
        }
        setError(t.t('messaging.telegramQr.stillWaiting', { detail: String(reason) }))
      }
      timer = window.setTimeout(() => void poll(), 2000)
    }
    let timer = window.setTimeout(() => void poll(), 1200)
    return () => {
      live = false
      window.clearTimeout(timer)
    }
  }, [session, ready, editing, t])

  const reset = () => {
    setSession(null)
    setReady(null)
    setError('')
    editing(false)
  }
  const start = async () => {
    setBusy(true)
    setError('')
    setSaved('')
    editing(true)
    try {
      const client = await backends.client(data.profile)
      const invite = await client.call('messaging.telegramStart', { revision: channel.revision })
      if (!mounted.current) return discard({ client, invite })
      setRemaining(Math.max(0, Math.ceil(invite.expires_at - Date.now() / 1000)))
      setSession({ client, invite })
    } catch (reason) {
      setError(String(reason))
      editing(false)
    } finally {
      setBusy(false)
    }
  }
  const save = async () => {
    if (!session || !ready) return
    const ids = users.map(user => user.trim()).filter(Boolean)
    if (!ids.length) return setError(t.t('messaging.telegramQr.addAtLeastOne'))
    if (ids.some(id => !/^[0-9]+$/.test(id))) return setError(t.t('messaging.telegramQr.numericOnly'))
    setBusy(true)
    setError('')
    try {
      await session.client.call('messaging.telegramApply', {
        pairing: session.invite.pairing,
        allowed_users: ids,
      })
      const bot = ready.username ? '@' + ready.username.replace(/^@/, '') : 'Telegram'
      setSaved(bot)
      reset()
      toasts.show({ kind: 'success', title: bot, message: t.t('messaging.telegramQr.savedRestarting') })
      await restartGateway(services, data.profile)
      await data.refresh()
    } catch (reason) {
      setError(String(reason))
    } finally {
      setBusy(false)
    }
  }
  const time = Math.floor(remaining / 60) + ':' + String(remaining % 60).padStart(2, '0')
  return (
    <div className="msg-telegram">
      <div className="msg-line">
        <b>{t.t('messaging.telegramQr.quickSetup')}</b>
        {session && (
          <Button type="button" size="sm" variant="text" disabled={busy} onClick={reset}>
            {t.t('common.cancel')}
          </Button>
        )}
      </div>
      {!session && (
        <>
          <div className="msg-subtitle">{t.t('messaging.telegramQr.quickHelp')}</div>
          {saved ? (
            <strong role="status">{t.t('messaging.setupSaved', { name: saved })}</strong>
          ) : (
            channel.fields.some(
              field => field.name === 'TELEGRAM_BOT_TOKEN' && field.source !== 'missing',
            ) && <span className="msg-subtitle">{t.t('messaging.telegramQr.replaceWarning')}</span>
          )}
          <Button size="sm" type="button" disabled={busy || blocked} onClick={() => void start()}>
            {t.t(busy ? 'messaging.telegramQr.starting' : 'messaging.telegramQr.createWithQr')}
          </Button>
        </>
      )}
      {session && !ready && (
        <>
          <div className="msg-subtitle">{t.t('messaging.telegramQr.scanHint')}</div>
          <Qr invite={session.invite} />
          <div role="status">
            {t.t('messaging.telegramQr.waiting')} ·{' '}
            {t.t('messaging.telegramQr.expiresIn', { remaining: time })}
          </div>
          <Button
            size="sm"
            variant="outline"
            type="button"
            onClick={() => {
              void bridge.invoke('shell.openExternal', { url: session.invite.link }).then(
                ok => ok || setError(t.t('externalOpenFailed.message')),
                () => setError(t.t('externalOpenFailed.message')),
              )
            }}
          >
            {t.t('messaging.telegramQr.openTelegram')}
          </Button>
        </>
      )}
      {ready && (
        <>
          <b role="status">
            {t.t('messaging.telegramQr.ready')} · {ready.username ?? session?.invite.suggested_username}
          </b>
          {ready.owner && (
            <div className="msg-subtitle">
              {t.t('messaging.telegramQr.ownerDetected')} · {ready.owner}
            </div>
          )}
          <span>
            {t.t('messaging.telegramQr.allowedUsers')} · {profileLabel(data.profile)}
          </span>
          {users.map((user, index) => (
            <div className="msg-line" key={index}>
              <input
                disabled={busy}
                inputMode="numeric"
                aria-label={t.t('messaging.telegramQr.userIdPlaceholder') + ' ' + (index + 1)}
                placeholder={t.t('messaging.telegramQr.userIdPlaceholder')}
                value={user}
                onChange={e => setUsers(users.with(index, e.currentTarget.value))}
              />
              <Button
                size="sm"
                type="button"
                variant="text"
                disabled={busy}
                onClick={() => setUsers(users.toSpliced(index, 1))}
              >
                {t.t('messaging.removeListEntry')}
              </Button>
            </div>
          ))}
          <div className="msg-line">
            <Button
              size="sm"
              type="button"
              variant="outline"
              disabled={busy}
              onClick={() => setUsers([...users, ''])}
            >
              {t.t('messaging.telegramQr.add')}
            </Button>
            <Button size="sm" type="button" disabled={busy} onClick={() => void save()}>
              {t.t(busy ? 'messaging.telegramQr.applying' : 'messaging.telegramQr.saveAndRestart')}
            </Button>
          </div>
        </>
      )}
      {error && <div role="alert">{error}</div>}
    </div>
  )
}
