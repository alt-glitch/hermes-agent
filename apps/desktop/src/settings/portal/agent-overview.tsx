/** The selected agent's landing page. All navigation carries its exact profile
 * and machine. Reading the schedule here never starts a dormant peer. */
import type { CronJob, Profile } from '@hermes/wire'
import { IconChevronRight } from '@tabler/icons-react'
import type { ReactNode } from 'react'
import type { Route } from '../../app/routes'
import { useServices } from '../../app/services'
import { jobTitle, routineGroups, ROUTINE_GROUPS, routineSchedule } from '../../cron/model'
import { useRefreshShortcut } from '../../overlay/refresh'
import { usePageRead } from '../../overlay/read'
import { displayPath, profileLabel } from '../../profiles/label'
import { Codicon } from '../../ui/icon'
import type { SettingsTab } from '../tabs'
import { PortalFrame } from './portal-settings'

const Section = ({ title, children }: { readonly title: string; readonly children: ReactNode }) => (
  <section className="sp-group">
    <div className="sp-group-head">
      <h3>{title}</h3>
    </div>
    <div className="sp-list">{children}</div>
  </section>
)

interface Link {
  readonly key: string
  readonly title: string
  readonly description?: string
  readonly value?: string
  readonly to: Route
  readonly job?: string
}

const Open = ({ link }: { readonly link: Link }) => {
  const { navigate } = useServices()
  return (
    <button
      type="button"
      data-agent-link={link.key}
      data-agent-job={link.job}
      className="sp-list-row"
      onClick={() => navigate(link.to)}
    >
      <span className="sp-list-copy">
        <span className="sp-list-label">{link.title}</span>
        {link.description && <span className="sp-list-desc">{link.description}</span>}
      </span>
      {link.value && <span className="sp-list-desc">{link.value}</span>}
      <IconChevronRight aria-hidden className="sp-list-chevron" size={16} />
    </button>
  )
}

export const AgentOverview = ({
  agent,
  routines,
}: {
  readonly agent: Profile
  readonly routines: boolean
}) => {
  const { backends, navigate, t } = useServices()
  const owner = { agentProfile: agent.name, connection: backends.connection }
  const label = profileLabel(agent)
  const settings = (tab?: SettingsTab | 'routines'): Route => ({
    kind: 'page',
    page: 'settings',
    query: tab ? { ...owner, tab } : owner,
  })
  const capability = (tab: 'toolsets' | 'skills' | 'plugins'): Route => ({
    kind: 'page',
    page: 'capabilities',
    query: { ...owner, tab },
  })
  const connections = (tab: 'connectors' | 'messaging'): Route => ({
    kind: 'page',
    page: 'connections',
    query: { ...owner, tab },
  })
  const openRoutine = (job?: CronJob): Route => ({
    kind: 'page',
    page: 'cron',
    query: {
      profile: agent.name,
      connection: backends.connection,
      ...(job ? { job: job.id } : { action: 'create' }),
    },
  })
  const { state, reload } = usePageRead(async () =>
    (await backends.client()).call('cron.profile', { name: agent.name }),
  )
  useRefreshShortcut(() => void reload())
  const data = state.value
  const running = new Set(data?.live.map(attempt => attempt.id))
  const jobs = (data?.jobs ?? []).map(job =>
    running.has(job.id) ? Object.assign({}, job, { last_status: 'running' as const }) : job,
  )
  const groups = routineGroups(jobs, data?.options ?? [], '')
  const total = t.t('features.agentOverview.routinesValue', { n: jobs.length })
  const failed = groups.attention.filter(item => item.status === 'error')
  const retry = state.status === 'failed' && (
    <button type="button" className="sp-list-row" onClick={() => void reload()}>
      <span role="alert" className="sp-list-copy">
        {t.t('cron.failedLoad')}
      </span>
      <span>{t.t('common.retry')}</span>
    </button>
  )

  if (routines)
    return (
      <PortalFrame
        title={t.t('cron.title')}
        crumb={t.t('cron.title')}
        parent={{ label, to: settings() }}
        lede={t.t('features.routines.agentRoutinesHint')}
        aside={
          <button
            className="sp-outline"
            type="button"
            data-agent-link="new-routine"
            onClick={() => navigate(openRoutine())}
          >
            <Codicon name="add" /> {t.t('cron.newCron')}
          </button>
        }
      >
        <div className="sp-list">
          {retry}
          {!data && !retry && <p role="status">{t.t('cron.loading')}</p>}
          {data && !jobs.length && <p>{t.t('cron.emptyTitleNew')}</p>}
          {ROUTINE_GROUPS.flatMap(group =>
            groups[group].map(({ job, status }) => (
              <Open
                key={job.id}
                link={{
                  key: 'routine',
                  job: job.id,
                  title: jobTitle(job),
                  description: routineSchedule(job, t),
                  value:
                    status === 'finished' || status === 'delivery' || status === 'overdue'
                      ? t.t(`features.routines.status.${status}`)
                      : t.t(`cron.states.${status}`),
                  to: openRoutine(job),
                }}
              />
            )),
          )}
        </div>
      </PortalFrame>
    )

  return (
    <PortalFrame
      title={label}
      crumb={label}
      parent={{ label: t.t('profiles.title'), to: { kind: 'page', page: 'profiles', query: {} } }}
      lede={agent.description || displayPath(agent.path)}
    >
      <div className="sp-home">
        {failed.length > 0 && (
          <Section title={t.t('features.agentOverview.needsAttention')}>
            {failed.map(({ job }) => (
              <Open
                key={job.id}
                link={{
                  key: 'repair',
                  title: t.t('features.agentOverview.attentionRoutine', { name: jobTitle(job) }),
                  value: t.t('features.agentOverview.fix'),
                  to: openRoutine(job),
                }}
              />
            ))}
          </Section>
        )}
        <Section title={t.t('features.agentOverview.howItThinks')}>
          <Open
            link={{
              key: 'model',
              title: t.t('features.agentOverview.aiModel'),
              value: agent.model ?? t.t('features.agentOverview.notSetUp'),
              to: settings('config:model'),
            }}
          />
          <Open
            link={{
              key: 'chat',
              title: t.t('features.agentOverview.conversationStyle'),
              to: settings('config:chat'),
            }}
          />
          <Open
            link={{
              key: 'memory',
              title: t.t('features.agentOverview.memory'),
              description: t.t('features.agentOverview.memoryDescription'),
              to: settings('config:memory'),
            }}
          />
          <Open
            link={{ key: 'voice', title: t.t('features.agentOverview.voice'), to: settings('config:voice') }}
          />
        </Section>
        <Section title={t.t('features.agentOverview.whatItCanUse')}>
          <Open
            link={{
              key: 'connectors',
              title: t.t('features.agentOverview.connectedApps'),
              description: t.t('features.agentOverview.connectedAppsDescription'),
              to: connections('connectors'),
            }}
          />
          <Open
            link={{
              key: 'skills',
              title: t.t('features.agentOverview.skills'),
              description: t.t('features.agentOverview.skillsDescription'),
              to: capability('skills'),
            }}
          />
          <Open
            link={{
              key: 'tools',
              title: t.t('features.agentOverview.actions'),
              description: t.t('features.agentOverview.actionsDescription'),
              to: capability('toolsets'),
            }}
          />
          <Open
            link={{
              key: 'plugins',
              title: t.t('features.agentOverview.plugins'),
              description: t.t('features.agentOverview.pluginsDescription'),
              to: capability('plugins'),
            }}
          />
        </Section>
        <Section title={t.t('features.agentOverview.howItWorksOnItsOwn')}>
          <Open
            link={{
              key: 'messaging',
              title: t.t('features.agentOverview.chatApps'),
              description: t.t('features.agentOverview.chatAppsDescription'),
              to: connections('messaging'),
            }}
          />
          <Open
            link={{
              key: 'routines',
              title: t.t('features.agentOverview.routines'),
              description: t.t('features.agentOverview.routinesDescription'),
              to: settings('routines'),
              value: data
                ? failed.length
                  ? total + ' · ' + t.t('features.agentOverview.routinesFailing', { n: failed.length })
                  : total
                : t.t(state.status === 'failed' ? 'cron.failedLoad' : 'cron.loading'),
            }}
          />
          {retry}
          <Open
            link={{
              key: 'access',
              title: t.t('features.agentOverview.askBeforeActing'),
              description: t.t('features.agentOverview.askBeforeActingDescription'),
              to: settings('config:safety'),
            }}
          />
        </Section>
        <Section title={t.t('features.agentOverview.advanced')}>
          <Open
            link={{
              key: 'workspace',
              title: t.t('features.agentOverview.workspace'),
              description: displayPath(agent.path),
              to: settings('config:workspace'),
            }}
          />
          <Open
            link={{
              key: 'limits',
              title: t.t('features.agentOverview.runtimeLimits'),
              to: settings('config:advanced'),
            }}
          />
        </Section>
      </div>
    </PortalFrame>
  )
}
