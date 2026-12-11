/**
 * Usage (portal): chats, API calls and tokens over a period for one agent or all of them, from
 * `usage.summary` (owed by the rpc lead) or, where a backend lacks it, from each agent's chat list
 * (`sessions.list` carries every chat's usage). Per-day, per-model and per-skill breakdowns come
 * with `usage.summary`; until then those panels show main's empty state.
 */

import type { Session } from '@hermes/wire'
import { IconExternalLink } from '@tabler/icons-react'
import { useEffect, useState } from 'react'

import { useServices } from '../../app/services'
import { NONE } from '../../core/store'
import { useStore } from '../../core/react'
import { Card } from '../blocks'
import { Choice } from '../controls'
import { callOwed, type UsageSummary } from '../owed-verbs'
import { profileLabel } from '../scope'

/** Where main sends "Billing on the portal" when the billing state names no other page. */
const PORTAL_BILLING_URL = 'https://portal.nousresearch.com/billing'

const PERIODS = [7, 30, 90] as const
const ALL = '*'

const ZERO: UsageSummary = { sessions: 0, api_calls: 0, input_tokens: 0, output_tokens: 0 }

/** One agent's totals from its chat list, for a backend without `usage.summary`. */
const fromSessions = (sessions: readonly Session[], since: number): UsageSummary =>
  sessions
    .filter(session => session.last_active_at >= since)
    .reduce(
      (total, session) => ({
        sessions: total.sessions + 1,
        api_calls: total.api_calls + session.usage.api_calls,
        input_tokens: total.input_tokens + session.usage.input_tokens,
        output_tokens: total.output_tokens + session.usage.output_tokens,
      }),
      ZERO,
    )

/**
 * Totals over `days` for each agent in `profiles`, folded together as main folds its per-agent
 * analytics (`usage/load.ts`): `usage.summary` where the backend answers it, else summed from
 * the agent's chat list.
 */
const useUsage = (profiles: readonly string[], days: number): UsageSummary => {
  const { backends, clock } = useServices()
  const [total, setTotal] = useState<UsageSummary>(ZERO)
  const key = `${profiles.join('\u0000')}|${days}`
  useEffect(() => {
    let live = true
    const since = clock() / 1000 - days * 86_400
    const one = async (profile: string): Promise<UsageSummary> => {
      const owed = await callOwed(backends, { verb: 'usage.summary', profile, params: { days } })
      if (owed.kind === 'answered') return owed.value
      const page = await (await backends.client(profile)).call('sessions.list', {})
      return fromSessions(page.sessions, since)
    }
    const fold = async (): Promise<void> => {
      const settled = await Promise.allSettled(profiles.map(one))
      if (!live) return
      const answered = settled.flatMap(outcome => (outcome.status === 'fulfilled' ? [outcome.value] : []))
      setTotal(
        answered.reduce(
          (sum, item) => ({
            sessions: sum.sessions + item.sessions,
            api_calls: sum.api_calls + item.api_calls,
            input_tokens: sum.input_tokens + item.input_tokens,
            output_tokens: sum.output_tokens + item.output_tokens,
          }),
          ZERO,
        ),
      )
    }
    void fold()
    return () => {
      live = false
    }
    // `key` stands for the profiles and the period.
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [backends, key])
  return total
}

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
  const usage = useUsage(profiles, days)
  const stats: readonly [string, string][] = [
    [t.t('commandCenter.statSessions'), String(usage.sessions)],
    [t.t('commandCenter.statApiCalls'), String(usage.api_calls)],
    [t.t('commandCenter.statTokens'), `${usage.input_tokens} / ${usage.output_tokens}`],
  ]
  return (
    <div className="s-usage">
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
        <div className="s-usage-empty">{t.t('commandCenter.noDailyActivity')}</div>
      </section>{' '}
      <div className="s-usage-tops">
        <section>
          <div className="s-usage-label" data-tight>
            {t.t('commandCenter.topModels')}
          </div>{' '}
          <div className="s-usage-note">{t.t('commandCenter.noModelUsage')}</div>
        </section>{' '}
        <section>
          <div className="s-usage-label" data-tight>
            {t.t('commandCenter.topSkills')}
          </div>{' '}
          <div className="s-usage-note">{t.t('commandCenter.noSkillActivity')}</div>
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
        <UsageStats days={days} profiles={agent === ALL ? names : [agent]} />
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
