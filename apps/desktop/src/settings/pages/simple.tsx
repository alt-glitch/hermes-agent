/**
 * The short pages: About (app version, updates over IPC), Backup & Transfer, Account & Plan,
 * Plugins, Passwords & Logins, Web access, Chats & History (archived chats from
 * `sessions.list {archived}`). Where the backend has no method yet the page shows what main
 * shows on an empty home: signed out, nothing saved, no plugin settings.
 */

import type { ResultOf } from '@hermes/desktop-ipc'
import type { Session } from '@hermes/wire'
import {
  IconArchive,
  IconCloudUpload,
  IconDownload,
  IconExternalLink,
  IconFolderOpen,
  IconPlus,
  IconRefresh,
  IconRestore,
  IconTrash,
} from '@tabler/icons-react'
import { useEffect, useState } from 'react'

import { useServices } from '../../app/services'
import { Button, Card, Section } from '../blocks'
import { ConfirmDialog } from '../../menus/dialogs'
import { Choice, NumberBox, Toggle } from '../controls'
import { useConfigReady, useConfigValue } from '../fields'
import { SettingRow } from '../row'
import { AppliesTo } from '../scope'
import type { PageViewProps } from './views'

const RELEASES_URL = 'https://github.com/NousResearch/hermes-agent/releases'

type UpdateStatus = ResultOf<'updates.status'>

const useUpdates = (): [UpdateStatus | null, () => void] => {
  const { bridge } = useServices()
  const [status, setStatus] = useState<UpdateStatus | null>(null)
  useEffect(() => {
    let live = true
    bridge.invoke('updates.status').then(
      next => live && setStatus(next),
      () => undefined,
    )
    const off = bridge.on('updates.changed', setStatus)
    return () => {
      live = false
      off()
    }
  }, [bridge])
  const check = () => void bridge.invoke('updates.check', { force: true }).then(setStatus, () => undefined)
  return [status, check]
}

const lastChecked = (status: UpdateStatus | null, never: string): string =>
  status !== null && status.state === 'idle' && status.checkedAt !== null
    ? new Date(status.checkedAt).toLocaleString()
    : never

export const AboutPage = ({ shell }: PageViewProps) => {
  const { t, bridge } = useServices()
  const [status, check] = useUpdates()
  const version = bridge.boot.version
  const checked = t.t('updates.lastChecked', { age: lastChecked(status, t.t('updates.never')) })
  const open = () => void bridge.invoke('shell.openExternal', { url: RELEASES_URL }).catch(() => undefined)
  if (shell === 'portal')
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
            description={`${t.t('updates.version', { value: version })} · ${t.t('updates.latestBody').replace(/\.$/, '')} · ${checked}`}
            label={t.t('features.settingsPages.about.app')}
          />
        </Card>
      </Section>
    )
  return (
    <div className="s-about">
      <h2>Hermes</h2>
      <p className="s-note">{t.t('updates.version', { value: version })}</p>
      <div className="s-about-card">
        <div className="s-about-head">
          <IconDownload size={14} />
          <span>{t.t('settings.about.updates')}</span>
          <IconRefresh className="s-hidden-icon" size={14} />
        </div>
        <p>{t.t('updates.latestBody')}</p>
        <p className="s-note">{checked}</p>
        <div className="s-about-actions">
          <button className="s-button" onClick={check} type="button">
            <IconRefresh size={14} />
            {t.t('updates.checkNow')}
          </button>
          <a className="s-link" href={RELEASES_URL} onClick={event => (event.preventDefault(), open())}>
            <IconExternalLink size={14} />
            {t.t('updates.releaseNotes')}
          </a>
        </div>
      </div>
      <dl className="s-facts">
        <dt>{t.t('features.settingsPages.version')}</dt>
        <dd>{`v${version}`}</dd>
      </dl>
    </div>
  )
}

export const BackupPage = ({ shell }: PageViewProps) => {
  const { t } = useServices()
  const hide = shell === 'portal'
  return (
    <div>
      {shell === 'classic' && <p className="s-note s-lead">{t.t('settings.backup.intro')}</p>}
      <section className="s-backup">
        <div className="s-backup-head">
          <IconArchive aria-hidden={hide} size={16} />
          <span>{t.t('settings.backup.backupTitle')}</span>
        </div>
        <div className="s-backup-row">
          <p className="s-backup-help">{t.t('settings.backup.backupHelp')}</p>
          <Button>{t.t('settings.backup.backup')}</Button>
        </div>
      </section>
      <section className="s-backup">
        <div className="s-backup-head">
          <IconCloudUpload aria-hidden={hide} size={16} />
          <span>{t.t('settings.backup.transferTitle')}</span>
        </div>
        <p className="s-backup-help" data-lead>
          {t.t('settings.backup.transferHelp')}
        </p>
        <div className="s-backup-signin">
          <p className="s-backup-signin-title">{t.t('settings.backup.signInTitle')}</p>
          <p className="s-backup-help">{t.t('settings.backup.signInHelp')}</p>
          <Button tone="primary">{t.t('settings.backup.signIn')}</Button>
        </div>
      </section>
    </div>
  )
}

export const BillingPage = ({ shell }: PageViewProps) => {
  const { t } = useServices()
  const summary = (
    <div className="s-summary">
      {(['balance', 'plan', 'autoRefill'] as const).map(key => (
        <div className="s-summary-item" key={key}>
          <span className="s-note">{t.t(`settings.billing.summary.${key}`)}</span>
          <span>—</span>
        </div>
      ))}
    </div>
  )
  const rows = (
    <Card>
      {(['balance', 'plan', 'autoRefill'] as const).map(key => (
        <SettingRow
          control={<span className="s-value">—</span>}
          key={key}
          label={t.t(`settings.billing.summary.${key}`)}
        />
      ))}
    </Card>
  )
  return (
    <div className="s-stack">
      <div className="s-notice">
        <span className="s-block-title">{t.t('settings.billing.state.notice.loggedOut.title')}</span>{' '}
        <span className="s-notice-text">{t.t('settings.billing.state.notice.loggedOut.message')}</span>
        <Button size="sm" tone={shell === 'portal' ? 'default' : 'primary'}>
          {t.t('settings.backup.signIn')}
        </Button>
      </div>
      {shell === 'portal' ? (
        <Section title={t.t('features.settingsPages.account.planCredits')}>{rows}</Section>
      ) : (
        summary
      )}
    </div>
  )
}

export const PluginsPage = ({ shell }: PageViewProps) => {
  const { t } = useServices()
  const manage = (
    <a className="s-link" href="#/capabilities?tab=plugins">
      {t.t('settings.pluginPages.manage')}
    </a>
  )
  const empty = <div className="s-empty-text">{t.t('settings.pluginPages.empty')}</div>
  return shell === 'portal' ? (
    <>
      <AppliesTo />
      {empty}
      {manage}
    </>
  ) : (
    <>
      <AppliesTo />
      {manage}
      <p className="s-note">{t.t('settings.pluginPages.blurb')}</p>
      {empty}
    </>
  )
}

export const VaultPage = ({ shell }: PageViewProps) => {
  const { t } = useServices()
  if (shell === 'portal')
    return (
      <>
        <AppliesTo />
        <Section
          description={t.t('features.settingsPages.vault.credentialsDesc')}
          title={t.t('features.settingsPages.vault.credentials')}
        >
          <Card>
            <div className="s-empty-row">
              <span>{t.t('settings.vault.emptyDesc')}</span>
              <Button>{t.t('settings.vault.add')}</Button>
            </div>
          </Card>
        </Section>
      </>
    )
  return (
    <>
      <AppliesTo />
      <div className="s-stack">
        <div className="s-toolbar">
          <button className="s-button" type="button">
            <IconPlus size={14} />
            {t.t('settings.vault.add')}
          </button>
        </div>
        <p className="s-note">{t.t('settings.vault.blurb')}</p>
        <div className="s-empty-text">
          <span className="s-block-title">{t.t('settings.vault.empty')}</span>{' '}
          <span>{t.t('settings.vault.emptyDesc')}</span>
        </div>
      </div>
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
  const { backends } = useServices()
  const enabled = useConfigValue('sessions.auto_archive', backends.home())
  const days = useConfigValue('sessions.auto_archive_days', backends.home())
  const stored = typeof days.value === 'number' && days.value > 0 ? Math.round(days.value) : null
  return {
    enabled: enabled.value === true,
    days: stored ?? ARCHIVE_DEFAULT_DAYS,
    save: (on: boolean, period: number) => {
      if (on !== (enabled.value === true)) enabled.set(on)
      if (period !== stored) days.set(period)
    },
  }
}

const AutoArchivePeriod = () => {
  const { t } = useServices()
  const archive = useAutoArchive()
  const periods = [...new Set([...ARCHIVE_PERIODS, archive.days])].toSorted((a, b) => a - b)
  return (
    <SettingRow
      control={
        <Choice
          label={t.t('features.settingsPages.archiveChats.period')}
          onChange={value =>
            value === 'off' ? archive.save(false, archive.days) : archive.save(true, Number(value))
          }
          options={[
            { value: 'off', label: t.t('features.settingsPages.archiveChats.off') },
            ...periods.map(days => ({
              value: String(days),
              label: t.t('features.settingsPages.archiveChats.afterDays', { days }),
            })),
          ]}
          value={archive.enabled ? String(archive.days) : 'off'}
        />
      }
      description={t.t('settings.sessions.autoArchiveDesc')}
      label={t.t('settings.sessions.autoArchiveTitle')}
    />
  )
}

const AutoArchiveSwitch = () => {
  const { t } = useServices()
  const archive = useAutoArchive()
  const label = t.t('settings.sessions.autoArchiveTitle')
  const daysLabel = t.t('settings.sessions.autoArchiveDaysLabel')
  return (
    <>
      <SettingRow
        control={
          <Toggle checked={archive.enabled} label={label} onChange={on => archive.save(on, archive.days)} />
        }
        description={t.t('settings.sessions.autoArchiveDesc')}
        label={label}
      />
      {archive.enabled && (
        <SettingRow
          control={
            <span className="s-inline">
              <NumberBox
                label={daysLabel}
                onCommit={next => archive.save(true, Math.max(1, Math.round(next ?? 1)))}
                placeholder=""
                value={archive.days}
              />
              <span className="s-note">{t.t('settings.sessions.autoArchiveDaysUnit')}</span>
            </span>
          }
          label={daysLabel}
        />
      )}
    </>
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
  const { t, backends } = useServices()
  const [doomed, setDoomed] = useState<Session | null>(null)
  const unarchive = (session: Session): void =>
    void backends
      .client()
      .then(client => client.call('sessions.update', { session: session.id, archived: false }))
      .then(changed, () => undefined)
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

/**
 * Where new chats start is a desktop setting main keeps beside the window (`settings.
 * getDefaultProjectDir`, falling back to the user's home folder); this app's bridge has no such
 * setting yet, so the row shows the unset state with main's `~` fallback.
 */
const DefaultDirectory = () => {
  const { t } = useServices()
  return (
    <SettingRow
      control={<Button>{t.t('settings.sessions.choose')}</Button>}
      description={t.t('settings.sessions.defaultsTo', { label: '~' })}
      label={t.t('settings.sessions.defaultDirTitle')}
    />
  )
}

export const SessionsPage = ({ shell, page }: PageViewProps) => {
  const { t, backends, settings } = useServices()
  const [archived, changed] = useArchived()
  const home = backends.home()
  const [open, setOpen] = useState(false)
  // Archiving is the window's own agent's setting (main reads the active profile, not a scope).
  useEffect(() => settings.open(home), [settings, home])
  const ready = useConfigReady(home)
  if (shell === 'portal')
    return (
      <div className="s-stack">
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
            <DefaultDirectory />
          </Card>
        </Section>
      </div>
    )
  if (page === 'default-directory')
    return (
      <div className="s-stack">
        <div className="s-section-head">
          <span className="s-block-title">
            <IconFolderOpen size={14} /> {t.t('settings.sessions.defaultDirTitle')}
          </span>
          <p>{t.t('settings.sessions.defaultDirDesc')}</p>
        </div>
        <SettingRow
          control={<Button>{t.t('settings.sessions.choose')}</Button>}
          description={t.t('settings.sessions.defaultsTo', { label: '~' })}
          label={t.t('settings.sessions.notSet')}
        />
      </div>
    )
  return (
    <div className="s-stack">
      {ready && <AutoArchiveSwitch />}
      <div className="s-archive">
        <div className="s-archive-head">
          <IconArchive size={14} />
          <span>{t.t('settings.sessions.archivedTitle')}</span>{' '}
          <span className="s-note">{archived.length}</span>
        </div>
        <p className="s-note">{t.t('settings.sessions.archivedIntro')}</p>
        <ArchivedList changed={changed} sessions={archived} />
      </div>
    </div>
  )
}
