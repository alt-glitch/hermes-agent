/**
 * The small dialogs a menu opens: a name to type (rename) and a question to confirm (delete).
 * Both stay open while their write runs and close only when it succeeded; a failure keeps the
 * dialog and says so, so the user never loses what they typed.
 */

import { Dialog } from 'radix-ui'
import { useEffect, useRef, useState, type ReactNode } from 'react'

import { useServices } from '../app/services'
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
  const { t, look } = useServices()
  const [value, setValue] = useState(current)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (!open) return
    setValue(current)
    setFailed(false)
    const timer = window.setTimeout(() => input.current?.select(), 0)
    return () => window.clearTimeout(timer)
  }, [current, open])
  const submit = async (): Promise<void> => {
    if (busy) return
    if (value.trim() === current.trim()) return onOpenChange(false)
    setBusy(true)
    try {
      await onRename(value)
      onOpenChange(false)
    } catch {
      setFailed(true)
    } finally {
      setBusy(false)
    }
  }
  const title = t.t('sidebar.row.renameTitle')
  return (
    <DialogFrame onOpenChange={onOpenChange} open={open} title={title}>
      <input
        aria-label={look.get().shell === 'portal' ? title : undefined}
        className="app-dialog-input"
        disabled={busy}
        onChange={event => setValue(event.currentTarget.value)}
        onKeyDown={event => {
          if (event.key !== 'Enter' || event.nativeEvent.isComposing) return
          event.preventDefault()
          void submit()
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
        <button
          className="app-dialog-button"
          disabled={busy}
          onClick={() => onOpenChange(false)}
          type="button"
        >
          {t.t('common.cancel')}
        </button>
        <button
          className="app-dialog-button"
          data-variant="primary"
          disabled={busy}
          onClick={() => void submit()}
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
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    if (open) setFailed(false)
  }, [open])
  const confirm = async (): Promise<void> => {
    if (busy) return
    setBusy(true)
    try {
      await onConfirm()
      onOpenChange(false)
    } catch {
      setFailed(true)
    } finally {
      setBusy(false)
    }
  }
  return (
    <DialogFrame description={description} onOpenChange={onOpenChange} open={open} title={title}>
      {failed && (
        <p className="app-dialog-error" role="alert">
          {failedLabel}
        </p>
      )}
      <div className="app-dialog-footer">
        <button
          className="app-dialog-button"
          disabled={busy}
          onClick={() => onOpenChange(false)}
          type="button"
        >
          {t.t('common.cancel')}
        </button>
        <button
          className="app-dialog-button"
          data-variant="danger"
          disabled={busy}
          onClick={() => void confirm()}
          type="button"
        >
          {busy ? busyLabel : confirmLabel}
        </button>
      </div>
    </DialogFrame>
  )
}
