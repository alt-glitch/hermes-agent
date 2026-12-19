/**
 * The update hold screen (main `update-hold-overlay.tsx`): while an earlier `hermes update` holds
 * the install, main does not start the backend and starts it by itself when the hold ends. The
 * person sees what holds it and since when, can check again, quit, open the logs, or (confirmed,
 * and logged by main) start anyway.
 */

import type { Bridge } from '@hermes/desktop-ipc'
import { FileText, Loader2, Power, RefreshCw, TriangleAlert } from 'lucide-react'
import { useEffect, useState } from 'react'

import type { Translator } from '../i18n/load'
import { Button } from './button'
import type { Hold } from './machine'
import { Surface } from './screens'

type Busy = 'quit' | 'recheck' | 'start' | null

const clock = (ms: number): string =>
  new Date(ms).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })

export const HoldScreen = ({
  hold,
  t,
  bridge,
}: {
  readonly hold: Hold
  readonly t: Translator
  readonly bridge: Bridge
}) => {
  const [busy, setBusy] = useState<Busy>(null)
  const [confirming, setConfirming] = useState(false)
  const [refused, setRefused] = useState(false)
  const [checkedAt, setCheckedAt] = useState(() => Date.now())
  // Main checks the hold every second; this screen hears of it only when it changes.
  useEffect(() => {
    const timer = setInterval(() => setCheckedAt(Date.now()), 1_000)
    return () => clearInterval(timer)
  }, [])
  useEffect(() => {
    setConfirming(false)
    setBusy(null)
  }, [hold.pid])

  const recheck = (): void => {
    setRefused(false)
    setBusy('recheck')
    void bridge.invoke('backend.status').finally(() => {
      setCheckedAt(Date.now())
      setBusy(null)
    })
  }
  const startAnyway = (): void => {
    setBusy('start')
    const refuse = (): void => {
      setRefused(true)
      setConfirming(false)
      setBusy(null)
    }
    void bridge
      .invoke('backend.startAnyway', { pid: hold.pid })
      .then(ok => (ok ? undefined : refuse()), refuse)
  }

  return (
    <Surface className="boot-hold-surface">
      <div aria-labelledby="boot-hold-title" aria-modal className="boot-hold" role="alertdialog">
        <div className="boot-hold-head">
          <TriangleAlert className="boot-hold-icon" />
          <div>
            <h2 className="boot-hold-title" id="boot-hold-title">
              {confirming ? t.t('boot.updateHold.confirmTitle') : t.t('boot.updateHold.title')}
            </h2>
            <p className="boot-hold-description">
              {confirming ? t.t('boot.updateHold.confirmBody') : t.t('boot.updateHold.description')}
            </p>
          </div>
        </div>
        <div className="boot-hold-body">
          <div className="boot-hold-detail">
            <p>{t.t('boot.updateHold.heldByProcess', { pid: hold.pid })}</p>
            <p className="boot-hold-times">
              {t.t('boot.updateHold.since', { time: clock(hold.since) })} ·{' '}
              {t.t('boot.updateHold.lastChecked', { time: clock(checkedAt) })}
            </p>
          </div>
          {refused && <p className="boot-hold-refused">{t.t('boot.updateHold.startAnywayRefused')}</p>}
          {confirming ? (
            <div className="boot-hold-actions">
              <Button disabled={busy !== null} onClick={() => setConfirming(false)} variant="secondary">
                {t.t('boot.updateHold.confirmKeepWaiting')}
              </Button>
              <Button disabled={busy !== null} onClick={startAnyway} variant="destructive">
                {busy === 'start' && <Loader2 className="boot-spin" />}
                {t.t('boot.updateHold.confirmStart')}
              </Button>
            </div>
          ) : (
            <div className="boot-hold-choices">
              <div className="boot-hold-actions">
                <Button disabled={busy !== null} onClick={recheck} variant="default">
                  {busy === 'recheck' ? <Loader2 className="boot-spin" /> : <RefreshCw />}
                  {t.t('boot.updateHold.checkAgain')}
                </Button>
                <Button
                  disabled={busy !== null}
                  onClick={() => {
                    setBusy('quit')
                    bridge.send('app.quit')
                  }}
                  variant="secondary"
                >
                  {busy === 'quit' ? <Loader2 className="boot-spin" /> : <Power />}
                  {t.t('boot.updateHold.quit')}
                </Button>
                <Button onClick={() => bridge.send('log.reveal')} variant="ghost">
                  <FileText />
                  {t.t('boot.updateHold.openLogs')}
                </Button>
                <Button
                  className="boot-hold-start"
                  disabled={busy !== null}
                  onClick={() => {
                    setRefused(false)
                    setConfirming(true)
                  }}
                  variant="ghost"
                >
                  {t.t('boot.updateHold.startAnyway')}
                </Button>
              </div>
              <p className="boot-hold-hint">{t.t('boot.updateHold.recoveryHint')}</p>
            </div>
          )}
        </div>
      </div>
    </Surface>
  )
}
