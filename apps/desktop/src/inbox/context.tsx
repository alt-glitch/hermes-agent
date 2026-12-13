/** The active agent's Inbox follows the window through pages, locale changes and reconnects. */

import { parseProfileId } from '@hermes/desktop-ipc'
import { newRequestId, RpcError, type SessionId } from '@hermes/wire'
import { createContext, useContext, useEffect, useMemo, type ReactNode } from 'react'

import { useChatProfile } from '../app/chat-profile'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { ALERTS_KEY, LEGACY_ALERTS, MUTED_KEY, readAlerts } from '../notify/preferences'
import { createInbox, inboxSource, type Inbox } from './store'

const Context = createContext<Inbox | null>(null)
const ALERT = 'inbox:'

export const InboxProvider = ({ children }: { readonly children: ReactNode }) => {
  const { backends, bridge, translator, toasts, prefs, kv, route, navigate, profiles } = useServices()
  const prefix = `${ALERT}${encodeURIComponent(backends.connection)}:`
  const active = useChatProfile()
  const query = useStore(route, value =>
    value.kind === 'page' && value.page === 'inbox' ? value.query : null,
  )
  const machine = query?.['connection']
  const named = parseProfileId(query?.['profile'] ?? '')
  const known = useStore(profiles.state, state => state.value?.profiles.some(owner => owner.name === named))
  const profile =
    named && known && (machine === undefined || machine === backends.connection) ? named : active
  const inbox = useMemo(
    () =>
      createInbox(
        profile,
        inboxSource(() => backends.client(profile)),
        items => {
          if (bridge.boot.window.kind !== 'main') return
          const t = translator.get()
          const single = items.length === 1 ? items[0] : undefined
          const title = single?.job_name ?? t.t('inbox.newResultsTitle', { count: items.length })
          const body = single ? single.preview || t.t('inbox.noPreview') : t.t('inbox.newResultsBody')
          toasts.show({ kind: 'info', title, message: body })
          const settings = prefs.get()
          const alerts = readAlerts(settings[ALERTS_KEY], kv.get(LEGACY_ALERTS))
          if (alerts.all === false || alerts.inbox === false || (!document.hidden && document.hasFocus()))
            return
          void bridge
            .invoke('notify.show', {
              id: `${prefix}${profile}:${newRequestId()}`,
              title: title.slice(0, 500),
              body: body.slice(0, 5000),
              silent: settings[MUTED_KEY] === 'true',
            })
            .catch(() => undefined)
        },
      ),
    [profile, backends, bridge, translator, toasts, prefs, kv, prefix],
  )
  useEffect(() => inbox.watch(), [inbox])
  useEffect(
    () =>
      bridge.on('notify.clicked', ({ id }) => {
        if (!id.startsWith(prefix)) return
        const owner = parseProfileId(id.slice(prefix.length).split(':')[0] ?? '')
        if (owner)
          navigate({
            kind: 'page',
            page: 'inbox',
            query: { profile: owner, connection: backends.connection },
          })
      }),
    [bridge, navigate, prefix, backends],
  )
  return <Context value={inbox}>{children}</Context>
}

export const useInbox = (): Inbox => {
  const inbox = useContext(Context)
  if (!inbox) throw new Error('Inbox view outside its window')
  return inbox
}

export const useHasInbox = (): boolean => {
  const { bridge } = useServices()
  const available = useStore(
    useInbox().state,
    state =>
      state.value !== null &&
      !(
        state.status === 'failed' &&
        state.error instanceof RpcError &&
        state.error.kind === 'method_not_found'
      ),
  )
  return bridge.boot.window.kind !== 'session' && available
}

export const InboxBadge = () => {
  const { t } = useServices()
  const count = useStore(useInbox().state, state => state.value?.unread_count ?? 0)
  if (!count) return null
  return (
    <span
      aria-label={t.t('inbox.unreadCount', { count })}
      className="ml-auto min-w-4 shrink-0 rounded-full bg-(--ui-control-active-background) px-1.5 text-center text-[0.625rem] font-semibold leading-4 text-foreground tabular-nums portal-nav-row-count"
      data-slot="inbox-nav-badge"
      role="status"
    >
      {count > 99 ? '99+' : count}
    </span>
  )
}

/** Opening a result through history or a restored tab clears the same watermark. */
export const useScheduledResult = (session: SessionId, fallback: 'closed' | 'running' | null) => {
  const { translator, toasts } = useServices()
  const inbox = useInbox()
  const profile = useChatProfile()
  const result = useStore(inbox.state, state =>
    profile === inbox.profile ? state.value?.items.find(item => item.session === session) : undefined,
  )
  const running = result?.running
  useEffect(() => {
    if (running === undefined) return
    let current = true
    void inbox.markRead(session).catch(() => {
      if (current) toasts.show({ kind: 'error', message: translator.get().t('inbox.markReadFailed') })
    })
    return () => {
      current = false
    }
  }, [inbox, running, session, translator, toasts])
  return running === undefined ? fallback : running ? 'running' : null
}
