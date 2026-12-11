/**
 * The classic shell's Command Center: a dialog like settings with four sections (chats, this
 * machine's status and logs, usage, maintenance). Classic settings links to Usage and System land
 * here, as in main; the portal has no Command Center and shows those two as settings pages.
 *
 * Logs, restarting the messaging gateway and updating Hermes need methods the wire does not have
 * yet; their controls are drawn as main draws them with nothing loaded.
 */

import type { Session } from '@hermes/wire'
import {
  IconActivity,
  IconArrowBarToDown,
  IconArrowBarToUp,
  IconBookmark,
  IconBookmarkFilled,
  IconChartBar,
  IconChevronRight,
  IconCopy,
  IconDownload,
  IconMessageCircle,
  IconSearch,
  IconTool,
  IconTrash,
  type Icon,
} from '@tabler/icons-react'
import { useState } from 'react'

import type { PageProps } from '../../app/pages'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { NONE } from '../../core/store'
import { ConfirmDialog } from '../../menus/dialogs'
import { deleteChat, exportChat, openChat, pinChat } from '../../menus/session-actions'
import { Codicon } from '../../ui/icon'
import { Maintenance, useGateway, useServerVersion } from '../pages/system'
import { UsagePeriods, UsageStats, type UsagePeriod } from '../pages/usage'
import { PortalSettings } from '../portal/portal-settings'
import './classic-settings.css'

export const COMMAND_SECTIONS = ['sessions', 'system', 'usage', 'maintenance'] as const
export type CommandSection = (typeof COMMAND_SECTIONS)[number]

const ICONS: Readonly<Record<CommandSection, Icon>> = {
  sessions: IconMessageCircle,
  system: IconActivity,
  usage: IconChartBar,
  maintenance: IconTool,
}

const LOG_FILES = ['agent', 'errors', 'gateway', 'desktop'] as const
const LOG_LEVELS = ['all', 'info', 'warning', 'error'] as const

const sectionOf = (raw: string | undefined): CommandSection =>
  COMMAND_SECTIONS.find(section => section === raw) ?? 'sessions'

const goTo = (section: CommandSection) =>
  ({ kind: 'page', page: 'command-center', query: { section } }) as const

const Tabs = <T extends string>({
  values,
  value,
  onChange,
}: {
  readonly values: readonly T[]
  readonly value: T
  readonly onChange: (next: T) => void
}) => (
  <div className="cc-tabs">
    {values.map(item => (
      <button
        className="cc-tab"
        data-active={item === value}
        key={item}
        onClick={() => onChange(item)}
        type="button"
      >
        {item}
      </button>
    ))}
  </div>
)

const System = () => {
  const { t } = useServices()
  const gateway = useGateway()
  const version = useServerVersion()
  const [file, setFile] = useState<(typeof LOG_FILES)[number]>('agent')
  const [level, setLevel] = useState<(typeof LOG_LEVELS)[number]>('all')
  const [query, setQuery] = useState('')
  const running = gateway?.running === true
  return (
    <div className="cc-system">
      <div className="cc-status">
        <div>
          <div className="cc-status-title">
            <span className="cc-dot" data-running={running} />
            <span>{t.t(running ? 'commandCenter.gatewayRunning' : 'commandCenter.gatewayStopped')}</span>
          </div>
          <div className="cc-caption">
            {t.t('commandCenter.hermesActiveSessions', { version: version ?? 'unknown', count: 0 })}
          </div>
        </div>
        <div className="cc-status-actions">
          <button className="cc-text-button" type="button">
            {t.t('commandCenter.restartGateway')}
          </button>
          <button className="cc-text-button" data-strong type="button">
            {t.t('commandCenter.updateHermes')}
          </button>
        </div>
      </div>
      <div className="cc-logs">
        <div className="cc-logs-head">
          <span className="cc-label">{t.t('commandCenter.recentLogs')}</span>
          <div className="cc-logs-tools">
            <Tabs onChange={setFile} value={file} values={LOG_FILES} />
            <Tabs onChange={setLevel} value={level} values={LOG_LEVELS} />
            <label className="cc-search">
              <IconSearch size={14} />
              <input
                aria-label={t.t('commandCenter.logSearchPlaceholder')}
                onChange={event => setQuery(event.target.value)}
                placeholder={t.t('commandCenter.logSearchPlaceholder')}
                type="text"
                value={query}
              />
            </label>
          </div>
        </div>
        <div className="cc-log">
          <div className="cc-log-tools">
            <button aria-label="Top of log" className="cc-icon" type="button">
              <IconArrowBarToUp size={14} />
            </button>
            <button aria-label="Bottom of log" className="cc-icon" type="button">
              <IconArrowBarToDown size={14} />
            </button>
            <button aria-label={t.t('common.copy')} className="cc-icon" type="button">
              <IconCopy size={14} />
            </button>
          </div>
          <p className="cc-log-empty">{t.t('commandCenter.noLogs')}</p>
        </div>
      </div>
    </div>
  )
}

const when = (session: Session): string =>
  new Date((session.last_active_at || session.started_at) * 1000).toLocaleString(undefined, {
    dateStyle: 'medium',
    timeStyle: 'short',
  })

const title = (session: Session): string => session.title ?? session.preview

const Sessions = ({ query }: { readonly query: string }) => {
  const services = useServices()
  const { t, backends } = services
  const profile = backends.home()
  const sessions = useStore(services.sessions(profile).state, state => state.value?.sessions ?? NONE)
  const [doomed, setDoomed] = useState<Session | null>(null)
  const needle = query.trim().toLowerCase()
  const shown =
    needle === ''
      ? sessions
      : sessions.filter(session => `${session.title ?? ''} ${session.preview}`.toLowerCase().includes(needle))
  const ref = (session: Session) => ({ profile, session: session.id })
  if (shown.length === 0)
    return (
      <div className="cc-empty">
        {t.t(needle === '' ? 'commandCenter.noSessions' : 'commandCenter.noResults')}
      </div>
    )
  return (
    <>
      <ul className="cc-sessions">
        {shown.map(session => (
          <li className="cc-session" key={session.id}>
            <button
              className="cc-session-open"
              onClick={() => openChat(services, ref(session))}
              type="button"
            >
              <span className="cc-session-title">{title(session)}</span>
              <span className="cc-caption">{when(session)}</span>
            </button>
            <span className="cc-session-tools">
              <button
                aria-label={t.t(session.pinned ? 'commandCenter.unpinSession' : 'commandCenter.pinSession')}
                className="cc-icon"
                onClick={() => void pinChat(services, ref(session), !session.pinned)}
                type="button"
              >
                {session.pinned ? <IconBookmarkFilled size={14} /> : <IconBookmark size={14} />}
              </button>
              <button
                aria-label={t.t('commandCenter.exportSession')}
                className="cc-icon"
                onClick={() => void exportChat(services, ref(session))}
                type="button"
              >
                <IconDownload size={14} />
              </button>
              <button
                aria-label={t.t('commandCenter.deleteSession')}
                className="cc-icon"
                onClick={() => setDoomed(session)}
                type="button"
              >
                <IconTrash size={14} />
              </button>
            </span>
          </li>
        ))}
      </ul>
      <ConfirmDialog
        busyLabel={t.t('commandCenter.deleteSession')}
        confirmLabel={t.t('common.delete')}
        description={doomed === null ? '' : t.t('settings.sessions.deleteConfirm', { title: title(doomed) })}
        failedLabel={t.t('settings.sessions.deleteFailed')}
        onConfirm={async () => {
          if (doomed !== null) await deleteChat(services, ref(doomed))
        }}
        onOpenChange={open => !open && setDoomed(null)}
        open={doomed !== null}
        title={t.t('commandCenter.deleteSession')}
      />
    </>
  )
}

export const CommandCenter = ({ section }: { readonly section: CommandSection }) => {
  const { t, navigate, backends } = useServices()
  const [query, setQuery] = useState('')
  const [period, setPeriod] = useState<UsagePeriod>(30)
  const label = t.t(`commandCenter.sections.${section}`)
  return (
    <div className="sc-backdrop" data-overlay-surface="">
      <div className="sc-dialog" data-glass-raised="">
        <div className="sc-close-row">
          <button
            aria-label={t.t('commandCenter.close')}
            className="sc-close"
            onClick={() => navigate({ kind: 'new-chat' })}
            type="button"
          >
            <Codicon name="close" />
          </button>
        </div>
        <div className="sc-columns">
          <aside className="sc-nav">
            {COMMAND_SECTIONS.map(item => {
              const SectionIcon = ICONS[item]
              return (
                <div className="sc-nav-group" key={item}>
                  <button
                    className="sc-nav-row"
                    data-active={item === section ? 'group' : undefined}
                    onClick={() => navigate(goTo(item))}
                    type="button"
                  >
                    <SectionIcon className="sc-nav-icon" size={16} stroke={1.75} />
                    <span className="sc-nav-label">{t.t(`commandCenter.sections.${item}`)}</span>
                  </button>
                </div>
              )
            })}
          </aside>
          <main className="sc-main">
            <div className="sc-crumbs-row cc-head">
              <nav aria-label={label} className="sc-crumbs">
                <span>{t.t('commandCenter.commandCenter')}</span>
                <IconChevronRight aria-hidden size={12} />
                <span className="sc-crumb-here">{label}</span>
              </nav>
              {section === 'sessions' && (
                <input
                  className="cc-query"
                  onChange={event => setQuery(event.target.value)}
                  placeholder={t.t('commandCenter.searchPlaceholder')}
                  type="text"
                  value={query}
                />
              )}
              {section === 'usage' && <UsagePeriods onChange={setPeriod} value={period} />}
            </div>
            <section className="sc-body">
              <div className="sc-scroll cc-scroll">
                {section === 'sessions' && <Sessions query={query} />}
                {section === 'system' && <System />}
                {section === 'usage' && <UsageStats days={period} profiles={[backends.home()]} />}
                {section === 'maintenance' && <Maintenance />}
              </div>
            </section>
          </main>
        </div>
      </div>
    </div>
  )
}

/** `#/command-center?section=...`: the dialog in classic; the portal shows the settings page. */
export const CommandCenterPage = ({ query }: PageProps) => {
  const { look } = useServices()
  const shell = useStore(look, value => value.shell)
  const section = sectionOf(query['section'])
  if (shell === 'classic') return <CommandCenter section={section} />
  return <PortalSettings place={{ view: section === 'usage' ? 'usage' : 'system', page: null }} />
}
