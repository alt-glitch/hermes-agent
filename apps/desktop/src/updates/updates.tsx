import { useEffect, useState } from 'react'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { DialogFrame } from '../menus/dialogs'
import { Codicon } from '../ui/icon'
import { PixelIcon } from '../ui/pixel-icon'
import { updateLine } from './state'
import './updates.css'

export const RELEASES_URL = 'https://github.com/NousResearch/hermes-agent/releases'

export const VersionButton = ({ className }: { readonly className: string }) => {
  const { bridge, updates, t } = useServices()
  const status = useStore(updates.status)
  const open = useStore(updates.open)
  const icon =
    status?.state === 'failed'
      ? 'warning'
      : status?.state === 'ready'
        ? 'arrow-circle-up'
        : status?.state === 'available'
          ? 'cloud-download'
          : status?.state === 'downloading' || status?.state === 'checking'
            ? 'sync'
            : 'hash'
  return (
    <button
      className={className}
      type="button"
      aria-haspopup="dialog"
      aria-expanded={open}
      data-update-state={status?.state}
      onClick={() => updates.open.set(true)}
      title={updateLine(status, t)}
    >
      {icon === 'hash' ? <PixelIcon className="size-3" name="hash" /> : <Codicon name={icon} />}
      <span className="truncate">{'v' + bridge.boot.version}</span>
      {status?.state === 'downloading' && <span>{status.percent}%</span>}
    </button>
  )
}

const PrestageSetting = () => {
  const { bridge, t } = useServices()
  const [value, setValue] = useState<boolean | null>(null)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let waiting = true
    const off = bridge.on('settings.changed', data => {
      waiting = false
      setValue(data.backgroundPrestage)
    })
    void bridge.invoke('settings.get').then(
      data => waiting && setValue(data.backgroundPrestage),
      () => waiting && setFailed(true),
    )
    return () => {
      waiting = false
      off()
    }
  }, [bridge])
  const change = async (next: boolean) => {
    if (busy) return
    setBusy(true)
    setFailed(false)
    try {
      const settings = await bridge.invoke('settings.set', { backgroundPrestage: next })
      setValue(settings.backgroundPrestage)
    } catch {
      setFailed(true)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="update-prestage">
      <label>
        <input
          type="checkbox"
          checked={value ?? false}
          disabled={busy || value === null}
          onChange={event => void change(event.currentTarget.checked)}
        />
        {t.t('settings.about.prestageTitle')}
      </label>
      <p>{t.t('settings.about.prestageDesc')}</p>
      {failed && (
        <p role="alert" className="app-dialog-error">
          {t.t('settings.about.prestageFailed')}
        </p>
      )}
    </div>
  )
}

export const UpdatePanel = () => {
  const { updates, t, bridge, toasts } = useServices()
  const open = useStore(updates.open)
  const status = useStore(updates.status)
  const pending = useStore(updates.pending)
  if (!open) return null
  const available = status?.state === 'ready' || status?.state === 'available'
  const checkable =
    status && status.state !== 'unsupported' && status.state !== 'downloading' && status.state !== 'ready'
  const failure = status?.state === 'failed'
  const detail = failure
    ? status.message
    : status?.state === 'unsupported'
      ? status.reason
      : status?.state === 'available'
        ? status.notes
        : null
  const notes = t.t('updates.releaseNotes')
  const releaseNotes = () => {
    void bridge
      .invoke('shell.openExternal', { url: RELEASES_URL })
      .catch(reason => toasts.show({ kind: 'error', title: notes, message: String(reason) }))
  }
  return (
    <DialogFrame open={open} onOpenChange={updates.open.set} title={t.t('settings.about.updates')}>
      <div className="update-panel" data-state={status?.state}>
        <div className="update-card">
          <div>
            {t.t('updates.appName')} · {t.t('updates.version', { value: bridge.boot.version })}
            {status && 'next' in status && <strong> → {status.next}</strong>}
          </div>
          <p role="status">{updateLine(status, t)}</p>
          {status?.state === 'downloading' && (
            <progress value={status.percent} max={100} aria-label={t.t('updates.stages.fetch')} />
          )}
          {status?.state === 'idle' && status.checkedAt !== null && (
            <small>{t.t('updates.lastChecked', { age: new Date(status.checkedAt).toLocaleString() })}</small>
          )}
          {detail && (
            <pre className={failure ? 'app-dialog-error' : undefined} role={failure ? 'alert' : undefined}>
              {detail}
            </pre>
          )}
          <button type="button" className="update-notes" onClick={releaseNotes}>
            {notes}
            <Codicon name="link-external" />
          </button>
        </div>
        {status && status.state !== 'unsupported' && <PrestageSetting />}
        <div className="app-dialog-footer">
          <button className="app-dialog-button" type="button" onClick={() => updates.open.set(false)}>
            {t.t(available ? 'updates.maybeLater' : 'common.close')}
          </button>
          {checkable && (
            <button
              className="app-dialog-button"
              type="button"
              disabled={pending !== null || status.state === 'checking'}
              data-variant={available ? undefined : 'primary'}
              onClick={() => void updates.check()}
            >
              {t.t(failure ? 'updates.tryAgain' : 'updates.checkNow')}
            </button>
          )}
          {available && (
            <button
              className="app-dialog-button"
              type="button"
              data-variant="primary"
              disabled={pending !== null}
              onClick={() => void updates.apply()}
            >
              {t.t(status.state === 'ready' ? 'updates.restartToUpdate' : 'updates.updateNow')}
            </button>
          )}
        </div>
      </div>
    </DialogFrame>
  )
}
