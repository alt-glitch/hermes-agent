/**
 * OS notifications for every window (`ipc/features/notify.ts`).
 *
 * What `main`'s fix history asks of this, each kept here:
 * - peer windows asking for the same kind and session within a second share one notification and
 *   its outcome (main notification-ipc.ts: one dedupe key per kind and session or tag);
 * - a click focuses the window that asked, or the main window when that one is gone; a session's
 *   button (an approval's Approve) goes only to the window that asked and does not raise it
 *   (7107458d96);
 * - a button names its index as Electron reports it, `details.actionIndex`, or the older second
 *   argument (a245d9aaa4);
 * - a notification keeps its handlers until it is clicked, pressed or failed, for at most ten
 *   minutes: Windows reports `close` when the banner times out while Action Center still shows it
 *   (f557829bff); on Linux the daemon's close is final;
 * - the taskbar entry flashes (the Dock bounces) until the window is focused (0ab62b8949);
 * - "can notify" asks the same question showing does (310ec6c31e).
 */

import type { NotificationClick, NotificationKind } from '@hermes/desktop-ipc'
import type { FeatureHandlers } from '../handlers.ts'
import type { Toast, ToastOptions } from './linux.ts'

export type { Toast, ToastOptions } from './linux.ts'

/** The windows a notification talks to. */
export interface NotifyWindows {
  isOpen(windowId: number): boolean
  /** Raises a window of ours (restoring it if minimized). */
  focus(windowId: number): void
  /** Shows the main window, creating it if needed; its id. */
  showMain(): number
  /** Flashes the window's taskbar entry until it is focused (the Dock bounces on macOS). */
  attention(windowId: number): void
  clicked(windowId: number, click: NotificationClick): void
  action(windowId: number, action: { id: string; sessionId: string | null; actionId: string }): void
}

export interface NotifierDeps {
  readonly windows: NotifyWindows
  /** One OS notification; `show` resolves false when it could not be shown. */
  readonly create: (options: ToastOptions) => Toast
  /** Whether a notification could be shown at all right now. */
  readonly supported: () => Promise<boolean>
  /** `close` releases the handlers (Linux, where the daemon's close is final). */
  readonly releaseOnClose: boolean
  readonly dedupeMs?: number
  readonly retainMs?: number
}

export interface ShowRequest {
  readonly id: string
  readonly kind?: NotificationKind | undefined
  readonly title: string
  readonly body: string
  readonly sessionId?: string | undefined
  readonly tag?: string | undefined
  readonly silent?: boolean | undefined
  readonly actions?: readonly { readonly id: string; readonly text: string }[] | undefined
}

export class Notifier {
  readonly #deps: NotifierDeps
  readonly #deliveries = new Map<string, Promise<boolean>>()
  readonly #retained = new Set<Toast>()

  constructor(deps: NotifierDeps) {
    this.#deps = deps
  }

  handlers(): Pick<FeatureHandlers, 'notify.show' | 'notify.supported'> {
    return {
      'notify.show': (request, caller) => this.show(request, caller.windowId),
      'notify.supported': () => this.#deps.supported(),
    }
  }

  async show(request: ShowRequest, source: number): Promise<boolean> {
    const key =
      request.kind === undefined ? null : `${request.kind}:${request.sessionId ?? request.tag ?? ''}`
    const shared = key === null ? undefined : this.#deliveries.get(key)
    if (shared !== undefined) return shared
    const delivery = this.#deliver(request, source)
    if (key !== null) {
      this.#deliveries.set(key, delivery)
      const forget = setTimeout(() => {
        if (this.#deliveries.get(key) === delivery) this.#deliveries.delete(key)
      }, this.#deps.dedupeMs ?? 1000)
      forget.unref()
    }
    return delivery
  }

  async #deliver(request: ShowRequest, source: number): Promise<boolean> {
    const { windows } = this.#deps
    if (!(await this.#deps.supported())) return false
    const actions = request.actions ?? []
    const toast = this.#deps.create({
      title: request.title || 'Hermes',
      body: request.body,
      silent: request.silent ?? false,
      actions: actions.map(action => action.text),
    })
    const sessionId = request.sessionId ?? null
    const target = (): number => (windows.isOpen(source) ? source : windows.showMain())
    toast.on('click', () => {
      const windowId = target()
      windows.focus(windowId)
      windows.clicked(windowId, { id: request.id, sessionId })
    })
    toast.on('action', index => {
      const action = actions[index]
      if (action === undefined) return
      if (sessionId !== null) {
        // A session's buttons act in the window that holds the session's prompt, never another.
        if (windows.isOpen(source)) windows.action(source, { id: request.id, sessionId, actionId: action.id })
        return
      }
      const windowId = target()
      windows.focus(windowId)
      windows.action(windowId, { id: request.id, sessionId, actionId: action.id })
    })
    this.#retain(toast)
    if (windows.isOpen(source)) windows.attention(source)
    return toast.show()
  }

  #retain(toast: Toast): void {
    this.#retained.add(toast)
    const events = this.#deps.releaseOnClose
      ? (['click', 'action', 'failed', 'close'] as const)
      : (['click', 'action', 'failed'] as const)
    const release = (): void => {
      clearTimeout(expiry)
      this.#retained.delete(toast)
      for (const event of events) toast.removeListener(event, release)
    }
    for (const event of events) toast.on(event, release)
    // Bounded: an expired notification is taken off the screen before its handlers go.
    const expiry = setTimeout(
      () => {
        toast.close()
        release()
      },
      this.#deps.retainMs ?? 10 * 60 * 1000,
    )
    expiry.unref()
  }

  /** Notifications still holding their handlers. */
  get retained(): number {
    return this.#retained.size
  }
}
