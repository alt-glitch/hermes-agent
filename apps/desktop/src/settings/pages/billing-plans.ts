/**
 * The plan part of Settings > Account & Plan, decided from `billing.state` (main's derivePlanCard,
 * derivePlanTiers and pendingTransition in `settings/billing/use-billing-state.ts`):
 *
 * - Plans-capable: a personal (not team) subscription the Portal says this person may change, whose
 *   subscription read answered. Only then does the page offer anything in-app.
 * - The grid: the tiers low to high. The current one is inert; with no subscription the lowest tier
 *   stands in as current (no "subscribe to Free"). A scheduled downgrade's target is inert
 *   (`scheduled`, matched by name: the Portal sends no id for it). Below the current tier is an
 *   in-app downgrade (quoted, then scheduled at the period's end); above it is "Choose", the Portal's
 *   manage-subscription page with the tier picked (`org_id` + `plan`).
 * - The plan row: "Change plan" (subscribed) or "View plans" only when capable and the grid has
 *   something to do; otherwise the Portal's "Adjust plan" link, so nobody is left on an info-only row.
 * - A pending change: a scheduled downgrade wins over a cancellation when both are set; either is
 *   undone by `subscription.resume`.
 */
import type { BillingState, BillingTier } from '@hermes/wire'

/** The Portal main falls back to when no answer names one. */
export const FALLBACK_PORTAL_BILLING_URL = 'https://portal.nousresearch.com/billing'

export type Pending =
  | { readonly kind: 'downgrade'; readonly tierName: string; readonly at: string }
  | { readonly kind: 'cancellation'; readonly at: string }

type Choice =
  | { readonly state: 'current' | 'scheduled' | 'downgrade' }
  | { readonly state: 'upgrade'; readonly url: string }

export type TierView = {
  readonly tierId: string
  readonly name: string
  /** Dollars a month as a decimal string; null when the Portal sent none. */
  readonly price: string | null
  readonly monthlyCredits: string | null
} & Choice

const viewOf = (tier: BillingTier, choice: Choice): TierView => ({
  tierId: tier.tier_id,
  name: tier.name,
  price: tier.price_usd,
  monthlyCredits: tier.monthly_credits,
  ...choice,
})

export type PlanAction =
  | { readonly kind: 'plans'; readonly label: 'changePlan' | 'viewPlans' }
  | { readonly kind: 'portal'; readonly url: string }

export const pendingOf = (data: BillingState): Pending | null =>
  data.pending_tier_name && data.pending_at
    ? { kind: 'downgrade', tierName: data.pending_tier_name, at: data.pending_at }
    : data.cancel_at_period_end && data.cancellation_effective_at
      ? { kind: 'cancellation', at: data.cancellation_effective_at }
      : null

/** `subscribed` is null when the subscription read did not answer: nothing in-app then. */
export const plansCapable = (data: BillingState): boolean =>
  data.subscribed !== null && !data.team && data.can_change_plan

/**
 * main's buildManageSubscriptionUrl: the Portal's manage-subscription page on the account's Portal
 * (else the known one), with the organisation and the picked tier, never dropped for want of a URL.
 */
export const manageSubscriptionUrl = (data: BillingState, tierId?: string): string => {
  for (const candidate of [data.portal_url, FALLBACK_PORTAL_BILLING_URL]) {
    if (!candidate) continue
    try {
      const url = new URL('/manage-subscription', new URL(candidate).origin)
      if (data.org_id) url.searchParams.set('org_id', data.org_id)
      if (tierId) url.searchParams.set('plan', tierId)
      return url.toString()
    } catch {
      // a malformed Portal URL: try the next one
    }
  }
  return FALLBACK_PORTAL_BILLING_URL
}

export const planTiers = (data: BillingState): readonly TierView[] => {
  if (!plansCapable(data)) return []
  const grid = data.tiers.toSorted((a, b) => a.tier_order - b.tier_order)
  const current = grid.find(tier => tier.current) ?? (data.subscribed === false ? grid[0] : undefined)
  const pending = pendingOf(data)
  const scheduled = pending?.kind === 'downgrade' ? pending.tierName : null
  return grid.map(tier =>
    tier === current
      ? viewOf(tier, { state: 'current' })
      : scheduled !== null && tier.name === scheduled
        ? viewOf(tier, { state: 'scheduled' })
        : current && tier.tier_order < current.tier_order
          ? viewOf(tier, { state: 'downgrade' })
          : viewOf(tier, { state: 'upgrade', url: manageSubscriptionUrl(data, tier.tier_id) }),
  )
}

/** The plan row's one action: the in-app grid when it has something to do, else the Portal. */
export const planAction = (data: BillingState, tiers: readonly TierView[]): PlanAction =>
  plansCapable(data) && tiers.some(tier => tier.state === 'upgrade' || tier.state === 'downgrade')
    ? { kind: 'plans', label: data.subscribed ? 'changePlan' : 'viewPlans' }
    : { kind: 'portal', url: manageSubscriptionUrl(data) }

/** main's parseAmount: a decimal string, with any `$`, commas or spaces ignored. */
const amountOf = (value: string | null): number | null => {
  if (value === null) return null
  const parsed = Number(value.replace(/[$,\s]/g, ''))
  return value.trim() !== '' && Number.isFinite(parsed) ? parsed : null
}

/** main's formatMoney: always "$", cents only when there are any; "—" for nothing. */
export const formatMoney = (value: string | null): string => {
  const amount = amountOf(value)
  if (amount === null) return '—'
  const cents = amount % 1 === 0 ? 0 : 2
  return new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: cents,
    maximumFractionDigits: cents,
  }).format(amount)
}

/** "$110 credits/mo" material: the amount when it is a positive number of dollars, else null. */
export const creditsAmount = (monthlyCredits: string | null): string | null => {
  const amount = amountOf(monthlyCredits)
  return amount !== null && amount > 0 ? formatMoney(monthlyCredits) : null
}

/** A quote's monthly-credits change as signed dollars ("−$88"); null for none or zero (the line hides). */
export const creditsDelta = (delta: string | null): string | null => {
  const amount = amountOf(delta)
  if (amount === null || amount === 0) return null
  return `${amount < 0 ? '−' : '+'}${formatMoney(String(Math.abs(amount)))}`
}

/** main's formatBillingDate: "15 Jan 2027" in the person's locale; "—" for nothing readable. */
export const formatBillingDate = (value: string | null): string => {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? '—'
    : new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', year: 'numeric' }).format(date)
}

/** main's format_renews (the server's `*_display` for a pending change): "Jul 24, 2026", the ISO date's own day. */
export const formatRenews = (value: string): string => {
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? value
    : new Intl.DateTimeFormat('en-US', {
        month: 'short',
        day: 'numeric',
        year: 'numeric',
        timeZone: 'UTC',
      }).format(date)
}
