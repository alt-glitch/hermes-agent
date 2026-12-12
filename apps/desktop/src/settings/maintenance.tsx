/** Operations shared by System, the classic Command Center, and Backup. */
import type { CuratorStatus, MaintenanceAction, MaintenanceResult, Memory, ResetMemory } from '@hermes/wire'
import { useEffect, useState } from 'react'

import { useServices } from '../app/services'
import type { MessageKey } from '../i18n/types'
import { ConfirmDialog } from '../menus/dialogs'
import { Button } from './blocks'
import { MemoryLayers } from './pages/config-custom'
import { SettingRow } from './row'

type Action = MaintenanceAction['action']
const ACTIONS: readonly (readonly [Action, MessageKey, MessageKey])[] = [
  ['doctor', 'commandCenter.maintenance.doctor', 'commandCenter.maintenance.doctorDesc'],
  [
    'security_audit',
    'commandCenter.maintenance.securityAudit',
    'commandCenter.maintenance.securityAuditDesc',
  ],
  ['debug_share', 'commandCenter.maintenance.debugShare', 'commandCenter.maintenance.debugShareDesc'],
  ['backup', 'commandCenter.maintenance.backup', 'commandCenter.maintenance.backupDesc'],
]

const Result = ({ result }: { readonly result: MaintenanceResult }) => {
  const { backends, bridge, t } = useServices()
  const { path, url, success, output } = result
  return (
    <div className="s-operation-result" role={success ? 'status' : 'alert'}>
      <pre>{output}</pre>
      {path !== null &&
        (backends.connection === 'local' ? (
          <Button onClick={() => bridge.send('shell.reveal', { path })}>
            {t.t('settings.backup.backupKept', { path })}
          </Button>
        ) : (
          <p>{t.t('settings.backup.backupKept', { path })}</p>
        ))}
      {url !== null && (
        <Button onClick={() => bridge.send('clipboard.writeText', { text: url })}>
          {t.t('commandCenter.maintenance.copyLink')}
        </Button>
      )}
    </div>
  )
}

export const Operations = ({ backupOnly = false }: { readonly backupOnly?: boolean }) => {
  const { t, backends } = useServices()
  const [busy, setBusy] = useState<Action | null>(null)
  const [result, setResult] = useState<MaintenanceResult | null>(null)
  const [confirm, setConfirm] = useState(false)
  const [failed, setFailed] = useState<string | null>(null)
  const run = async (action: Action, consent = false): Promise<void> => {
    if (busy !== null) return
    setBusy(action)
    setResult(null)
    setFailed(null)
    try {
      const client = await backends.client()
      setResult(await client.call('maintenance.run', { action, consent }))
    } catch (error) {
      setFailed(String(error))
    } finally {
      setBusy(null)
    }
  }
  return (
    <>
      {backupOnly ? (
        <div className="s-backup-row">
          <p className="s-backup-help">{t.t('settings.backup.backupHelp')}</p>
          <Button disabled={busy !== null} onClick={() => void run('backup')}>
            {t.t(busy ? 'settings.backup.backupRunning' : 'settings.backup.backup')}
          </Button>
        </div>
      ) : (
        <>
          <div className="s-subhead">{t.t('commandCenter.maintenance.runOps')}</div>
          {ACTIONS.map(([action, title, description]) => (
            <div className="s-op" key={action}>
              <div className="s-op-copy">
                <div className="s-op-title">{t.t(title)}</div>{' '}
                <div className="s-op-desc">{t.t(description)}</div>
              </div>
              <button
                className="s-op-run"
                data-action={action}
                disabled={busy !== null}
                onClick={() => (action === 'debug_share' ? setConfirm(true) : void run(action))}
                type="button"
              >
                {t.t(busy === action ? 'commandCenter.maintenance.running' : title)}
              </button>
            </div>
          ))}
        </>
      )}
      {failed !== null && (
        <p role="alert" className="s-operation-result">
          {failed}
        </p>
      )}
      {result !== null && <Result result={result} />}
      {confirm && (
        <ConfirmDialog
          open
          onOpenChange={setConfirm}
          title={t.t('commandCenter.maintenance.debugShareConfirm')}
          description={t.t('commandCenter.maintenance.debugShareConfirmDesc')}
          confirmLabel={t.t('commandCenter.maintenance.debugShare')}
          busyLabel={t.t('commandCenter.maintenance.debugShareRunning')}
          failedLabel={t.t('commandCenter.maintenance.debugShareFailed')}
          onConfirm={() => run('debug_share', true)}
        />
      )}
    </>
  )
}

const Curator = () => {
  const { t, backends } = useServices()
  const [status, setStatus] = useState<CuratorStatus | null>(null)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState<string | null>(null)
  const [reload, setReload] = useState(0)
  useEffect(() => {
    let active = true
    void backends
      .client()
      .then(client => client.call('curator.status'))
      .then(
        value => {
          if (!active) return
          setFailed(null)
          return setStatus(value)
        },
        error => active && setFailed(String(error)),
      )
    return () => {
      active = false
    }
  }, [backends, reload])
  const change = async (run: boolean): Promise<void> => {
    if (!status || busy) return
    setBusy(true)
    setFailed(null)
    try {
      const client = await backends.client()
      setStatus(
        run
          ? await client.call('curator.run')
          : await client.call('curator.pause', { paused: !status.paused }),
      )
    } catch (error) {
      setFailed(String(error))
    } finally {
      setBusy(false)
    }
  }
  const label =
    status === null
      ? 'common.loading'
      : !status.enabled
        ? 'commandCenter.maintenance.curatorDisabled'
        : status.paused
          ? 'commandCenter.maintenance.curatorPaused'
          : 'commandCenter.maintenance.curatorActive'
  const last = status?.last_run_at
    ? t.t('commandCenter.maintenance.curatorLastRun', { when: new Date(status.last_run_at).toLocaleString() })
    : t.t('commandCenter.maintenance.curatorNeverRan')
  return (
    <>
      <div className="s-subhead">{t.t('commandCenter.maintenance.curator')}</div>
      <SettingRow
        badge={
          <span className="s-pill" data-tone={status?.enabled && !status.paused ? 'good' : undefined}>
            {t.t(label)}
          </span>
        }
        control={
          <>
            <Button disabled={busy || !status?.enabled} onClick={() => void change(false)}>
              {t.t(status?.paused ? 'commandCenter.maintenance.resume' : 'commandCenter.maintenance.pause')}
            </Button>
            <Button disabled={busy || !status?.enabled} onClick={() => void change(true)}>
              {t.t(busy ? 'commandCenter.maintenance.running' : 'commandCenter.maintenance.runNow')}
            </Button>
          </>
        }
        description={t.t('commandCenter.maintenance.curatorDesc') + ' · ' + last}
        label={t.t('commandCenter.maintenance.curator')}
      />
      {status?.summary && (
        <p className="s-operation-result" role="status">
          {status.summary}
        </p>
      )}
      {failed && (
        <p role="alert">
          {failed} <Button onClick={() => setReload(n => n + 1)}>{t.t('common.retry')}</Button>
        </p>
      )}
    </>
  )
}

const MemoryFiles = () => {
  const { t, backends, toasts } = useServices()
  const [memory, setMemory] = useState<Memory | null>(null)
  const [target, setTarget] = useState<ResetMemory['target'] | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const [reload, setReload] = useState(0)
  useEffect(() => {
    let active = true
    void backends
      .client()
      .then(client => client.call('memory.get'))
      .then(
        value => {
          if (!active) return
          setFailed(null)
          return setMemory(value)
        },
        error => active && setFailed(String(error)),
      )
    return () => {
      active = false
    }
  }, [backends, reload])
  const caption = (key: 'memory' | 'user') =>
    t.t(key === 'memory' ? 'commandCenter.maintenance.memoryFile' : 'commandCenter.maintenance.userFile')
  const reset = async (): Promise<void> => {
    if (!target) return
    const client = await backends.client()
    setMemory(await client.call('memory.reset', { target }))
    const files = target === 'all' ? 'MEMORY.md, USER.md' : target === 'memory' ? 'MEMORY.md' : 'USER.md'
    toasts.show({ kind: 'success', message: t.t('commandCenter.maintenance.resetDone', { files }) })
  }
  return (
    <>
      <div className="s-subhead">{t.t('commandCenter.maintenance.memoryData')}</div>
      <MemoryLayers summary />
      {failed && (
        <p role="alert">
          {failed} <Button onClick={() => setReload(n => n + 1)}>{t.t('common.retry')}</Button>
        </p>
      )}
      {(['memory', 'user'] as const).map(key => {
        const content = memory?.[key] ?? ''
        return (
          <SettingRow
            key={key}
            control={
              <Button disabled={!content} onClick={() => setTarget(key)}>
                {t.t(
                  key === 'memory'
                    ? 'commandCenter.maintenance.resetMemory'
                    : 'commandCenter.maintenance.resetUser',
                )}
              </Button>
            }
            label={
              <>
                {caption(key)}
                <span className="s-note">
                  {content
                    ? new TextEncoder().encode(content).length + ' B'
                    : t.t('commandCenter.maintenance.empty')}
                </span>
              </>
            }
          />
        )
      })}
      {memory?.memory && memory.user && (
        <Button onClick={() => setTarget('all')}>{t.t('commandCenter.maintenance.resetAll')}</Button>
      )}
      {target && (
        <ConfirmDialog
          open
          onOpenChange={open => !open && setTarget(null)}
          title={t.t('commandCenter.maintenance.resetConfirm', {
            target: target === 'all' ? 'MEMORY.md, USER.md' : caption(target),
          })}
          description={backends.home()}
          confirmLabel={t.t('common.remove')}
          busyLabel={t.t('commandCenter.maintenance.running')}
          failedLabel={t.t('commandCenter.maintenance.resetFailed')}
          onConfirm={reset}
        />
      )}
    </>
  )
}

export const Maintenance = () => (
  <>
    <Operations />
    <Curator />
    <MemoryFiles />
  </>
)
