/** About, Backup & Transfer, plugin management, Web Access and archived chats. */

import { reportFailure } from '../../notify/toasts'
import { openLink } from '../../app/open-link'
import { useStore } from '../../core/react'
import { updateLine } from '../../updates/state'
import { RELEASES_URL } from '../../updates/updates'
import { useInventory } from '../../capabilities/inventory'
import { Plugins } from '../../capabilities/plugins'
import type { Session, WireClient } from '@hermes/wire'
import { IconArchive, IconCloudUpload, IconRestore, IconTrash } from '@tabler/icons-react'
import { useEffect, useState } from 'react'

import { useServices } from '../../app/services'
import { Button, Card, Section } from '../blocks'
import { ConfirmDialog } from '../../menus/dialogs'
import { Choice, NumberBox } from '../controls'
import { useConfigReady, useConfigValue } from '../fields'
import { SettingRow } from '../row'
import { AppliesTo, useScopedConfig } from '../scope'
import { Operations } from '../maintenance'
import { CloudTransfer } from '../cloud-transfer'
import { History } from './history'
import { ProjectDirRow } from './project-dir'
import type { PageViewProps } from './views'

export const AboutPage = () => {
  const services = useServices()
  const { t, bridge, updates } = services
  const status = useStore(updates.status)
  const description = updateLine(status, t)
  const check = () => {
    updates.open.set(true)
    if (status?.state === 'idle' || status?.state === 'failed') void updates.check()
  }
  const version = bridge.boot.version
  const checked =
    status?.state === 'idle'
      ? t.t('updates.lastChecked', {
          age: status.checkedAt === null ? t.t('updates.never') : new Date(status.checkedAt).toLocaleString(),
        })
      : null
  const open = () => openLink(services, RELEASES_URL)
  return (
    <Section title={t.t('features.settingsPages.version')}>
      <Card>
        <SettingRow
          control={
            <>
              <Button onClick={check}>{t.t('features.settingsPages.about.checkForUpdates')}</Button>
              <Button onClick={open}>{t.t('features.settingsPages.about.whatsNew')}</Button>
            </>
          }
          description={[t.t('updates.version', { value: version }), description, checked]
            .filter(Boolean)
            .join(' · ')}
          label={t.t('features.settingsPages.about.app')}
        />
      </Card>
    </Section>
  )
}

export const BackupPage = () => {
  const { t } = useServices()
  return (
    <div>
      <section className="s-backup">
        <div className="s-backup-head">
          <IconArchive aria-hidden size={16} />
          <span>{t.t('settings.backup.backupTitle')}</span>
        </div>
        <Operations backupOnly />
      </section>
      <section className="s-backup">
        <div className="s-backup-head">
          <IconCloudUpload aria-hidden size={16} />
          <span>{t.t('settings.backup.transferTitle')}</span>
        </div>
        <p className="s-backup-help" data-lead>
          {t.t('settings.backup.transferHelp')}
        </p>
        <CloudTransfer />
      </section>
    </div>
  )
}

const plugins = async (client: WireClient) => (await client.call('plugins.list')).plugins
const PluginManager = ({ profile }: { readonly profile: string }) => {
  const { t, navigate, slashCommands } = useServices()
  const inventory = useInventory(profile, plugins)
  const [search, setSearch] = useState('')
  return (
    <div className="s-stack">
      <div className="s-toolbar">
        <input
          type="search"
          className="s-input"
          value={search}
          onChange={event => setSearch(event.target.value)}
          placeholder={t.t('catalog.searchPlugins')}
          aria-label={t.t('catalog.searchPlugins')}
        />
        <Button
          onClick={() =>
            navigate({ kind: 'page', page: 'capabilities', query: { tab: 'plugins', agentProfile: profile } })
          }
        >
          {t.t('settings.pluginPages.manage')}
        </Button>
      </div>
      {inventory.error && (
        <div role="alert">
          {inventory.error} <Button onClick={() => void inventory.refresh()}>{t.t('common.retry')}</Button>
        </div>
      )}
      <Plugins
        profile={profile}
        needle={search.trim().toLowerCase()}
        catalog={inventory}
        changed={() => void slashCommands(profile).load(profile)}
      />
    </div>
  )
}

export const PluginsPage = () => {
  const profile = useScopedConfig()
  return (
    <>
      <AppliesTo />
      <PluginManager key={profile} profile={profile} />
    </>
  )
}

/** Serving the web app from this machine needs a backend method the wire does not have yet. */
export const WebAccessPage = () => {
  const { t } = useServices()
  return <div className="s-empty-text">{t.t('settings.gateway.webAccess.failed')}</div>
}

/** Archived chats of the window's profile, re-read after each change made here. */
const useArchived = (): [readonly Session[], () => void] => {
  const { backends } = useServices()
  const [sessions, setSessions] = useState<readonly Session[]>([])
  const [round, setRound] = useState(0)
  useEffect(() => {
    let live = true
    void backends
      .client()
      .then(client => client.call('sessions.list', { archived: true }))
      .then(
        page => live && setSessions(page.sessions),
        () => undefined,
      )
    return () => {
      live = false
    }
  }, [backends, round])
  return [sessions, () => setRound(value => value + 1)]
}

/** The periods main offers (`auto-archive.ts`); a stored value outside them is offered too. */
const ARCHIVE_PERIODS = [1, 3, 7, 14, 30, 90] as const
const ARCHIVE_DEFAULT_DAYS = 3

/** `sessions.auto_archive` and `sessions.auto_archive_days`, read and written as one setting. */
const useAutoArchive = () => {
  const { backends, settings, toasts } = useServices()
  const enabled = useConfigValue('sessions.auto_archive', backends.home())
  const days = useConfigValue('sessions.auto_archive_days', backends.home())
  const stored = typeof days.value === 'number' && days.value > 0 ? Math.round(days.value) : null
  return {
    enabled: enabled.value === true,
    days: stored ?? ARCHIVE_DEFAULT_DAYS,
    save: (on: boolean, period: number) => {
      const changes = on
        ? { 'sessions.auto_archive': true, 'sessions.auto_archive_days': period }
        : { 'sessions.auto_archive': false }
      void settings
        .writeBatch(backends.home(), changes)
        .then(result => result.status === 'failed' && toasts.show({ kind: 'error', message: result.message }))
    },
  }
}

const AutoArchivePeriod = () => {
  const { t } = useServices()
  const archive = useAutoArchive()
  const [custom, setCustom] = useState(false)
  const periods = [...new Set([...ARCHIVE_PERIODS, archive.days])].toSorted((a, b) => a - b)
  return (
    <SettingRow
      setting="sessions.auto-archive"
      control={
        <span className="s-inline">
          {custom && (
            <NumberBox
              label={t.t('settings.sessions.autoArchiveDaysUnit')}
              placeholder=""
              value={archive.days}
              onCommit={next => {
                if (next !== null && next > 0) archive.save(true, Math.max(1, Math.round(next)))
                setCustom(false)
              }}
            />
          )}
          <Choice
            label={t.t('features.settingsPages.archiveChats.period')}
            onChange={value => {
              setCustom(value === 'custom')
              if (value !== 'custom')
                archive.save(value !== 'off', value === 'off' ? archive.days : Number(value))
            }}
            options={[
              { value: 'off', label: t.t('features.settingsPages.archiveChats.off') },
              ...periods.map(days => ({
                value: String(days),
                label: t.t('features.settingsPages.archiveChats.afterDays', { days }),
              })),
              { value: 'custom', label: t.t('settings.nav.keysCustom') },
            ]}
            value={custom ? 'custom' : archive.enabled ? String(archive.days) : 'off'}
          />
        </span>
      }
      description={t.t('settings.sessions.autoArchiveDesc')}
      label={t.t('settings.sessions.autoArchiveTitle')}
    />
  )
}

const title = (session: Session): string => session.title ?? session.preview

/** The archived chats with their two actions; deleting asks first, as main does. */
const ArchivedList = ({
  sessions,
  changed,
}: {
  readonly sessions: readonly Session[]
  readonly changed: () => void
}) => {
  const { t, backends, toasts } = useServices()
  const [doomed, setDoomed] = useState<Session | null>(null)
  const unarchive = (session: Session): void =>
    void backends
      .client()
      .then(client => client.call('sessions.update', { session: session.id, archived: false }))
      .then(changed, reportFailure(toasts, t.t('common.error')))
  return (
    <>
      {sessions.map(session => (
        <div className="s-archive-row" key={session.id}>
          <div className="s-archive-copy">
            <span className="s-block-title">{title(session)}</span>{' '}
            <span className="s-note">{session.preview}</span>{' '}
            <span className="s-note">
              {`${session.cwd?.split('/').at(-1) ?? ''} · ${t.t('settings.sessions.messages', { count: session.message_count })}`}
            </span>
          </div>
          <button className="s-button" onClick={() => unarchive(session)} type="button">
            <IconRestore size={14} />
            {t.t('settings.sessions.unarchive')}
          </button>
          <button
            aria-label={t.t('settings.sessions.deletePermanently')}
            className="s-icon"
            onClick={() => setDoomed(session)}
            type="button"
          >
            <IconTrash size={14} />
          </button>
        </div>
      ))}
      <ConfirmDialog
        busyLabel={t.t('settings.sessions.deletePermanently')}
        confirmLabel={t.t('settings.sessions.deletePermanently')}
        description={doomed === null ? '' : t.t('settings.sessions.deleteConfirm', { title: title(doomed) })}
        failedLabel={t.t('settings.sessions.deleteFailed')}
        onConfirm={async () => {
          if (doomed === null) return
          await (await backends.client()).call('sessions.delete', { session: doomed.id })
          changed()
        }}
        onOpenChange={open => !open && setDoomed(null)}
        open={doomed !== null}
        title={t.t('settings.sessions.deletePermanently')}
      />
    </>
  )
}

export const SessionsPage = ({ page }: PageViewProps) => {
  const { t, backends, settings } = useServices()
  const [archived, changed] = useArchived()
  const home = backends.home()
  const [open, setOpen] = useState(page === 'archived')
  // Archiving is the window's own agent's setting (main reads the active profile, not a scope).
  useEffect(() => settings.open(home), [settings, home])
  const ready = useConfigReady(home)
  return (
    <div className="s-stack">
      <details key={page} className="s-disclosure" open={page === 'history'}>
        <summary>{t.t('commandCenter.sections.sessions')}</summary>
        <History />
      </details>
      <Section title={t.t('features.settingsPages.archive')}>
        <Card>
          {ready && <AutoArchivePeriod />}
          <SettingRow
            control={
              <Button onClick={() => setOpen(value => !value)}>
                {t.t(
                  open
                    ? 'features.settingsPages.archiveChats.hide'
                    : 'features.settingsPages.archiveChats.view',
                )}
              </Button>
            }
            description={t.t('features.settingsPages.archiveChats.archivedDesc')}
            label={t.t('features.settingsPages.archiveChats.archived')}
          />
          {open && <ArchivedList changed={changed} sessions={archived} />}
        </Card>
      </Section>
      <Section title={t.t('features.settingsPages.newSessions')}>
        <Card>
          <ProjectDirRow />
        </Card>
      </Section>
    </div>
  )
}
