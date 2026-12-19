/** The group page's row for a member on another computer: its state, Retry, and Start again without. */

import type { GroupMember } from '@hermes/wire'
import { useState } from 'react'

import type { Translator } from '../i18n/load'
import { ConfirmDialog } from '../menus/dialogs'
import { Button } from '../ui/button'
import { memberId } from './group-history'
import type { PeerSeats } from './group-peer-seats'

const describe = (error: unknown) => (error instanceof Error ? error.message : String(error))

/** A member on another computer that has not joined, lost its access, or was away: why, and Retry (main's rows). */
export const PeerState = ({
  member,
  peers,
  t,
  canLeave,
}: {
  member: GroupMember
  peers: PeerSeats
  t: Translator
  /** main offers it only while the group would keep two members. */
  canLeave: boolean
}) => {
  const [leaving, setLeaving] = useState(false)
  const [failure, setFailure] = useState('')
  const id = memberId(member)
  const status = peers.routes.get(id)?.status ?? 'missing'
  const reason = peers.failed.get(id)
  if (status === 'ready' && !reason) return null
  const name = '@' + member.handle
  const [badge, text] =
    status === 'needs_reauthorization'
      ? (['peerRejoinBadge', 'peerRejoin'] as const)
      : status === 'unavailable'
        ? (['peerOfflineBadge', 'peerAway'] as const)
        : (['peerNotJoinedBadge', 'peerNotJoined'] as const)
  return (
    <small className="group-peer-state" role="status">
      <span className="group-peer-badge">{t.t(`plugins.hermesBots.canonical.${badge}`)}</span>{' '}
      {reason === 'peer_connection_missing'
        ? t.t('plugins.hermesBots.canonical.peerJoinConnect', { name })
        : reason
          ? t.t('plugins.hermesBots.canonical.peerRetryFailed', { name }) + ` (${reason})`
          : t.t(`plugins.hermesBots.canonical.${text}`, { name })}{' '}
      <Button
        size="xs"
        variant="secondary"
        type="button"
        disabled={peers.seating.has(id)}
        onClick={() => peers.retry(member)}
      >
        {t.t('common.retry')}
      </Button>
      {canLeave && (
        <Button size="xs" variant="ghost" type="button" onClick={() => setLeaving(true)}>
          {t.t('plugins.hermesBots.canonical.peerStartWithout', { name })}
        </Button>
      )}
      {leaving && (
        <ConfirmDialog
          open
          onOpenChange={open => {
            if (!open) setLeaving(false)
          }}
          title={t.t('plugins.hermesBots.canonical.peerStartWithout', { name })}
          description={t.t('plugins.hermesBots.canonical.peerStartWithoutConfirm')}
          confirmLabel={t.t('plugins.hermesBots.canonical.peerStartWithout', { name })}
          busyLabel={t.t('plugins.hermesBots.canonical.peerStartWithout', { name })}
          failedLabel={failure}
          onConfirm={async () => {
            try {
              await peers.startWithout(member)
            } catch (error) {
              setFailure(describe(error))
              throw error
            }
          }}
        />
      )}
    </small>
  )
}
