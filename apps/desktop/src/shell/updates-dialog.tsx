/**
 * Version & updates, from the status bar's version button in both shells (main's
 * `openUpdateOverlayFor('client')`): the app's version and its update state as the main process's
 * updater reports it (`updates.status` and `updates.changed`, one tagged union), with the one action
 * each state allows: check now, install, restart to finish, try again. Main's changelog fetch, its
 * backend-update wait panel and its remote-backend rows are not carried (this app updates itself
 * only; a remote backend's updates have no verb on the wire).
 */

import type { ResultOf } from '@hermes/desktop-ipc'
import { useEffect, useState, type ReactNode } from 'react'

import { useServices } from '../app/services'
import { Button } from '../ui/button'
import { Loader } from '../ui/loader'
import { Tip } from '../ui/tooltip'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '../ui/dialog'

type UpdateStatus = ResultOf<'updates.status'>

/** The updater's state, followed while the dialog's owner is mounted; null until the first answer. */
const useUpdateStatus = (): UpdateStatus | null => {
  const { bridge } = useServices()
  const [status, setStatus] = useState<UpdateStatus | null>(null)
  useEffect(() => {
    let live = true
    bridge.invoke('updates.status').then(
      next => live && setStatus(next),
      () => undefined,
    )
    const off = bridge.on('updates.changed', next => live && setStatus(next))
    return () => {
      live = false
      off()
    }
  }, [bridge])
  return status
}

/** The version button: its label is the app's version; it opens the dialog. */
export const VersionButton = ({
  className,
  children,
}: {
  readonly className: string
  readonly children: ReactNode
}) => {
  const [open, setOpen] = useState(false)
  const { t } = useServices()
  return (
    <>
      <Tip label={t.t('shell.statusbar.toggleVersion')}>
        <button className={className} onClick={() => setOpen(true)} type="button">
          {children}
        </button>
      </Tip>
      {open && <UpdatesDialog onClose={() => setOpen(false)} />}
    </>
  )
}

const UpdatesDialog = ({ onClose }: { readonly onClose: () => void }) => {
  const { t, bridge } = useServices()
  const status = useUpdateStatus()
  const [working, setWorking] = useState(false)
  const run = (action: () => Promise<unknown>): void => {
    setWorking(true)
    void action()
      .catch(() => undefined)
      .finally(() => setWorking(false))
  }
  const check = () => run(() => bridge.invoke('updates.check', { force: true }))
  const apply = () => run(() => bridge.invoke('updates.apply'))
  const view = describe(status, t.t.bind(t))
  return (
    <Dialog onOpenChange={next => !next && onClose()} open>
      <DialogContent closeLabel={t.t('common.close')}>
        <DialogHeader>
          <DialogTitle>{view.title}</DialogTitle>
          <DialogDescription>{t.t('updates.version', { value: bridge.boot.version })}</DialogDescription>
        </DialogHeader>
        {(status === null || status.state === 'checking') && (
          <Loader className="mx-auto size-12" label={t.t('updates.checking')} type="lemniscate-bloom" />
        )}
        {view.body !== null && <p className="text-sm text-(--ui-text-secondary)">{view.body}</p>}
        {status?.state === 'downloading' && (
          <div
            aria-valuemax={100}
            aria-valuemin={0}
            aria-valuenow={Math.round(status.percent)}
            className="h-1.5 overflow-hidden rounded-full bg-(--ui-control-active-background)"
            role="progressbar"
          >
            <div className="h-full bg-primary" style={{ width: `${Math.round(status.percent)}%` }} />
          </div>
        )}
        <DialogFooter>
          {view.action === 'check' && (
            <Button loading={working} onClick={check} variant="outline">
              {t.t(status?.state === 'failed' ? 'updates.tryAgain' : 'updates.checkNow')}
            </Button>
          )}
          {view.action === 'apply' && (
            <>
              <Button onClick={onClose} variant="ghost">
                {t.t('updates.maybeLater')}
              </Button>
              <Button loading={working} onClick={apply}>
                {t.t(status?.state === 'ready' ? 'updates.restartToUpdate' : 'updates.updateNow')}
              </Button>
            </>
          )}
          {view.action === null && (
            <Button onClick={onClose} variant="outline">
              {t.t('updates.done')}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

interface View {
  readonly title: string
  readonly body: string | null
  /** The one action this state allows; null: only Done. */
  readonly action: 'check' | 'apply' | null
}

type T = ReturnType<typeof useServices>['t']['t']

/** What the dialog says in each state of the updater. */
const describe = (status: UpdateStatus | null, t: T): View => {
  if (status === null) return { title: t('updates.checking'), body: null, action: null }
  switch (status.state) {
    case 'unsupported':
      return { title: t('updates.notAvailableTitle'), body: t('updates.unsupportedMessage'), action: null }
    case 'idle':
      return {
        title: t('updates.allSetTitle'),
        body: `${t('updates.latestBody')} ${t('updates.lastChecked', {
          age: status.checkedAt === null ? t('updates.never') : new Date(status.checkedAt).toLocaleString(),
        })}`,
        action: 'check',
      }
    case 'checking':
      return { title: t('updates.checking'), body: null, action: null }
    case 'available':
      return {
        title: t('updates.availableTitle'),
        body: status.notes ?? t('updates.availableBodyRelease', { tag: status.next }),
        action: 'apply',
      }
    case 'downloading':
      return {
        title: t('updates.stages.fetch'),
        body: t('updates.availableBodyRelease', { tag: status.next }),
        action: null,
      }
    case 'ready':
      return {
        title: t('updates.updateStagedReady'),
        body: t('updates.availableBodyRelease', { tag: status.next }),
        action: 'apply',
      }
    case 'failed':
      return {
        title: t(status.code === 'check-failed' ? 'updates.checkFailedTitle' : 'updates.errorTitle'),
        body: status.message,
        action: 'check',
      }
  }
}
