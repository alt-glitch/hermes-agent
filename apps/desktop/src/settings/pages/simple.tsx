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
  IconPlus,
  IconRefresh,
  IconRestore,
  IconTrash,
} from '@tabler/icons-react'
import { useEffect, useState, type ReactNode } from 'react'

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { Button, Card, Section } from '../blocks'
import { Choice, Toggle } from '../controls'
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
  const icon = (node: ReactNode) => (shell === 'classic' ? node : null)
  return (
    <div className="s-stack">
      {shell === 'classic' && <p className="s-note">{t.t('settings.backup.intro')}</p>}
      <div className="s-block">
        {icon(<IconArchive size={16} />)}
        <div className="s-block-copy">
          <span className="s-block-title">{t.t('settings.backup.backupTitle')}</span>
          <p>{t.t('settings.backup.backupHelp')}</p>
        </div>
        <Button>{t.t('settings.backup.backup')}</Button>
      </div>
      <div className="s-block">
        {icon(<IconCloudUpload size={16} />)}
        <div className="s-block-copy">
          <span className="s-block-title">{t.t('settings.backup.transferTitle')}</span>
          <p>{t.t('settings.backup.transferHelp')}</p>
          <div className="s-signin">
            <p className="s-block-title">{t.t('settings.backup.signInTitle')}</p>
            <p>{t.t('settings.backup.signInHelp')}</p>
            <Button>{t.t('settings.backup.signIn')}</Button>
          </div>
        </div>
      </div>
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
  return (
    <div className="s-stack">
      <div className="s-notice">
        <span className="s-block-title">{t.t('settings.billing.state.notice.loggedOut.title')}</span>
        <span>{t.t('settings.billing.state.notice.loggedOut.message')}</span>
        <Button tone="primary">{t.t('settings.backup.signIn')}</Button>
      </div>
      {shell === 'portal' ? (
        <Section title={t.t('features.settingsPages.account.planCredits')}>{summary}</Section>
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

const useArchived = (): readonly Session[] => {
  const { backends } = useServices()
  const [sessions, setSessions] = useState<readonly Session[]>([])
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
  }, [backends])
  return sessions
}

const ARCHIVE_DAYS = [0, 7, 14, 30, 60, 90] as const

export const SessionsPage = ({ shell, page }: PageViewProps) => {
  const { t, config } = useServices()
  const archived = useArchived()
  const cwd = useStore(config.state, state => {
    const terminal = state.value?.values['terminal']
    const value =
      terminal !== null && typeof terminal === 'object' && !Array.isArray(terminal)
        ? (terminal as Readonly<Record<string, unknown>>)['cwd']
        : undefined
    return typeof value === 'string' ? value : ''
  })
  const [days, setDays] = useState('0')
  if (shell === 'portal')
    return (
      <div className="s-stack">
        <Section title={t.t('features.settingsPages.archive')}>
          <Card>
            <SettingRow
              control={
                <Choice
                  label={t.t('features.settingsPages.archiveChats.period')}
                  onChange={setDays}
                  options={ARCHIVE_DAYS.map(n => ({
                    value: String(n),
                    label:
                      n === 0
                        ? t.t('features.settingsPages.archiveChats.off')
                        : t.t('features.settingsPages.archiveChats.afterDays', { days: n }),
                  }))}
                  value={days}
                />
              }
              description={t.t('settings.sessions.autoArchiveDesc')}
              label={t.t('settings.sessions.autoArchiveTitle')}
            />
            <SettingRow
              control={<Button>{t.t('features.settingsPages.archiveChats.view')}</Button>}
              description={t.t('features.settingsPages.archiveChats.archivedDesc')}
              label={t.t('features.settingsPages.archiveChats.archived')}
            />
          </Card>
        </Section>
        <Section title={t.t('features.settingsPages.newSessions')}>
          <Card>
            <SettingRow
              control={<Button>{t.t('settings.sessions.choose')}</Button>}
              description={t.t('settings.sessions.defaultsTo', { label: cwd })}
              label={t.t('settings.sessions.defaultDirTitle')}
            />
          </Card>
        </Section>
      </div>
    )
  if (page === 'default-directory') return null
  const autoLabel = t.t('settings.sessions.autoArchiveTitle')
  return (
    <div className="s-stack">
      <SettingRow
        control={
          <Toggle checked={days !== '0'} label={autoLabel} onChange={on => setDays(on ? '30' : '0')} />
        }
        description={t.t('settings.sessions.autoArchiveDesc')}
        label={autoLabel}
      />
      <div className="s-archive">
        <div className="s-archive-head">
          <IconArchive size={14} />
          <span>{t.t('settings.sessions.archivedTitle')}</span>{' '}
          <span className="s-note">{archived.length}</span>
        </div>
        <p className="s-note">{t.t('settings.sessions.archivedIntro')}</p>
        {archived.map(session => (
          <div className="s-archive-row" key={session.id}>
            <div className="s-archive-copy">
              <span className="s-block-title">{session.title ?? session.preview}</span>{' '}
              <span className="s-note">{session.preview}</span>{' '}
              <span className="s-note">
                {`${session.cwd?.split('/').at(-1) ?? ''} · ${t.t('settings.sessions.messages', { count: session.message_count })}`}
              </span>
            </div>
            <button className="s-button" type="button">
              <IconRestore size={14} />
              {t.t('settings.sessions.unarchive')}
            </button>
            <button aria-label={t.t('settings.sessions.deletePermanently')} className="s-icon" type="button">
              <IconTrash size={14} />
            </button>
          </div>
        ))}
      </div>
    </div>
  )
}
