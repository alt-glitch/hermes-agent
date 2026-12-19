/** The active profile's Nous balance and plan, independent of this machine's Cloud session. */
import type { BillingState } from '@hermes/wire'
import { useEffect, useRef, useState } from 'react'

import { useServices } from '../../app/services'
import { Button, Card, Section } from '../blocks'
import { useProviderAccounts } from '../provider-accounts'
import { SignIn } from '../provider-login'
import { SettingRow } from '../row'
import { KeepGoingRow } from './billing-keep-going'

const dollars = (value: string | null): string =>
  value === null
    ? '—'
    : new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' }).format(Number(value))

const Connect = ({ guest, reload }: { readonly guest: boolean; readonly reload: () => void }) => {
  const { backends, t } = useServices()
  const profile = backends.home()
  const { accounts, failed, reload: retry } = useProviderAccounts(profile)
  const [opening, setOpening] = useState(false)
  const account = accounts?.find(row => row.id === 'nous')
  return (
    <div className="s-notice">
      <span className="s-block-title">
        {t.t(guest ? 'settings.billing.freeTier.title' : 'settings.billing.state.notice.loggedOut.title')}
      </span>{' '}
      <span className="s-notice-text">
        {t.t(guest ? 'settings.billing.freeTier.message' : 'settings.billing.state.notice.loggedOut.message')}
      </span>
      {failed ? (
        <span role="alert">
          {failed} <Button onClick={retry}>{t.t('common.retry')}</Button>
        </span>
      ) : (
        <Button size="sm" tone="primary" disabled={!account} onClick={() => setOpening(true)}>
          {t.t('settings.billing.state.notice.loggedOut.action')}
        </Button>
      )}
      {opening && account && (
        <SignIn
          profile={profile}
          account={account}
          onClose={() => setOpening(false)}
          onDone={() => {
            setOpening(false)
            reload()
          }}
        />
      )}
    </div>
  )
}

const Plan = ({
  data,
  reload,
  hold,
}: {
  readonly data: BillingState
  readonly reload: () => void
  readonly hold: (held: boolean) => void
}) => {
  const { t, bridge } = useServices()
  const [failed, setFailed] = useState<string | null>(null)
  const open = (topup = false) => {
    if (data.portal_url === null) return
    const url = new URL(data.portal_url)
    if (
      url.origin !== 'https://portal.nousresearch.com' &&
      !['localhost', '127.0.0.1'].includes(url.hostname)
    )
      return
    if (topup) url.searchParams.set('topup', 'open')
    void bridge.invoke('shell.openExternal', { url: url.href }).catch(error => setFailed(String(error)))
  }
  const date = data.cycle_ends_at && new Date(data.cycle_ends_at)
  const when = date && !Number.isNaN(date.getTime()) ? date.toLocaleDateString() : null
  const caption =
    data.subscribed === false
      ? t.t('settings.billing.state.planCard.noSubscriptionCaption')
      : data.subscribed === null
        ? t.t('settings.billing.state.planCard.unavailableCaption')
        : when
          ? data.cancel_at_period_end
            ? t.t('settings.billing.state.planCard.cancellationCaption', { when })
            : t.t('settings.billing.state.planCard.renewsCaption', { date: when })
          : undefined
  const toggle = (enabled: boolean) =>
    t.t(
      enabled ? 'settings.billing.state.autoRefill.enabledPill' : 'settings.billing.state.autoRefill.offPill',
    )
  return (
    <>
      <Section
        title={data.organization ?? 'Nous Portal'}
        aside={
          <Button size="sm" onClick={() => open()}>
            {t.t('settings.billing.state.notice.openPortal')}
          </Button>
        }
      >
        <Card>
          <SettingRow
            label={t.t('settings.billing.plan.current')}
            description={caption}
            control={data.plan ?? '—'}
          />
          {data.credits_remaining !== null && data.monthly_credits !== null && (
            <SettingRow
              label={t.t('settings.billing.state.usage.subscriptionCredits.title')}
              control={t.t('settings.billing.state.usage.subscriptionCredits.valueOf', {
                remaining: data.credits_remaining,
                monthly: data.monthly_credits,
              })}
            />
          )}
          <SettingRow
            label={t.t('settings.billing.state.usage.topupCredits.title')}
            description={dollars(data.balance_usd)}
            control={
              <Button size="sm" onClick={() => open(true)}>
                {t.t('settings.billing.state.notice.openPortal')}
              </Button>
            }
          />
          {data.monthly_cap_usd !== null && (
            <SettingRow
              label={t.t('settings.billing.state.usage.monthlyCap.title')}
              control={dollars(data.monthly_cap_usd)}
            />
          )}
          {data.auto_refill !== null && (
            <SettingRow
              label={t.t('settings.billing.state.autoRefill.title')}
              description={
                data.auto_refill && data.refill_to_usd !== null && data.refill_threshold_usd !== null
                  ? t.t('settings.billing.state.autoRefill.chargesDescription', {
                      reloadTo: dollars(data.refill_to_usd),
                      threshold: dollars(data.refill_threshold_usd),
                    })
                  : t.t('settings.billing.state.autoRefill.manageCaption')
              }
              control={toggle(data.auto_refill)}
            />
          )}
          {/* Window plans only (null for other plans and non-admins). */}
          {data.keep_going !== null && <KeepGoingRow enabled={data.keep_going} reload={reload} hold={hold} />}
        </Card>
        {failed && <p role="alert">{failed}</p>}
      </Section>
      {data.tiers.length > 0 && (
        <Section title={t.t('settings.billing.plan.title')}>
          <Card>
            {data.tiers.map(tier => (
              <SettingRow
                key={tier.name}
                label={tier.name}
                description={
                  tier.monthly_credits
                    ? t.t('settings.billing.creditsPerMonth', { amount: tier.monthly_credits })
                    : undefined
                }
                control={
                  <>
                    {tier.price_usd !== null &&
                      t.t('settings.billing.perMonth', { amount: dollars(tier.price_usd) })}
                    {tier.current && <span className="s-pill">{t.t('settings.billing.plan.current')}</span>}
                  </>
                }
              />
            ))}
          </Card>
        </Section>
      )}
    </>
  )
}

export const BillingPage = () => {
  const { t, backends } = useServices()
  const [loading, setLoading] = useState(true)
  const [data, setData] = useState<BillingState | null>(null)
  const [revision, setRevision] = useState(0)
  const reload = () => setRevision(previous => previous + 1)
  // While a Remote Spending approval is in flight the login is about to be swapped: a background read on the old
  // one can be refused and collapse the page, the row that started the approval included (main's $stepUpInFlight).
  const approvals = useRef(0)
  const hold = (held: boolean) => {
    approvals.current = Math.max(0, approvals.current + (held ? 1 : -1))
  }
  useEffect(() => {
    let active = true
    let busy = false
    const fetch = async () => {
      if (busy || document.hidden || approvals.current > 0) return
      busy = true
      try {
        const next = await (await backends.client()).call('billing.state')
        if (active) setData(next)
      } catch {
        if (active) setData(null)
      } finally {
        busy = false
        if (active) setLoading(false)
      }
    }
    const refresh = () => void fetch()
    refresh()
    const timer = setInterval(refresh, 30_000)
    window.addEventListener('focus', refresh)
    document.addEventListener('visibilitychange', refresh)
    return () => {
      active = false
      clearInterval(timer)
      window.removeEventListener('focus', refresh)
      document.removeEventListener('visibilitychange', refresh)
    }
  }, [backends, revision])
  const ready = data?.status === 'ready'
  const guest = data?.status === 'guest'
  const values = {
    balance: dollars(data?.balance_usd ?? null),
    plan: guest ? t.t('settings.billing.freeTier.plan') : (data?.plan ?? '—'),
    autoRefill:
      !data || data.auto_refill === null
        ? '—'
        : t.t(
            data.auto_refill
              ? 'settings.billing.state.autoRefill.enabledPill'
              : 'settings.billing.state.autoRefill.offPill',
          ),
  }
  if (loading) return <p>{t.t('common.loading')}</p>
  const summary = (
    <Section title={t.t('features.settingsPages.account.planCredits')}>
      <Card>
        {(['balance', 'plan', 'autoRefill'] as const).map(key => (
          <SettingRow
            control={<span className="s-value">{values[key]}</span>}
            key={key}
            label={t.t(`settings.billing.summary.${key}`)}
          />
        ))}
      </Card>
    </Section>
  )
  return (
    <div className="s-stack" data-billing-status={data?.status ?? 'unavailable'}>
      {!data || data.status === 'unavailable' ? (
        <div className="s-notice" role="alert">
          {t.t('settings.billing.errors.transport.title')}
          <Button onClick={reload}>{t.t('common.retry')}</Button>
        </div>
      ) : !ready ? (
        <Connect guest={guest} reload={reload} />
      ) : null}
      {summary}
      {ready && <Plan data={data} reload={reload} hold={hold} />}
    </div>
  )
}
