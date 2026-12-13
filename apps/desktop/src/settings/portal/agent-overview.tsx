/** The selected agent's landing page. All navigation carries its exact profile
 * and machine. Reading the schedule here never starts a dormant peer. */
import type { CronJob, Profile } from '@hermes/wire'
import { reportFailure } from '../../notify/toasts'
import { IconChevronRight } from '@tabler/icons-react'
import { useEffect, useState, type ReactNode } from 'react'
import type { Route } from '../../app/routes'
import { useServices } from '../../app/services'
import { useCommands } from '../../commands/commands'
import { useStore } from '../../core/react'
import { useGateways } from '../../gateways/use-gateways'
import { DialogFrame } from '../../menus/dialogs'
import { ProfileIdentity } from '../../profiles/profile-dialogs'
import { AvatarPicker } from '../../profiles/avatar-picker'
import { SoulEditor } from '../../profiles/soul-editor'
import { jobTitle, routineGroups, ROUTINE_GROUPS, routineSchedule } from '../../cron/model'
import { useRefreshShortcut } from '../../overlay/refresh'
import { usePageRead, type PageRead } from '../../overlay/read'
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
  readonly value?: string | undefined
  readonly to: Route | (() => void)
  readonly job?: string
}

const Open = ({ link }: { readonly link: Link }) => {
  const { navigate, backends } = useServices()
  const online = useStore(backends.connected)
  return (
    <button
      disabled={!online}
      type="button"
      data-agent-link={link.key}
      data-agent-job={link.job}
      className="sp-list-row"
      onClick={() => (typeof link.to === 'function' ? link.to() : navigate(link.to))}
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

const RoutineList = ({
  reload,
  children,
}: {
  readonly reload: () => Promise<void>
  readonly children: ReactNode
}) => {
  useRefreshShortcut(() => void reload())
  return <div className="sp-list">{children}</div>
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
  const data = state.value
  const running = new Set(data?.live.map(attempt => attempt.id))
  const jobs = (data?.jobs ?? []).map(job =>
    running.has(job.id) ? Object.assign({}, job, { last_status: 'running' as const }) : job,
  )
  const groups = routineGroups(jobs, data?.options ?? [], '')
  const total = t.t('features.agentOverview.routinesValue', { n: jobs.length })
  const failed = groups.attention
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
        <RoutineList reload={reload}>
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
        </RoutineList>
      </PortalFrame>
    )

  return (
    <Overview
      key={agent.name}
      agent={agent}
      reloadSchedules={reload}
      attention={failed.map(({ job, status }) => ({
        key: 'repair',
        job: job.id,
        title: jobTitle(job),
        description:
          status === 'delivery' || status === 'overdue'
            ? t.t(`features.routines.status.${status}`)
            : t.t('features.agentOverview.attentionRoutine', { name: jobTitle(job) }),
        value: t.t('features.agentOverview.fix'),
        to: openRoutine(job),
      }))}
      schedules={
        <>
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
        </>
      }
    />
  )
}

/** The routine list above reads the roster only. Opening the full overview
 * also reads this agent's own capabilities and current model. */
const Overview = ({
  agent,
  attention,
  schedules,
  reloadSchedules,
}: {
  readonly agent: Profile
  readonly attention: readonly Link[]
  readonly schedules: ReactNode
  readonly reloadSchedules: () => Promise<void>
}) => {
  const { backends, modelCatalog, bridge, t, toasts } = useServices()
  const { newChat } = useCommands()
  const online = useStore(backends.connected)
  const { view } = useGateways(bridge)
  const machine = view?.connections.find(row => row.id === backends.connection)?.label ?? backends.connection
  const owner = { agentProfile: agent.name, connection: backends.connection }
  const label = profileLabel(agent)
  const settings = (tab: SettingsTab): Route => ({
    kind: 'page',
    page: 'settings',
    query: { ...owner, tab },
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
  const catalog = modelCatalog(agent.name)
  const model = useStore(catalog.state)
  useEffect(() => {
    const status = catalog.state.get().status
    if (status === 'idle' || status === 'failed') void catalog.load(agent.name)
  }, [catalog, agent.name])
  const client = () => backends.client(agent.name)
  const skills = usePageRead(async () => (await client()).call('skills.list'))
  const tools = usePageRead(async () => (await client()).call('tools.list'))
  const plugins = usePageRead(async () => (await client()).call('plugins.list'))
  const messaging = usePageRead(async () => (await client()).call('messaging.list'))
  useRefreshShortcut(() => {
    void reloadSchedules()
    void catalog.load(agent.name)
    for (const row of [skills, tools, plugins, messaging]) void row.reload()
  })
  const value = model.value?.current
  const retry = (row: PageRead<unknown>) =>
    row.state.status === 'failed' && (
      <button type="button" className="sp-list-row" onClick={() => void row.reload()}>
        <span role="alert" className="sp-list-copy">
          {t.t('features.agentOverview.couldNotLoad')}
        </span>
        <span>{t.t('common.retry')}</span>
      </button>
    )
  const enabledSkills = skills.state.value?.skills.filter(skill => skill.enabled)
  const enabledTools = tools.state.value?.toolsets.filter(set => set.enabled)
  const enabledPlugins = plugins.state.value?.plugins.filter(item => item.enabled)
  const channels = messaging.state.value?.channels.filter(channel => channel.configured && channel.enabled)
  const blocked = channels?.filter(channel => !channel.ready) ?? []
  const missingModel = model.status === 'ready' && !value
  const [edit, show] = useState<'identity' | 'instructions' | null>(null)
  const identity = edit === 'identity'
  return (
    <PortalFrame
      title={label}
      crumb={label}
      parent={{ label: t.t('profiles.title'), to: { kind: 'page', page: 'profiles', query: {} } }}
      lede={[machine, agent.description || displayPath(agent.path)].join(' · ')}
      aside={
        online && (
          <button
            className="sp-outline"
            type="button"
            data-agent-link="new-chat"
            onClick={() => newChat(agent.name)}
          >
            {t.t('features.agentSettings.openChat')}
          </button>
        )
      }
    >
      <div className="sp-home">
        {!online && (
          <div role="alert">
            {t.t('features.agentOverview.machineOffline', { machine })}
            <button
              type="button"
              className="sp-outline"
              onClick={() =>
                void backends
                  .reconnect(backends.home())
                  .then(undefined, reportFailure(toasts, t.t('features.cloudMachines.reconnectFailed')))
              }
            >
              {t.t('common.retry')}
            </button>
          </div>
        )}
        {online && (attention.length > 0 || blocked.length > 0 || missingModel) && (
          <Section title={t.t('features.agentOverview.needsAttention')}>
            {missingModel && (
              <Open
                link={{
                  key: 'repair-model',
                  title: t.t('features.agentOverview.providers'),
                  description: t.t('features.agentOverview.attentionNoProvider'),
                  value: t.t('features.agentOverview.fix'),
                  to: settings('providers'),
                }}
              />
            )}
            {blocked.map(channel => (
              <Open
                key={channel.platform}
                link={{
                  key: 'repair-channel',
                  title: channel.label,
                  description:
                    channel.blocked ?? t.t('features.agentOverview.attentionChatApp', { app: channel.label }),
                  value: t.t('features.agentOverview.fix'),
                  to: {
                    kind: 'page',
                    page: 'connections',
                    query: { ...owner, tab: 'messaging', platform: channel.platform },
                  },
                }}
              />
            ))}
            {attention.map(link => (
              <Open key={link.job} link={link} />
            ))}
          </Section>
        )}
        <Section title={t.t('features.agentOverview.whoItIs')}>
          <Open
            link={{
              key: 'identity',
              title: t.t('features.agentOverview.nameColor'),
              value: label,
              to: () => show('identity'),
            }}
          />
          <Open
            link={{
              key: 'instructions',
              title: t.t('features.agentOverview.instructions'),
              value: 'SOUL.md',
              to: () => show('instructions'),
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
            link={{ key: 'voice', title: t.t('features.agentOverview.voice'), to: settings('config:voice') }}
          />
        </Section>
        <Section title={t.t('features.agentOverview.howItThinks')}>
          <Open
            link={{
              key: 'model',
              title: t.t('features.agentOverview.aiModel'),
              value: value
                ? value.model + ' · ' + value.provider
                : (agent.model ?? t.t('features.agentOverview.notSetUp')),
              to: settings('config:model'),
            }}
          />
          {retry({ state: model, reload: () => catalog.load(agent.name) })}
          <Open
            link={{
              key: 'memory',
              title: t.t('features.agentOverview.memory'),
              description: t.t('features.agentOverview.memoryDescription'),
              to: settings('config:memory'),
            }}
          />
          <Open link={{ key: 'usage', title: t.t('features.agentOverview.usage'), to: settings('usage') }} />
          <Open
            link={{
              key: 'providers',
              title: t.t('features.agentOverview.providers'),
              description: t.t('features.agentOverview.providersPageDescription'),
              to: settings('providers'),
            }}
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
              value:
                enabledSkills &&
                t.t('features.agentOverview.skillsValue', {
                  on: enabledSkills.length,
                  total: skills.state.value?.skills.length ?? 0,
                }),
            }}
          />
          {retry(skills)}
          <Open
            link={{
              key: 'tools',
              title: t.t('features.agentOverview.actions'),
              description: t.t('features.agentOverview.actionsDescription'),
              to: capability('toolsets'),
              value:
                enabledTools &&
                t.t('features.agentOverview.actionsValue', {
                  n: new Set(enabledTools.flatMap(set => set.tools ?? [])).size,
                }),
            }}
          />
          {retry(tools)}
          <Open
            link={{
              key: 'plugins',
              title: t.t('features.agentOverview.plugins'),
              description: t.t('features.agentOverview.pluginsDescription'),
              to: capability('plugins'),
              value:
                enabledPlugins &&
                (enabledPlugins.length
                  ? String(enabledPlugins.length)
                  : t.t('features.agentOverview.pluginsNone')),
            }}
          />
          {retry(plugins)}
          <Open
            link={{
              key: 'vault',
              title: t.t('features.agentOverview.websiteLogins'),
              description: t.t('features.agentOverview.websiteLoginsDescription'),
              to: settings('vault'),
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
              value: channels
                ?.filter(channel => channel.ready)
                .map(channel => channel.label)
                .join(', '),
            }}
          />
          {retry(messaging)}
          {schedules}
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
      {edit && (
        <DialogFrame
          open
          title={t.t(identity ? 'features.agentOverview.nameColor' : 'features.agentOverview.instructions')}
          onOpenChange={open => !open && show(null)}
        >
          {identity && <AvatarPicker profile={agent} />}
          {identity ? <ProfileIdentity profile={agent} /> : <SoulEditor name={agent.name} />}
          <div className="app-dialog-footer">
            <button type="button" className="app-dialog-button" onClick={() => show(null)}>
              {t.t('common.close')}
            </button>
          </div>
        </DialogFrame>
      )}
    </PortalFrame>
  )
}
