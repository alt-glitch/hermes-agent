/**
 * Usage (portal): chats, API calls and tokens over a period, summed from each agent's chat list
 * (`sessions.list` carries every chat's usage). Per-day and per-model breakdowns need a usage
 * method the wire does not have yet, so those panels show main's empty state.
 */

import type { Session } from '@hermes/wire'
import { IconExternalLink } from '@tabler/icons-react'
import { useEffect, useState } from 'react'

import { useServices } from '../../app/services'
import { NONE } from '../../core/store'
import { useStore } from '../../core/react'
import { Card } from '../blocks'
import { Choice } from '../controls'
import { profileLabel } from '../scope'

const PERIODS = [7, 30, 90] as const
const ALL = '*'

/** Every agent's chats, read once per page view. */
const useAllSessions = (profiles: readonly string[]): ReadonlyMap<string, readonly Session[]> => {
  const { backends } = useServices()
  const [byProfile, setByProfile] = useState<ReadonlyMap<string, readonly Session[]>>(new Map())
  const key = profiles.join('\u0000')
  useEffect(() => {
    let live = true
    void Promise.all(
      profiles.map(async profile => {
        const client = await backends.client(profile)
        const page = await client.call('sessions.list', {})
        return [profile, page.sessions] as const
      }),
    ).then(
      entries => live && setByProfile(new Map(entries)),
      () => undefined,
    )
    return () => {
      live = false
    }
    // `key` stands for the list of profiles.
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [backends, key])
  return byProfile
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

/** Totals over `days` for one agent, or every agent when `agent` is null. */
export const UsageStats = ({ days, agent }: { readonly days: number; readonly agent: string | null }) => {
  const { t, profiles, clock } = useServices()
  const names = useStore(profiles.state, state => state.value?.profiles ?? NONE).map(profile => profile.name)
  const all = useAllSessions(names)
  const since = clock() / 1000 - days * 86_400
  const sessions = [...all.entries()]
    .filter(([profile]) => agent === null || profile === agent)
    .flatMap(([, list]) => list)
    .filter(session => session.last_active_at >= since)
  const sum = (pick: (session: Session) => number) =>
    sessions.reduce((total, session) => total + pick(session), 0)
  const stats: readonly [string, string][] = [
    [t.t('commandCenter.statSessions'), String(sessions.length)],
    [t.t('commandCenter.statApiCalls'), String(sum(s => s.usage.api_calls))],
    [
      t.t('commandCenter.statTokens'),
      `${sum(s => s.usage.input_tokens)} / ${sum(s => s.usage.output_tokens)}`,
    ],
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
  const { t, profiles } = useServices()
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
        <UsageStats agent={agent === ALL ? null : agent} days={days} />
        <button className="s-usage-billing" type="button">
          {t.t('commandCenter.portalBilling')}
          <IconExternalLink aria-hidden size={14} />
        </button>
      </div>
    </Card>
  )
}
