/** A reminder belongs to one attached profile. A notification never authorizes a write. */
import type { Hello, PruneDecision, WireClient } from '@hermes/wire'
import { useEffect, useRef, useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { DialogFrame } from '../menus/dialogs'

interface Review {
  readonly client: WireClient
  readonly offer: string
  readonly message: string
  readonly details: readonly string[]
  current(): boolean
}

export const HistoryReminder = () => {
  const { workspace, backends } = useServices()
  const { profile, route } = useStore(workspace.tabs.active)
  const online = useStore(backends.attached(profile))
  const [seen] = useState(() => new WeakSet<Hello>())
  if (!online) return null
  if (
    route.kind === 'session' &&
    route.owner &&
    (route.owner.connection !== backends.connection || route.owner.profile !== profile)
  )
    return null
  return <Reminder key={profile} profile={profile} seen={seen} />
}

function Reminder({ profile, seen }: { profile: string; seen: WeakSet<Hello> }) {
  const { backends, t, toasts, workspace } = useServices()
  const [review, setReview] = useState<Review | null>(null)
  const title = t.t('notifications.retention.title', { profile })
  useEffect(() => {
    let active = true
    let toast: string | undefined
    const load = async () => {
      const client = await backends.client(profile)
      // A reconnect reuses the client, but replaces its handshake.
      const hello = client.hello
      if (!active || hello?.profile !== profile || seen.has(hello)) return
      const current = () =>
        active &&
        client.hello === hello &&
        backends.attached(profile).get() &&
        workspace.tabs.active.get().profile === profile
      const { offer, lines } = await client.call('sessions.prune_advice', {})
      const message = lines[0]
      if (!current() || !offer || !message) return
      seen.add(hello)
      toast = toasts.show({
        kind: 'warning',
        title,
        message,
        action: {
          label: t.t('notifications.retention.review'),
          run: () => {
            // The last line lists commands for chat clients. Portal has buttons instead.
            if (current()) setReview({ client, offer, message, details: lines.slice(1, -1), current })
          },
        },
      })
    }
    // This is optional advice. Offline and earlier gateways can still start a conversation.
    void load().catch(() => undefined)
    return () => {
      active = false
      if (toast !== undefined) toasts.dismiss(toast)
    }
  }, [backends, profile, seen, t, title, toasts, workspace])
  if (!review) return null
  return <ReviewDialog review={review} title={title} close={() => setReview(null)} />
}

function ReviewDialog({ review, title, close }: { review: Review; title: string; close: () => void }) {
  const { t } = useServices()
  const [state, setState] = useState<'ready' | 'saving' | 'failed'>('ready')
  const submitted = useRef(false)
  const decide = async (action: PruneDecision['action']) => {
    if (submitted.current) return
    if (!review.current()) return close()
    submitted.current = true
    setState('saving')
    try {
      await review.client.call('sessions.prune_decide', { offer: review.offer, action })
      close()
    } catch {
      // A stale choice or a lost reply needs a fresh offer before another attempt.
      setState('failed')
    }
  }
  return (
    <DialogFrame
      open
      onOpenChange={open => {
        if (!open) close()
      }}
      title={title}
      description={review.message}
    >
      <div className="grid gap-3 overflow-y-auto max-h-[45vh]">
        {review.details.map(line => (
          <p key={line} className="app-dialog-description">
            {line}
          </p>
        ))}
      </div>
      {state === 'failed' ? (
        <>
          <p className="app-dialog-error" role="alert">
            {t.t('notifications.retention.failed')}
          </p>
          <div className="app-dialog-footer">
            <button type="button" className="app-dialog-button" onClick={close}>
              {t.t('common.close')}
            </button>
          </div>
        </>
      ) : (
        <div className="app-dialog-footer flex-wrap">
          {(['later', 'off', 'on'] as const).map(action => (
            <button
              key={action}
              className="app-dialog-button"
              data-retention={action}
              data-variant={action === 'on' ? 'danger' : undefined}
              disabled={state === 'saving'}
              type="button"
              onClick={() => void decide(action)}
            >
              {t.t(`notifications.retention.${action}`)}
            </button>
          ))}
        </div>
      )}
    </DialogFrame>
  )
}
