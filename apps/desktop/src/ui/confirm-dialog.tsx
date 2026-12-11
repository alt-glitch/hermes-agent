/**
 * The one confirmation dialog (`main`'s `components/ui/confirm-dialog.tsx`; its labels come from the
 * caller, its beat from `confirm.ts`). It opens focused on Confirm and Enter confirms from anywhere
 * in it; Escape, Cancel or the backdrop dismiss. It owns saving -> done -> close and the inline
 * error, so a caller passes only the work. The portal draws no corner X, a bordered Cancel beside
 * the solid action, and a destructive confirm opens on Cancel, where Enter answers the focused
 * button, so a stray Enter never destroys.
 */

import { IconAlertTriangle, IconCheck, IconLoader2 } from '@tabler/icons-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'

import { Button } from './button'
import { CONFIRM_IDLE, confirmBusy, confirmStep, type ConfirmEvent, type ConfirmState } from './confirm'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from './dialog'
import { useIconShell } from './pixel-icon'

export interface ConfirmLabels {
  readonly confirm: string
  readonly busy: string
  readonly done: string
  readonly cancel: string
  /** The corner X's label (classic only). */
  readonly close: string
  /** Shown when the work fails with something that is not an Error. */
  readonly failure: string
}

/** How long the done beat shows before the dialog closes. */
const DONE_BEAT_MS = 600

export const ConfirmDialog = ({
  open,
  onClose,
  onConfirm,
  title,
  description,
  children,
  labels,
  tone,
  dismissOnConfirm = false,
  secondaryAction,
}: {
  readonly open: boolean
  readonly onClose: () => void
  /** Does the work; throw to show the error inline and stay open. */
  readonly onConfirm: () => Promise<void> | void
  readonly title: ReactNode
  readonly description?: ReactNode
  readonly children?: ReactNode
  readonly labels: ConfirmLabels
  readonly tone: 'default' | 'destructive'
  /** Close as soon as the work resolves (optimistic actions that finish in the background). */
  readonly dismissOnConfirm?: boolean
  /** A third, non-destructive way out between Cancel and Confirm; closes on click. */
  readonly secondaryAction?: { readonly label: string; readonly onClick: () => void }
}) => {
  const portal = useIconShell() === 'portal'
  const safeDefault = portal && tone === 'destructive'
  const [state, setState] = useState<ConfirmState>(CONFIRM_IDLE)
  // The machine's own copy: two events in one frame must see each other, not a stale render.
  const machine = useRef<ConfirmState>(CONFIRM_IDLE)
  const attempts = useRef(0)
  const mounted = useRef(true)
  const closeTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const confirmButton = useRef<HTMLButtonElement>(null)
  const cancelButton = useRef<HTMLButtonElement>(null)
  const busy = confirmBusy(state)

  const send = (event: ConfirmEvent): boolean => {
    const next = confirmStep(machine.current, event)
    machine.current = next.state
    setState(next.state)
    return next.run
  }

  useEffect(() => {
    if (!open) return
    machine.current = confirmStep(machine.current, { kind: 'reset' }).state
    setState(machine.current)
  }, [open])

  // An answer that lands after the dialog unmounted must not close a tree that is gone.
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      if (closeTimer.current !== null) clearTimeout(closeTimer.current)
      closeTimer.current = null
    }
  }, [])

  const run = async (): Promise<void> => {
    attempts.current += 1
    const attempt = attempts.current
    if (!send({ kind: 'confirm', attempt })) return
    try {
      await onConfirm()
    } catch (error) {
      if (mounted.current) {
        send({ kind: 'failed', attempt, message: error instanceof Error ? error.message : labels.failure })
      }
      return
    }
    if (!mounted.current) return
    send({ kind: 'succeeded', attempt })
    // An attempt a reopen reset away answers into nothing and closes nothing.
    if (machine.current.kind !== 'done') return
    if (dismissOnConfirm) {
      onClose()
      return
    }
    closeTimer.current = setTimeout(() => {
      closeTimer.current = null
      onClose()
    }, DONE_BEAT_MS)
  }

  return (
    <Dialog onOpenChange={value => !value && !busy && onClose()} open={open}>
      <DialogContent
        className="max-w-md"
        closeLabel={portal ? null : labels.close}
        onKeyDown={event => {
          // Enter and Space confirm whichever button holds focus (a focused Cancel would swallow them).
          if ((event.key === 'Enter' || event.key === ' ') && !busy && !safeDefault) {
            event.preventDefault()
            void run()
          }
        }}
        onOpenAutoFocus={event => {
          // Focus must land inside, or Enter re-triggers whatever opened the dialog.
          event.preventDefault()
          const target = safeDefault ? cancelButton : confirmButton
          target.current?.focus()
        }}
      >
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          {/* pre-line: a composed description keeps its paragraph breaks. */}
          {description !== undefined && (
            <DialogDescription className="whitespace-pre-line">{description}</DialogDescription>
          )}
        </DialogHeader>
        {children}
        {state.kind === 'idle' && state.error !== null && (
          <div className="flex items-start gap-2 rounded-md border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
            <IconAlertTriangle className="mt-0.5 size-3.5 shrink-0" />
            <span>{state.error}</span>
          </div>
        )}
        <DialogFooter>
          <Button
            disabled={busy}
            onClick={onClose}
            ref={cancelButton}
            type="button"
            variant={portal ? 'secondary' : 'ghost'}
          >
            {labels.cancel}
          </Button>
          {secondaryAction !== undefined && (
            <Button
              disabled={busy}
              onClick={() => {
                secondaryAction.onClick()
                onClose()
              }}
              type="button"
              variant="secondary"
            >
              {secondaryAction.label}
            </Button>
          )}
          <Button
            disabled={busy}
            onClick={() => void run()}
            ref={confirmButton}
            variant={tone === 'destructive' ? 'destructive' : 'default'}
          >
            {state.kind === 'saving' ? (
              <>
                <IconLoader2 className="animate-spin" />
                {labels.busy}
              </>
            ) : state.kind === 'done' ? (
              <>
                <IconCheck />
                {labels.done}
              </>
            ) : (
              labels.confirm
            )}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
