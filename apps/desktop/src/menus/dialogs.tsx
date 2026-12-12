/**
 * The small dialogs a menu opens: a name to type (rename) and a question to confirm (delete).
 * Both stay open while their write runs and close only when it succeeded; a failure keeps the
 * dialog and says so, so the user never loses what they typed.
 */

import { Dialog } from 'radix-ui'
import { useEffectEvent, useLayoutEffect, useRef, useState, type ReactNode } from 'react'

import { useServices } from '../app/services'
import { composing } from '../core/ime'
import { CONFIRM_IDLE, confirmBusy, confirmStep, type ConfirmEvent } from '../ui/confirm'
import './dialogs.css'

export const DialogFrame = ({
  open,
  onOpenChange,
  title,
  description,
  children,
}: {
  readonly open: boolean
  readonly onOpenChange: (open: boolean) => void
  readonly title: string
  readonly description?: string
  readonly children: ReactNode
}) => (
  <Dialog.Root onOpenChange={onOpenChange} open={open}>
    <Dialog.Portal>
      <Dialog.Overlay className="app-dialog-overlay" />
      <Dialog.Content
        aria-describedby={description === undefined ? undefined : 'app-dialog-description'}
        className="app-dialog"
      >
        <Dialog.Title className="app-dialog-title">{title}</Dialog.Title>
        {description !== undefined && (
          <Dialog.Description className="app-dialog-description" id="app-dialog-description">
            {description}
          </Dialog.Description>
        )}
        {children}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
)

/** Both dialogs use one attempt per press. A ref guards two activations
 * before the next render. Closing externally retires even a pending reply. */
const useDialogAction = (open: boolean, onOpenChange: (open: boolean) => void, failedLabel: string) => {
  const [state, setState] = useState(CONFIRM_IDLE)
  const current = useRef(CONFIRM_IDLE)
  const serial = useRef(0)
  const step = (event: ConfirmEvent) => {
    const next = confirmStep(current.current, event)
    if (current.current !== next.state) {
      current.current = next.state
      setState(next.state)
    }
    return next.run
  }
  useLayoutEffect(() => {
    current.current = CONFIRM_IDLE
    setState(CONFIRM_IDLE)
    return () => {
      current.current = CONFIRM_IDLE
    }
  }, [open])
  const change = (next: boolean) => {
    if (!confirmBusy(current.current)) onOpenChange(next)
  }
  const submit = async (write: () => Promise<void>) => {
    const attempt = ++serial.current
    if (!open || !step({ kind: 'confirm', attempt })) return
    try {
      await write()
    } catch {
      step({ kind: 'failed', attempt, message: failedLabel })
      return
    }
    if (current.current.kind !== 'saving' || current.current.attempt !== attempt) return
    step({ kind: 'succeeded', attempt })
    onOpenChange(false)
  }
  return {
    busy: confirmBusy(state),
    failed: state.kind === 'idle' && state.error !== null,
    change,
    submit,
  }
}

export const RenameDialog = ({
  open,
  onOpenChange,
  current,
  onRename,
}: {
  readonly open: boolean
  readonly onOpenChange: (open: boolean) => void
  readonly current: string
  readonly onRename: (title: string) => Promise<void>
}) => {
  const { t } = useServices()
  const [value, setValue] = useState(current)
  const { busy, failed, change, submit } = useDialogAction(
    open,
    onOpenChange,
    t.t('sidebar.row.renameFailed'),
  )
  const input = useRef<HTMLInputElement>(null)
  const reset = useEffectEvent(() => setValue(current))
  useLayoutEffect(() => {
    if (!open) return
    reset()
    const timer = window.setTimeout(() => input.current?.select(), 0)
    return () => window.clearTimeout(timer)
  }, [open])
  const save = () => {
    if (value.trim() === current.trim()) return change(false)
    void submit(() => onRename(value))
  }
  const title = t.t('sidebar.row.renameTitle')
  return (
    <DialogFrame onOpenChange={change} open={open} title={title}>
      <input
        aria-label={t.shell === 'portal' ? title : undefined}
        className="app-dialog-input"
        disabled={busy}
        onChange={event => setValue(event.currentTarget.value)}
        onKeyDown={event => {
          if (event.key !== 'Enter' || event.repeat || composing(event.nativeEvent)) return
          event.preventDefault()
          save()
        }}
        placeholder={t.t('sidebar.row.untitledPlaceholder')}
        ref={input}
        value={value}
      />
      {failed && (
        <p className="app-dialog-error" role="alert">
          {t.t('sidebar.row.renameFailed')}
        </p>
      )}
      <div className="app-dialog-footer">
        <button className="app-dialog-button" disabled={busy} onClick={() => change(false)} type="button">
          {t.t('common.cancel')}
        </button>
        <button
          className="app-dialog-button"
          data-variant="primary"
          disabled={busy}
          onClick={save}
          type="button"
        >
          {t.t('common.save')}
        </button>
      </div>
    </DialogFrame>
  )
}

export const ConfirmDialog = ({
  open,
  onOpenChange,
  title,
  description,
  confirmLabel,
  busyLabel,
  failedLabel,
  onConfirm,
}: {
  readonly open: boolean
  readonly onOpenChange: (open: boolean) => void
  readonly title: string
  readonly description: string
  readonly confirmLabel: string
  readonly busyLabel: string
  readonly failedLabel: string
  readonly onConfirm: () => Promise<void>
}) => {
  const { t } = useServices()
  const { busy, failed, change, submit } = useDialogAction(open, onOpenChange, failedLabel)
  return (
    <DialogFrame description={description} onOpenChange={change} open={open} title={title}>
      {failed && (
        <p className="app-dialog-error" role="alert">
          {failedLabel}
        </p>
      )}
      <div className="app-dialog-footer">
        <button className="app-dialog-button" disabled={busy} onClick={() => change(false)} type="button">
          {t.t('common.cancel')}
        </button>
        <button
          className="app-dialog-button"
          data-variant="danger"
          disabled={busy}
          onClick={() => void submit(onConfirm)}
          type="button"
        >
          {busy ? busyLabel : confirmLabel}
        </button>
      </div>
    </DialogFrame>
  )
}
