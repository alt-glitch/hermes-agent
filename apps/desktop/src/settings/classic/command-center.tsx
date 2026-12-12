/**
 * The classic shell's Command Center: a dialog like settings with four sections (chats, this
 * machine's status and logs, usage, maintenance). Classic settings links to Usage and System land
 * here, as in main; the portal has no Command Center and shows those two as settings pages.
 */

import type { Session } from '@hermes/wire'
import {
  IconActivity,
  IconBookmark,
  IconBookmarkFilled,
  IconChartBar,
  IconChevronRight,
  IconDownload,
  IconMessageCircle,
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
import { Logs } from '../logs'
import { settingsRoute } from '../tabs'
import { Maintenance } from '../maintenance'
import { useGateway, useServerVersion } from '../pages/system'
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

const sectionOf = (raw: string | undefined): CommandSection =>
  COMMAND_SECTIONS.find(section => section === raw) ?? 'sessions'

const goTo = (section: CommandSection) =>
  ({ kind: 'page', page: 'command-center', query: { section } }) as const

const System = () => {
  const { t, navigate } = useServices()
  const { gateway, busy, restart, count } = useGateway()
  const version = useServerVersion()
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
            {t.t('commandCenter.hermesActiveSessions', {
              version: version ?? 'unknown',
              count: count ?? '…',
            })}
          </div>
        </div>
        <div className="cc-status-actions">
          <button className="cc-text-button" type="button" disabled={busy || !running} onClick={restart}>
            {t.t('commandCenter.restartGateway')}
          </button>
          <button
            className="cc-text-button"
            data-strong
            type="button"
            onClick={() => navigate(settingsRoute('about'))}
          >
            {t.t('commandCenter.updateHermes')}
          </button>
        </div>
      </div>
      <Logs />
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
  const { chat, t, navigate, backends } = useServices()
  const [query, setQuery] = useState('')
  const [period, setPeriod] = useState<UsagePeriod>(30)
  const label = t.t(`commandCenter.sections.${section}`)
  return (
    <div className="sc-backdrop">
      <div className="sc-dialog">
        <div className="sc-close-row">
          <button
            aria-label={t.t('commandCenter.close')}
            className="sc-close"
            onClick={() => navigate(chat.get())}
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
                {section === 'usage' && (
                  <UsageStats key={period} days={period} profiles={[backends.home()]} />
                )}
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
