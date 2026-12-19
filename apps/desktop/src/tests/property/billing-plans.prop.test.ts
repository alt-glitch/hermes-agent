/** The plans grid and the plan row's action (main settings/billing/use-billing-state.test.ts: derivePlanCard,
 *  derivePlanTiers, buildManageSubscriptionUrl), as cases from main's tests and over generated catalogues. */
import type { BillingState, BillingTier } from '@hermes/wire'
import { expect, test } from 'bun:test'
import fc from 'fast-check'

import {
  creditsAmount,
  creditsDelta,
  formatRenews,
  manageSubscriptionUrl,
  pendingOf,
  planAction,
  planTiers,
} from '../../settings/pages/billing-plans'

const tier = (name: string, order: number, current = false): BillingTier => ({
  name,
  price_usd: String(order * 20),
  monthly_credits: String(order * 22),
  current,
  tier_id: name.toLowerCase(),
  tier_order: order,
})

const ready = (rest: Partial<BillingState> = {}): BillingState => ({
  status: 'ready',
  portal_url: 'https://portal.nousresearch.com/orgs/acme/billing',
  organization: 'Acme',
  role: 'OWNER',
  balance_usd: '12.5',
  monthly_cap_usd: null,
  auto_refill: false,
  refill_threshold_usd: null,
  refill_to_usd: null,
  keep_going: null,
  plan: 'Plus',
  subscribed: true,
  monthly_credits: '22',
  credits_remaining: '10',
  cycle_ends_at: '2027-01-15T00:00:00Z',
  cancel_at_period_end: false,
  tiers: [tier('Free', 0), tier('Plus', 1, true), tier('Super', 2), tier('Ultra', 3)],
  can_change_plan: true,
  team: false,
  pending_tier_name: '',
  pending_at: '',
  cancellation_effective_at: '',
  org_id: 'org_personal_plus',
  monthly_spent_usd: null,
  monthly_cap_default: false,
  ...rest,
})

const states = (data: BillingState) => planTiers(data).map(view => `${view.name}:${view.state}`)

test('a subscriber: the current tier inert, lower tiers downgrade in-app, higher ones Choose on the Portal', () => {
  const data = ready()
  expect(states(data)).toEqual(['Free:downgrade', 'Plus:current', 'Super:upgrade', 'Ultra:upgrade'])
  expect(planTiers(data).find(view => view.name === 'Super')).toMatchObject({
    url: 'https://portal.nousresearch.com/manage-subscription?org_id=org_personal_plus&plan=super',
  })
  expect(planAction(data, planTiers(data))).toEqual({ kind: 'plans', label: 'changePlan' })
})

test('the scheduled downgrade target is inert while the other tiers stay actionable', () => {
  const data = ready({ pending_tier_name: 'Free', pending_at: '2027-01-15T00:00:00Z' })
  expect(states(data)).toEqual(['Free:scheduled', 'Plus:current', 'Super:upgrade', 'Ultra:upgrade'])
  expect(pendingOf(data)).toEqual({ kind: 'downgrade', tierName: 'Free', at: '2027-01-15T00:00:00Z' })
})

test('a pending downgrade wins over a cancellation; a cancellation marks nothing in the grid', () => {
  const both = ready({
    pending_tier_name: 'Free',
    pending_at: '2026-08-15T00:00:00Z',
    cancel_at_period_end: true,
    cancellation_effective_at: '2026-09-01T00:00:00Z',
  })
  expect(pendingOf(both)).toMatchObject({ kind: 'downgrade', tierName: 'Free' })
  const cancelling = ready({ cancel_at_period_end: true, cancellation_effective_at: '2026-09-01T00:00:00Z' })
  expect(pendingOf(cancelling)).toEqual({ kind: 'cancellation', at: '2026-09-01T00:00:00Z' })
  expect(states(cancelling).some(row => row.endsWith(':scheduled'))).toBe(false)
  expect(formatRenews('2026-08-15T00:00:00Z')).toBe('Aug 15, 2026')
})

test('no subscription: the lowest tier stands in as current and every paid tier is an upgrade', () => {
  const data = ready({
    subscribed: false,
    plan: null,
    tiers: [tier('Free', 0), tier('Plus', 1), tier('Super', 2)],
  })
  expect(states(data)).toEqual(['Free:current', 'Plus:upgrade', 'Super:upgrade'])
  expect(planAction(data, planTiers(data))).toEqual({ kind: 'plans', label: 'viewPlans' })
})

test('a grandfathered current tier is inert and orders the others against it', () => {
  const data = ready({ tiers: [tier('Basic', 0), tier('Legacy', 1, true), tier('Ultra', 2)] })
  expect(states(data)).toEqual(['Basic:downgrade', 'Legacy:current', 'Ultra:upgrade'])
})

test('a top-tier subscriber keeps the in-app button: the downgrades below are actions', () => {
  const data = ready({ tiers: [tier('Free', 0), tier('Ultra', 1, true)] })
  expect(planAction(data, planTiers(data))).toEqual({ kind: 'plans', label: 'changePlan' })
})

test('teams, non-changers, an unanswered subscription read, a lone current tier and an empty catalogue get the Portal', () => {
  const portal = {
    kind: 'portal' as const,
    url: 'https://portal.nousresearch.com/manage-subscription?org_id=org_personal_plus',
  }
  for (const data of [
    ready({ team: true }),
    ready({ can_change_plan: false }),
    ready({ subscribed: null }),
    ready({ tiers: [tier('Solo', 0, true)] }),
    ready({ subscribed: false, tiers: [] }),
  ])
    expect(planAction(data, planTiers(data))).toEqual(portal)
  expect(planTiers(ready({ team: true }))).toEqual([])
})

test("the manage link keeps org_id and plan whatever Portal URL there is (main's buildManageSubscriptionUrl)", () => {
  expect(
    manageSubscriptionUrl(ready({ portal_url: 'https://billing.example.com/x', org_id: 'sid-5' }), 'plus1'),
  ).toBe('https://billing.example.com/manage-subscription?org_id=sid-5&plan=plus1')
  expect(manageSubscriptionUrl(ready({ portal_url: null, org_id: 'org_x' }), 'plus')).toBe(
    'https://portal.nousresearch.com/manage-subscription?org_id=org_x&plan=plus',
  )
  expect(manageSubscriptionUrl(ready({ portal_url: 'not a url', org_id: '' }))).toBe(
    'https://portal.nousresearch.com/manage-subscription',
  )
})

test('money as main shows it: credits a month only when positive, a signed delta, none for zero', () => {
  expect(creditsAmount('110')).toBe('$110')
  expect(creditsAmount('0')).toBeNull()
  expect(creditsAmount('0.1')).toBe('$0.10')
  expect(creditsDelta('-88')).toBe('−$88')
  expect(creditsDelta('12.5')).toBe('+$12.50')
  expect(creditsDelta('0')).toBeNull()
  expect(creditsDelta(null)).toBeNull()
})

const catalogue = fc.uniqueArray(fc.nat(6), { minLength: 0, maxLength: 5 }).chain(orders =>
  fc.record({
    orders: fc.constant(orders),
    current: fc.option(fc.nat(Math.max(0, orders.length - 1)), { nil: null }),
    subscribed: fc.constantFrom(true, false, null),
    team: fc.boolean(),
    canChange: fc.boolean(),
    pending: fc.option(fc.nat(Math.max(0, orders.length - 1)), { nil: null }),
  }),
)

test('over any catalogue: at most one current tier, the grid is ordered, and an action is never dead', () => {
  fc.assert(
    fc.property(catalogue, ({ orders, current, subscribed, team, canChange, pending }) => {
      const tiers = orders.map((order, index) =>
        tier(`T${order}`, order, subscribed === true && index === current),
      )
      const pendingTier = pending === null ? undefined : tiers[pending]
      const data = ready({
        tiers,
        subscribed,
        team,
        can_change_plan: canChange,
        pending_tier_name: pendingTier?.name ?? '',
        pending_at: pendingTier ? '2027-01-01T00:00:00Z' : '',
      })
      const grid = planTiers(data)
      const capable = subscribed !== null && !team && canChange
      expect(grid.length).toBe(capable ? tiers.length : 0)
      expect(grid.filter(view => view.state === 'current').length).toBeLessThanOrEqual(1)
      const order = new Map(tiers.map(row => [row.name, row.tier_order]))
      const sorted = grid.map(view => order.get(view.name) ?? 0)
      expect(sorted).toEqual(sorted.toSorted((a, b) => a - b))
      // Only a known current tier makes room for a downgrade.
      if (!grid.some(view => view.state === 'current'))
        expect(grid.some(view => view.state === 'downgrade')).toBe(false)
      const action = planAction(data, grid)
      if (action.kind === 'plans')
        expect(grid.some(view => view.state === 'upgrade' || view.state === 'downgrade')).toBe(true)
      else expect(action.url).toContain('/manage-subscription')
      for (const view of grid)
        if (view.state === 'upgrade') expect(new URL(view.url).searchParams.get('plan')).toBe(view.tierId)
    }),
  )
})
