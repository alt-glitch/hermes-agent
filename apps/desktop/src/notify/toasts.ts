/**
 * The window's toasts (main's `store/notifications.ts`): newest first, one per id (showing an id
 * again replaces it). Errors and warnings stay until dismissed; the rest leave after five
 * seconds. Errors, warnings and anything with an action sit at the top centre in the classic
 * shell; routine notes go to the bottom-right corner (the portal puts everything there).
 */

import { createStore, type ReadStore } from '../core/store'

export type ToastKind = 'error' | 'warning' | 'info' | 'success'

export interface ToastAction {
  readonly label: string
  readonly run: () => void
}

export interface Toast {
  readonly id: string
  readonly kind: ToastKind
  readonly title: string | null
  readonly message: string
  readonly action: ToastAction | null
  /** A second, outlined button beside the action (main's `secondaryAction`: Disable on an MCP health toast). */
  readonly secondary: ToastAction | null
  readonly placement: 'top' | 'corner'
}

export interface ToastInput {
  /** Showing the same id again replaces the toast. */
  readonly id?: string
  readonly kind: ToastKind
  readonly title?: string
  readonly message: string
  readonly action?: ToastAction
  readonly secondary?: ToastAction
  /** Stays until dismissed, like an error (main's `durationMs: 0`: the keep-awake offer). */
  readonly persistent?: boolean
}

export interface Toasts {
  readonly state: ReadStore<readonly Toast[]>
  show(input: ToastInput): string
  dismiss(id: string): void
  clear(ids: readonly string[]): void
}

const ROUTINE_MS = 5_000

export const createToasts = (timers: {
  readonly after: (ms: number, run: () => void) => () => void
}): Toasts => {
  const state = createStore<readonly Toast[]>([])
  const cancels = new Map<string, () => void>()
  let counter = 0
  const dismiss = (id: string): void => {
    cancels.get(id)?.()
    cancels.delete(id)
    state.update(list => list.filter(toast => toast.id !== id))
  }
  return {
    state,
    show: input => {
      counter += 1
      const id = input.id ?? `toast-${counter}`
      const urgent = input.kind === 'error' || input.kind === 'warning'
      const toast: Toast = {
        id,
        kind: input.kind,
        title: input.title ?? null,
        message: input.message,
        action: input.action ?? null,
        secondary: input.secondary ?? null,
        placement: urgent || input.action !== undefined ? 'top' : 'corner',
      }
      cancels.get(id)?.()
      cancels.delete(id)
      state.update(list => [toast, ...list.filter(other => other.id !== id)])
      if (!urgent && input.persistent !== true)
        cancels.set(
          id,
          timers.after(ROUTINE_MS, () => dismiss(id)),
        )
      return id
    },
    dismiss,
    clear: ids => {
      for (const id of ids) dismiss(id)
    },
  }
}

/**
 * The handler for a user action's failure (main `store/notifications.ts` notifyError): an error
 * toast titled with what failed and the error's own words, with an optional action (Retry).
 */
export const reportFailure =
  (toasts: Toasts, title: string, action?: ToastAction) =>
  (error: unknown): void => {
    toasts.show({
      kind: 'error',
      title,
      message: error instanceof Error ? error.message : String(error),
      ...(action ? { action } : {}),
    })
  }
