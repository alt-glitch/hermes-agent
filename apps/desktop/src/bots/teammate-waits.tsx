/**
 * "Waiting on teammates": a compact card above a bot's Bot Chat composer listing every `message_agent` request
 * from THIS bot that has not been answered yet: who it went to, where it stands (queued, picked up, working,
 * waiting on you, failed with its reason) and for how long. Open fronts the teammate's chat (where its question or
 * approval card is); Dismiss hides a failure.
 *
 * Read-only: the rows come from `bots.deliveries` on the sender's backend, polled every 5 s. Nothing here can
 * resend; an unknown outcome is shown as unknown, with the rule spelled out, never retried.
 *
 * main: plugins/hermes-bots/teammate-waits.tsx (markup, dismiss persistence, stale rows on a failed poll, a missing
 * method meaning no strip, Open never routing to the sender's own chat).
 */

import { RpcError, type SessionId, type TeammateDelivery } from '@hermes/wire'
import { useEffect, useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { useCommands } from '../commands/commands'
import { profileLabel } from '../profiles/label'
import { AgentOrb } from '../ui/agent-orb'
import { Button } from '../ui/button'
import { Codicon } from '../ui/icon'
import {
  compactAge,
  DISMISSED_KEY,
  failureReason,
  REASON_CODES,
  readDismissed,
  type Reasons,
  visibleDeliveries,
} from './teammate-waits-rules'

const POLL_MS = 5_000

interface Poll {
  readonly rows: readonly TeammateDelivery[]
  readonly stale: boolean
  readonly at: number
}

/** The open requests of *profile*'s Bot Chat, or null while *session* is not that chat. A failed poll keeps the
 * last rows, marked stale; a backend without the method has no strip. */
const useDeliveries = (profile: string, session: SessionId): Poll | null => {
  const { backends } = useServices()
  const [poll, setPoll] = useState<Poll | null>(null)
  useEffect(() => {
    let stopped = false
    let timer: ReturnType<typeof setTimeout> | undefined
    let mine: boolean | null = null
    setPoll(null)
    const run = async () => {
      try {
        const client = await backends.client(profile)
        if (mine === null) mine = (await client.call('bots.get')).session?.id === session
        if (!mine || stopped) return
        const { deliveries } = await client.call('bots.deliveries')
        if (!stopped) setPoll({ rows: deliveries, stale: false, at: Date.now() })
      } catch (error) {
        if (error instanceof RpcError && error.kind === 'method_not_found') return
        if (!stopped) setPoll(last => (last ? { ...last, stale: true, at: Date.now() } : last))
      }
      if (!stopped) timer = setTimeout(() => void run(), POLL_MS)
    }
    void run()
    return () => {
      stopped = true
      clearTimeout(timer)
    }
  }, [backends, profile, session])
  return poll
}

interface RowProps {
  readonly row: TeammateDelivery
  readonly now: number
  readonly sender: string
  readonly onDismiss: (delivery: string) => void
}

const DeliveryRow = ({ row, now, sender, onDismiss }: RowProps) => {
  const services = useServices()
  const { t } = services
  const { bots } = useCommands()
  const teammate = useStore(services.profiles.state, state =>
    row.target === sender ? undefined : state.value?.profiles.find(p => p.name === row.target),
  )
  const reasonWords = Object.fromEntries(
    REASON_CODES.map(code => [code, t.t(`plugins.hermesBots.waiting.reasons.${code}`)]),
  ) as Record<keyof Reasons, string>
  const unknown = row.state === 'failed' && row.reason === 'unknown_outcome'
  const label =
    row.state === 'waiting_on_you'
      ? t.t(
          row.waiting_on === 'approval'
            ? 'plugins.hermesBots.waiting.waitingApproval'
            : 'plugins.hermesBots.waiting.waitingClarify',
        )
      : row.state === 'failed'
        ? unknown
          ? t.t('plugins.hermesBots.waiting.unknownOutcome')
          : t.t('plugins.hermesBots.waiting.failed', {
              reason: failureReason(row.reason, row.error, reasonWords),
            })
        : t.t(`plugins.hermesBots.waiting.${row.state}`)
  return (
    <li className="flex min-w-0 items-center gap-2 py-0.5" data-delivery-state={row.state}>
      <AgentOrb className="teammate-wait-orb" profile={row.target} />
      <span className="max-w-[9rem] shrink-0 truncate font-medium text-(--ui-text-secondary)">
        {teammate ? profileLabel(teammate) : row.target_handle || row.target}
      </span>
      <span
        className={
          row.state === 'waiting_on_you'
            ? 'min-w-0 truncate font-medium text-(--ui-accent)'
            : row.state === 'failed'
              ? 'min-w-0 truncate text-destructive'
              : 'min-w-0 truncate text-(--ui-text-tertiary)'
        }
        title={row.error || row.preview || label}
      >
        {label}
      </span>
      <span className="ml-auto shrink-0 tabular-nums text-(--ui-text-quaternary)">
        {compactAge(row.since, now)}
      </span>
      <Button
        disabled={!teammate}
        onClick={teammate ? () => void bots.open(teammate.name) : undefined}
        size="micro"
        type="button"
        variant="ghost"
      >
        {t.t('plugins.hermesBots.waiting.open')}
      </Button>
      {row.state === 'failed' ? (
        <Button
          aria-label={t.t('plugins.hermesBots.waiting.dismiss')}
          onClick={() => onDismiss(row.delivery_id)}
          size="icon-xs"
          type="button"
          variant="ghost"
        >
          <Codicon name="close" />
        </Button>
      ) : null}
    </li>
  )
}

export const TeammateWaits = ({
  profile,
  session,
}: {
  readonly profile: string
  readonly session: SessionId
}) => {
  const { t, kv } = useServices()
  const poll = useDeliveries(profile, session)
  const [dismissed, setDismissed] = useState(() => readDismissed(kv))
  // Persisted, so a restart does not bring a dismissed failure back for the rest of its day.
  const dismiss = (delivery: string) => {
    const next = { ...readDismissed(kv), [delivery]: true as const }
    kv.set(DISMISSED_KEY, JSON.stringify(next))
    setDismissed(next)
  }
  useEffect(() => kv.subscribe(key => key === DISMISSED_KEY && setDismissed(readDismissed(kv))), [kv])
  const rows = visibleDeliveries(poll?.rows ?? [], dismissed)
  if (!poll || !rows.length) return null
  const anyUnknown = rows.some(row => row.reason === 'unknown_outcome')
  const title = t.t('plugins.hermesBots.waiting.title')
  return (
    <section
      aria-label={title}
      className="rounded-md border border-(--ui-stroke-tertiary) bg-(--ui-bg-secondary) px-2 py-1 text-xs"
      data-slot="teammate-waits"
    >
      <div
        className="flex items-center gap-1 font-medium text-(--ui-text-secondary)"
        title={t.t('plugins.hermesBots.waiting.neverResent')}
      >
        <Codicon name="comment-discussion" />
        {title}
      </div>
      <ul className={poll.stale ? 'm-0 list-none p-0 opacity-60' : 'm-0 list-none p-0'}>
        {rows.map(row => (
          <DeliveryRow key={row.delivery_id} now={poll.at} row={row} sender={profile} onDismiss={dismiss} />
        ))}
      </ul>
      {poll.stale ? (
        <p className="m-0 pt-0.5 text-(--ui-text-tertiary)">{t.t('plugins.hermesBots.waiting.stale')}</p>
      ) : null}
      {anyUnknown ? (
        <p className="m-0 pt-0.5 text-(--ui-text-tertiary)">
          {t.t('plugins.hermesBots.waiting.neverResent')}
        </p>
      ) : null}
    </section>
  )
}
