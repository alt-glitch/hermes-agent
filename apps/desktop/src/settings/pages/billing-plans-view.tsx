/**
 * The plan on Settings > Account & Plan (main's `settings/billing/current-plan-card.tsx` CurrentPlanRow,
 * `plans-view.tsx` and `use-subscription-change.ts`): the plan row with its one action and the undo of a
 * scheduled change, and the Plans view: a card per tier, "Choose" on the Portal for a higher one, and for
 * a lower one an in-card quote (charging nothing) that the person confirms before it is scheduled for the
 * period's end. A refusal says why and offers its next step (allowing Remote Spending included); the
 * person then tries again themselves.
 */
import type { BillingRefusal, BillingState, PlanQuote } from '@hermes/wire'
import { useEffect, useRef, useState } from 'react'

import { useServices } from '../../app/services'
import { Button, Card, Section } from '../blocks'
import { SettingRow } from '../row'
import {
  creditsAmount,
  creditsDelta,
  formatBillingDate,
  formatMoney,
  formatRenews,
  pendingOf,
  planAction,
  planTiers,
  type TierView,
} from './billing-plans'
import { RefusalLine } from './billing-refusal'

/** An RPC that failed outright reads as main's transport refusal. */
const transport = (error: unknown): BillingRefusal => ({
  kind: 'refused',
  error: 'network_error',
  message: error instanceof Error ? error.message : String(error),
  portal_url: '',
  retry_after: null,
  actor: '',
  code: '',
  recovery: '',
})

const useOpen = () => {
  const { bridge } = useServices()
  return (url: string) => void bridge.invoke('shell.openExternal', { url }).catch(() => undefined)
}

/** The plan row: name, price and what happens next; "Change plan" / "View plans" or the Portal; Undo. */
export const CurrentPlanRow = ({
  data,
  onViewPlans,
  reload,
  hold,
}: {
  readonly data: BillingState
  readonly onViewPlans: () => void
  readonly reload: () => void
  readonly hold: (held: boolean) => void
}) => {
  const { t, backends } = useServices()
  const open = useOpen()
  const [undoing, setUndoing] = useState(false)
  // Undone: the button stays busy until the page has read the account again, never live against the old row.
  const [undoneOn, setUndoneOn] = useState<BillingState | null>(null)
  const busy = undoing || undoneOn === data
  const [refusal, setRefusal] = useState<BillingRefusal | null>(null)
  const running = useRef(false)
  const tiers = planTiers(data)
  const action = planAction(data, tiers)
  const pending = pendingOf(data)
  const price = data.tiers.find(tier => tier.current)?.price_usd ?? null
  const name = data.plan ?? t.t('settings.billing.state.planCard.freeTier')
  const card = 'settings.billing.state.planCard'
  const caption =
    data.subscribed === null
      ? t.t(`${card}.unavailableCaption`)
      : pending?.kind === 'downgrade'
        ? t.t(`${card}.downgradeCaption`, { tierName: pending.tierName, when: formatRenews(pending.at) })
        : pending?.kind === 'cancellation'
          ? t.t(`${card}.cancellationCaption`, { when: formatRenews(pending.at) })
          : data.subscribed
            ? t.t(`${card}.renewsCaption`, { date: formatBillingDate(data.cycle_ends_at) })
            : t.t(`${card}.noSubscriptionCaption`)
  // A chargeless undo with no confirm step; the button stays disabled through the reread that follows.
  const undo = async () => {
    if (running.current) return
    running.current = true
    setUndoing(true)
    setRefusal(null)
    const answer = await backends
      .client(backends.home())
      .then(client => client.call('subscription.resume'))
      .catch((error: unknown) => ({ message: '', refusal: transport(error) }))
    running.current = false
    setUndoing(false)
    if (answer.refusal !== null) return setRefusal(answer.refusal)
    setUndoneOn(data)
    reload()
  }
  const label =
    price === null ? name : `${name} · ${t.t('settings.billing.perMonth', { amount: formatMoney(price) })}`
  return (
    <SettingRow
      label={t.t('settings.billing.summary.plan')}
      description={`${label} · ${caption}`}
      status={refusal && <RefusalLine refusal={refusal} hold={hold} />}
      control={
        <span className="s-billing-actions">
          {action.kind === 'plans' && (
            <Button size="sm" onClick={onViewPlans}>
              {t.t(`settings.billing.plan.${action.label}`)}
            </Button>
          )}
          {pending && (
            <Button size="sm" tone="primary" disabled={busy} onClick={() => void undo()}>
              {t.t(busy ? 'settings.billing.plan.undoing' : 'settings.billing.plan.undo')}
            </Button>
          )}
          {action.kind === 'portal' && (
            <Button size="sm" onClick={() => open(action.url)}>
              {t.t('settings.billing.state.planCard.adjustPlanAction').replace(/\s*↗\s*$/, '')}
            </Button>
          )}
        </span>
      }
    />
  )
}

type Phase =
  | { readonly kind: 'previewing' }
  | { readonly kind: 'previewFailed'; readonly refusal: BillingRefusal }
  | { readonly kind: 'ready'; readonly quote: PlanQuote }
  | { readonly kind: 'scheduling'; readonly quote: PlanQuote }
  | { readonly kind: 'scheduleFailed'; readonly quote: PlanQuote; readonly refusal: BillingRefusal }

interface Change {
  readonly tier: TierView
  readonly phase: Phase
}

/**
 * One downgrade at a time: quote, confirm, schedule (main's useDowngradeFlow). A newer attempt or Cancel
 * discards an older answer; a second Confirm while one is committing sends nothing.
 */
const useDowngrade = (onScheduled: () => void) => {
  const { backends } = useServices()
  const [change, setChange] = useState<Change | null>(null)
  const run = useRef(0)
  const scheduling = useRef(false)
  useEffect(
    () => () => {
      run.current += 1
    },
    [],
  )
  const client = () => backends.client(backends.home())
  const begin = (tier: TierView) => {
    run.current += 1
    const id = run.current
    setChange({ tier, phase: { kind: 'previewing' } })
    void client()
      .then(wire => wire.call('subscription.preview', { subscription_type_id: tier.tierId }))
      .then(({ preview }) => preview)
      .catch(transport)
      .then(preview => {
        if (id === run.current)
          setChange({
            tier,
            phase:
              preview.kind === 'quote'
                ? { kind: 'ready', quote: preview }
                : { kind: 'previewFailed', refusal: preview },
          })
        return undefined
      })
  }
  const confirm = async () => {
    if (!change || scheduling.current) return
    const { tier, phase } = change
    if (phase.kind !== 'ready' && phase.kind !== 'scheduleFailed') return
    scheduling.current = true
    run.current += 1
    const id = run.current
    setChange({ tier, phase: { kind: 'scheduling', quote: phase.quote } })
    const answer = await client()
      .then(wire => wire.call('subscription.change', { subscription_type_id: tier.tierId }))
      .catch((error: unknown) => ({ message: '', refusal: transport(error) }))
    scheduling.current = false
    if (id !== run.current) return
    if (answer.refusal !== null) {
      // Left open: the same button becomes "Try again" once the person has done what the refusal asks.
      setChange({ tier, phase: { kind: 'scheduleFailed', quote: phase.quote, refusal: answer.refusal } })
      return
    }
    setChange(null)
    onScheduled()
  }
  const cancel = () => {
    run.current += 1
    setChange(null)
  }
  return { change, begin, confirm, cancel, mutating: change?.phase.kind === 'scheduling' }
}

type Flow = ReturnType<typeof useDowngrade>

const Confirm = ({
  flow,
  change,
  hold,
}: {
  readonly flow: Flow
  readonly change: Change
  readonly hold: (held: boolean) => void
}) => {
  const { t } = useServices()
  const panel = useRef<HTMLDivElement>(null)
  useEffect(() => {
    panel.current?.focus()
  }, [])
  const { phase, tier } = change
  const p = 'settings.billing.plan'
  const quote = phase.kind === 'previewing' || phase.kind === 'previewFailed' ? null : phase.quote
  const delta = quote === null ? null : creditsDelta(quote.monthly_credits_delta)
  const message =
    phase.kind === 'previewing'
      ? t.t(`${p}.checkingChange`)
      : quote === null
        ? null
        : quote.effect === 'blocked'
          ? quote.reason || t.t(`${p}.cannotChange`)
          : quote.effect === 'no_op'
            ? t.t(`${p}.alreadyOn`, { name: quote.target_tier_name || tier.name })
            : quote.effect === 'scheduled'
              ? t.t(`${p}.effectScheduled`, {
                  targetName: quote.target_tier_name || tier.name,
                  effectiveAt: formatBillingDate(quote.effective_at),
                  creditsDelta: delta === null ? '' : t.t('settings.billing.perMonth', { amount: delta }),
                })
              : t.t(`${p}.notScheduleable`)
  const refusal = phase.kind === 'previewFailed' || phase.kind === 'scheduleFailed' ? phase.refusal : null
  const busy = phase.kind === 'previewing' || phase.kind === 'scheduling'
  const canConfirm =
    (phase.kind === 'ready' && phase.quote.effect === 'scheduled') ||
    phase.kind === 'scheduling' ||
    phase.kind === 'scheduleFailed'
  return (
    <div className="s-plan-confirm" ref={panel} role="status" aria-live="polite" tabIndex={-1}>
      {message && <span className="s-plan-caption">{message}</span>}
      {refusal && <RefusalLine refusal={refusal} hold={hold} />}
      <span className="s-billing-actions">
        {phase.kind === 'previewFailed' ? (
          <Button size="sm" tone="primary" disabled={busy} onClick={() => flow.begin(tier)}>
            {t.t(`${p}.tryAgain`)}
          </Button>
        ) : canConfirm ? (
          <Button size="sm" tone="primary" disabled={busy} onClick={() => void flow.confirm()}>
            {t.t(
              phase.kind === 'scheduling'
                ? `${p}.scheduling`
                : phase.kind === 'scheduleFailed'
                  ? `${p}.tryAgain`
                  : `${p}.confirmDowngrade`,
            )}
          </Button>
        ) : null}
        <Button size="sm" disabled={busy} onClick={flow.cancel}>
          {t.t(`${p}.cancel`)}
        </Button>
      </span>
    </div>
  )
}

const PlanCard = ({
  tier,
  flow,
  hold,
}: {
  readonly tier: TierView
  readonly flow: Flow
  readonly hold: (held: boolean) => void
}) => {
  const { t } = useServices()
  const open = useOpen()
  const card = useRef<HTMLDivElement>(null)
  const confirming = flow.change?.tier.tierId === tier.tierId ? flow.change : null
  const was = useRef(false)
  // The confirm panel closed (cancelled or scheduled): focus comes back to this card, never left on nothing.
  useEffect(() => {
    if (was.current && !confirming) card.current?.focus()
    was.current = confirming !== null
  }, [confirming])
  const credits = creditsAmount(tier.monthlyCredits)
  const p = 'settings.billing.plan'
  return (
    <div className="s-plan-card" data-state={tier.state} ref={card} tabIndex={-1} aria-label={tier.name}>
      <span className="s-plan-name">{tier.name}</span>
      {tier.price !== null && (
        <span className="s-plan-caption">
          {t.t('settings.billing.perMonth', { amount: formatMoney(tier.price) })}
        </span>
      )}
      {credits && (
        <span className="s-plan-caption">{t.t('settings.billing.creditsPerMonth', { amount: credits })}</span>
      )}
      <span className="s-plan-foot">
        {tier.state === 'current' && <span className="s-pill">{t.t(`${p}.current`)}</span>}
        {tier.state === 'scheduled' && <span className="s-pill">{t.t(`${p}.scheduled`)}</span>}
        {tier.state === 'upgrade' && (
          <Button size="sm" onClick={() => open(tier.url)}>
            {t.t('settings.billing.state.planCard.chooseAction').replace(/\s*↗\s*$/, '')}
          </Button>
        )}
        {tier.state === 'downgrade' &&
          (confirming ? (
            <Confirm flow={flow} change={confirming} hold={hold} />
          ) : (
            // Off while another card's change is committing: one change at a time.
            <Button size="sm" disabled={flow.mutating} onClick={() => flow.begin(tier)}>
              {t.t(`${p}.downgrade`)}
            </Button>
          ))}
      </span>
    </div>
  )
}

export const PlansView = ({
  data,
  onBack,
  onScheduled,
  hold,
}: {
  readonly data: BillingState
  readonly onBack: () => void
  /** After a downgrade is scheduled: the overview shows the pending change and its Undo. */
  readonly onScheduled: () => void
  readonly hold: (held: boolean) => void
}) => {
  const { t } = useServices()
  const flow = useDowngrade(onScheduled)
  const tiers = planTiers(data)
  const p = 'settings.billing.plan'
  return (
    <Section
      title={t.t(`${p}.title`)}
      aside={
        <Button size="sm" tone="ghost" label={t.t(`${p}.backAria`)} disabled={flow.mutating} onClick={onBack}>
          ‹
        </Button>
      }
    >
      {tiers.length > 0 ? (
        <div className="s-plan-grid">
          {tiers.map(tier => (
            <PlanCard key={tier.tierId || tier.name} tier={tier} flow={flow} hold={hold} />
          ))}
        </div>
      ) : (
        <Card>
          <p className="s-plan-caption">{t.t(`${p}.empty`)}</p>
        </Card>
      )}
    </Section>
  )
}
