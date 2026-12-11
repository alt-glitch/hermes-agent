/**
 * Usage (portal): chats, API calls and tokens over a period, summed from each agent's chat list
 * (`sessions.list` carries every chat's usage). Per-day and per-model breakdowns need a usage
 * method the wire does not have yet, so those panels show main's empty state.
 */

import type { Session } from '@hermes/wire'
import { useEffect, useState } from 'react'

import { useServices } from '../../app/services'
import { NONE } from '../../core/store'
import { useStore } from '../../core/react'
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

export const UsagePage = () => {
  const { t, profiles, clock } = useServices()
  const names = useStore(profiles.state, state => state.value?.profiles ?? NONE).map(profile => profile.name)
  const all = useAllSessions(names)
  const [days, setDays] = useState<number>(30)
  const [agent, setAgent] = useState(ALL)
  const since = clock() / 1000 - days * 86_400
  const sessions = [...all.entries()]
    .filter(([profile]) => agent === ALL || profile === agent)
    .flatMap(([, list]) => list)
    .filter(session => session.last_active_at >= since)
  const sum = (pick: (session: Session) => number) =>
    sessions.reduce((total, session) => total + pick(session), 0)
  const stats: readonly [string, string][] = [
    [t.t('settings.nav.sessions'), String(sessions.length)],
    [t.t('commandCenter.statApiCalls'), String(sum(s => s.usage.api_calls))],
    [
      t.t('commandCenter.statTokens'),
      `${sum(s => s.usage.input_tokens)} / ${sum(s => s.usage.output_tokens)}`,
    ],
  ]
  return (
    <div className="s-stack">
      <div className="s-toolbar s-toolbar-start">
        <div className="s-segments">
          {PERIODS.map(period => (
            <button
              aria-pressed={days === period}
              className="s-segment"
              key={period}
              onClick={() => setDays(period)}
              type="button"
            >
              {t.t('commandCenter.days', { count: period })}
            </button>
          ))}
        </div>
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
      <div className="s-stats">
        {stats.map(([label, value]) => (
          <div className="s-stat" key={label}>
            <span className="s-note">{label}</span> <span className="s-stat-value">{value}</span>
          </div>
        ))}
      </div>
      <div className="s-panel">
        <span className="s-block-title">{t.t('commandCenter.dailyTokens')}</span>{' '}
        <span className="s-note">{t.t('commandCenter.input')}</span>{' '}
        <span className="s-note">{t.t('commandCenter.output')}</span>{' '}
        <span className="s-note">{t.t('commandCenter.noDailyActivity')}</span>
      </div>
      <div className="s-panel">
        <span className="s-block-title">{t.t('commandCenter.topModels')}</span>{' '}
        <span className="s-note">{t.t('commandCenter.noModelUsage')}</span>
      </div>
      <div className="s-panel">
        <span className="s-block-title">{t.t('commandCenter.topSkills')}</span>{' '}
        <span className="s-note">{t.t('commandCenter.noSkillActivity')}</span>
      </div>
      <div>
        <button className="s-button" type="button">
          {t.t('commandCenter.portalBilling')}
        </button>
      </div>
    </div>
  )
}
