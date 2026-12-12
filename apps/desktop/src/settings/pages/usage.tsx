/** Usage in Command Center and both settings layouts, aggregated across the chosen profiles. */

import type { DailyUsage, UsageCount, UsageSummary } from '@hermes/wire'
import { IconExternalLink } from '@tabler/icons-react'
import { useEffect, useState } from 'react'

import { useServices } from '../../app/services'
import { NONE } from '../../core/store'
import { useStore } from '../../core/react'
import { Card } from '../blocks'
import { Choice } from '../controls'
import { profileLabel } from '../scope'

/** Where main sends "Billing on the portal" when the billing state names no other page. */
const PORTAL_BILLING_URL = 'https://portal.nousresearch.com/billing'

const PERIODS = [7, 30, 90] as const
const ALL = '*'

const ranks = (rows: readonly UsageCount[]): readonly UsageCount[] => {
  const totals = new Map<string, number>()
  for (const row of rows) totals.set(row.name, (totals.get(row.name) ?? 0) + row.count)
  return Array.from(totals, ([name, count]) => ({ name, count }))
    .toSorted((a, b) => b.count - a.count)
    .slice(0, 6)
}

export const mergeUsage = (rows: readonly UsageSummary[]): UsageSummary => {
  const days = new Map<string, DailyUsage>()
  for (const day of rows.flatMap(row => row.daily)) {
    const previous = days.get(day.date)
    days.set(day.date, {
      date: day.date,
      input_tokens: (previous?.input_tokens ?? 0) + day.input_tokens,
      output_tokens: (previous?.output_tokens ?? 0) + day.output_tokens,
    })
  }
  return {
    sessions: rows.reduce((n, row) => n + row.sessions, 0),
    api_calls: rows.reduce((n, row) => n + row.api_calls, 0),
    input_tokens: rows.reduce((n, row) => n + row.input_tokens, 0),
    output_tokens: rows.reduce((n, row) => n + row.output_tokens, 0),
    daily: [...days.values()].toSorted((a, b) => a.date.localeCompare(b.date)),
    models: ranks(rows.flatMap(row => row.models)),
    skills: ranks(rows.flatMap(row => row.skills)),
    tools: ranks(rows.flatMap(row => row.tools ?? [])),
  }
}

const useUsage = (profiles: readonly string[], days: number) => {
  const { backends } = useServices()
  const [result, setResult] = useState<{ total: UsageSummary; errors: string[] } | null>(null)
  const [nonce, setNonce] = useState(0)
  const key = profiles.join('\u0000')
  useEffect(() => {
    let live = true
    const names = key ? key.split('\u0000') : []
    const one = async (profile: string) => (await backends.client(profile)).call('usage.summary', { days })
    const load = async (): Promise<void> => {
      const outcomes = await Promise.allSettled(names.map(one))
      if (!live) return
      const rows = outcomes.flatMap(outcome => (outcome.status === 'fulfilled' ? [outcome.value] : []))
      const errors = outcomes.flatMap((outcome, i) =>
        outcome.status === 'rejected' ? [`${names[i]}: ${String(outcome.reason)}`] : [],
      )
      setResult({ total: mergeUsage(rows), errors })
    }
    void load()
    return () => {
      live = false
    }
  }, [backends, key, days, nonce])
  return { result, retry: () => setNonce(n => n + 1) }
}

const short = new Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 1 })

export type UsagePeriod = (typeof PERIODS)[number]

/** The 7d / 30d / 90d switch. */
export const UsagePeriods = ({
  value,
  onChange,
}: {
  readonly value: UsagePeriod
  readonly onChange: (next: UsagePeriod) => void
}) => {
  const { t } = useServices()
  return (
    <div className="s-segments s-periods">
      {PERIODS.map(period => (
        <button
          aria-pressed={value === period}
          className="s-segment"
          key={period}
          onClick={() => onChange(period)}
          type="button"
        >
          {t.t('commandCenter.days', { count: period })}
        </button>
      ))}
    </div>
  )
}

/** Totals over `days` for the agents in `profiles`. */
export const UsageStats = ({
  days,
  profiles,
}: {
  readonly days: number
  readonly profiles: readonly string[]
}) => {
  const { t } = useServices()
  const { result, retry } = useUsage(profiles, days)
  if (!result) return <p role="status">{t.t('commandCenter.loadingUsage')}</p>
  const { total: usage, errors } = result
  const peak = usage.daily.reduce((high, row) => Math.max(high, row.input_tokens + row.output_tokens), 1)
  const stats: readonly [string, string][] = [
    [t.t('commandCenter.statSessions'), short.format(usage.sessions)],
    [t.t('commandCenter.statApiCalls'), short.format(usage.api_calls)],
    [
      t.t('commandCenter.statTokens'),
      `${short.format(usage.input_tokens)} / ${short.format(usage.output_tokens)}`,
    ],
  ]
  return (
    <div className="s-usage">
      {errors.length > 0 && (
        <p role="alert">
          {errors.join(' · ')}{' '}
          <button onClick={retry} type="button">
            {t.t('common.retry')}
          </button>
        </p>
      )}
      <div className="s-usage-stats">
        {stats.map(([label, value]) => (
          <div key={label}>
            <div className="s-usage-label">{label}</div> <div className="s-usage-value">{value}</div>
          </div>
        ))}
      </div>
      <section>
        <div className="s-usage-head">
          <span className="s-usage-label" data-tight>
            {t.t('commandCenter.dailyTokens')}
          </span>{' '}
          <span className="s-usage-legend">
            <span data-kind="input">
              <span className="s-usage-swatch" />
              {t.t('commandCenter.input')}
            </span>{' '}
            <span data-kind="output">
              <span className="s-usage-swatch" />
              {t.t('commandCenter.output')}
            </span>
          </span>
        </div>{' '}
        {usage.daily.length ? (
          <div className="s-usage-bars">
            {usage.daily.map(day => {
              const label = `${day.date} · ${t.t('commandCenter.input')} ${day.input_tokens} · ${t.t('commandCenter.output')} ${day.output_tokens}`
              return (
                <div key={day.date} role="img" aria-label={label} title={label}>
                  <span data-kind="output" style={{ height: `${(100 * day.output_tokens) / peak}%` }} />
                  <span data-kind="input" style={{ height: `${(100 * day.input_tokens) / peak}%` }} />
                </div>
              )
            })}
          </div>
        ) : (
          <div className="s-usage-empty">{t.t('commandCenter.noDailyActivity')}</div>
        )}
      </section>{' '}
      <div className="s-usage-tops">
        <section>
          <div className="s-usage-label" data-tight>
            {t.t('commandCenter.topModels')}
          </div>{' '}
          {usage.models.length ? (
            usage.models.map(({ name, count }) => (
              <div key={name} className="s-usage-rank">
                <span>{name}</span>
                <span>{short.format(count)}</span>
              </div>
            ))
          ) : (
            <div className="s-usage-note">{t.t('commandCenter.noModelUsage')}</div>
          )}
        </section>{' '}
        <section>
          <div className="s-usage-label" data-tight>
            {t.t('commandCenter.topSkills')}
          </div>{' '}
          {usage.skills.length ? (
            usage.skills.map(({ name, count }) => (
              <div key={name} className="s-usage-rank">
                <span>{name}</span>
                <span>{t.t('commandCenter.actions', { count: short.format(count) })}</span>
              </div>
            ))
          ) : (
            <div className="s-usage-note">{t.t('commandCenter.noSkillActivity')}</div>
          )}
        </section>
      </div>
    </div>
  )
}

export const UsagePage = () => {
  const { t, profiles, bridge } = useServices()
  const names = useStore(profiles.state, state => state.value?.profiles ?? NONE).map(profile => profile.name)
  const [days, setDays] = useState<UsagePeriod>(30)
  const [agent, setAgent] = useState(ALL)
  return (
    <Card>
      <div className="s-usage-toolbar">
        <UsagePeriods onChange={setDays} value={days} />
        <Choice
          label={t.t('commandCenter.agentLabel')}
          onChange={setAgent}
          options={[
            { value: ALL, label: t.t('commandCenter.allAgents') },
            ...names.map(name => ({ value: name, label: profileLabel(name) })),
          ]}
          value={agent}
        />
      </div>
      <div className="s-usage-body">
        <UsageStats key={`${agent}-${days}`} days={days} profiles={agent === ALL ? names : [agent]} />
        <button
          className="s-usage-billing"
          onClick={() => void bridge.invoke('shell.openExternal', { url: PORTAL_BILLING_URL })}
          type="button"
        >
          {t.t('commandCenter.portalBilling')}
          <IconExternalLink aria-hidden size={14} />
        </button>
      </div>
    </Card>
  )
}
