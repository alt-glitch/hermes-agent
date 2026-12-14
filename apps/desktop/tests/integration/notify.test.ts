/**
 * Who a notification talks to: sharing between peer windows, where a click or a button lands, and
 * how long its handlers live. The OS notification and the windows are stand-ins recording what they
 * were asked; the notifier is the app's own.
 *
 * Bug classes from `main`'s history: clicks and approval buttons landed in the wrong window
 * (7107458d96); a Windows banner timing out dropped the handlers of a notification still in Action
 * Center (f557829bff); peer windows each showed the same notification.
 */

import { describe, expect, test } from 'bun:test'
import { EventEmitter } from 'node:events'
import type { NotificationClick } from '@hermes/desktop-ipc'
import { Notifier, type NotifyWindows, type Toast, type ToastOptions } from '../../main/notify/notifier.ts'

interface FakeToast extends Toast {
  readonly options: ToastOptions
  readonly closed: Promise<void>
}

function fakeToast(options: ToastOptions, shown: boolean): FakeToast {
  const closed = Promise.withResolvers<void>()
  const toast = new EventEmitter<{ click: []; action: [index: number]; close: []; failed: [] }>()
  return Object.assign(toast, {
    options,
    closed: closed.promise,
    show: () => Promise.resolve(shown),
    close: () => closed.resolve(),
  })
}

function harness({ supported = true, releaseOnClose = false, shown = true, retainMs = 60_000 } = {}) {
  const open = new Set([1, 2])
  const log: string[] = []
  const toasts: FakeToast[] = []
  const windows: NotifyWindows = {
    isOpen: id => open.has(id),
    focus: id => void log.push(`focus ${id}`),
    showMain: () => {
      open.add(1)
      log.push('showMain')
      return 1
    },
    attention: id => void log.push(`attention ${id}`),
    clicked: (id, click: NotificationClick) =>
      void log.push(`clicked ${id} ${click.id} ${String(click.sessionId)}`),
    action: (id, action) => void log.push(`action ${id} ${action.id} ${action.actionId}`),
  }
  const notifier = new Notifier({
    windows,
    create: options => {
      const toast = fakeToast(options, shown)
      toasts.push(toast)
      return toast
    },
    supported: () => Promise.resolve(supported),
    releaseOnClose,
    retainMs,
  })
  return { notifier, open, log, toasts }
}

const approval = {
  id: 'n1',
  kind: 'approval' as const,
  title: 'Approval needed',
  body: 'rm -rf build',
  sessionId: 's1',
  actions: [
    { id: 'approve:r1', text: 'Approve' },
    { id: 'reject:r1', text: 'Reject' },
  ],
}

describe('notifications', () => {
  test('peer windows asking for the same kind and session share one notification', async () => {
    const { notifier, toasts } = harness()
    const [a, b] = await Promise.all([
      notifier.show(approval, 1),
      notifier.show({ ...approval, id: 'n2' }, 2),
    ])
    expect([a, b]).toEqual([true, true])
    expect(toasts).toHaveLength(1)
    expect(toasts[0]?.options.actions).toEqual(['Approve', 'Reject'])
    // Another session, or no kind at all, is its own notification.
    await notifier.show({ ...approval, sessionId: 's2' }, 1)
    await notifier.show({ id: 'plain', title: 't', body: 'b' }, 1)
    await notifier.show({ id: 'plain2', title: 't', body: 'b' }, 1)
    expect(toasts).toHaveLength(4)
  })

  test('a click raises the window that asked, or the main window once it is gone', async () => {
    const { notifier, open, log, toasts } = harness()
    await notifier.show({ id: 'done', kind: 'turnDone', title: 'Done', body: '', sessionId: 's1' }, 2)
    expect(log).toEqual(['attention 2'])
    toasts[0]?.emit('click')
    expect(log.slice(1)).toEqual(['focus 2', 'clicked 2 done s1'])

    log.length = 0
    await notifier.show({ id: 'done2', kind: 'turnDone', title: 'Done', body: '', sessionId: 's2' }, 2)
    open.delete(2)
    toasts[1]?.emit('click')
    expect(log).toEqual(['attention 2', 'showMain', 'focus 1', 'clicked 1 done2 s2'])
  })

  test("a session's button acts only in the window that asked, without raising it", async () => {
    const { notifier, open, log, toasts } = harness()
    await notifier.show(approval, 2)
    log.length = 0
    toasts[0]?.emit('action', 1)
    expect(log).toEqual(['action 2 n1 reject:r1'])

    await notifier.show({ ...approval, id: 'n3', sessionId: 's9' }, 2)
    open.delete(2)
    log.length = 0
    toasts[1]?.emit('action', 0)
    expect(log).toEqual([])
  })

  test('a button with no session raises its window; an unknown index does nothing', async () => {
    const { notifier, log, toasts } = harness()
    await notifier.show(
      {
        id: 'p',
        kind: 'plugin',
        tag: 'kanban',
        title: 't',
        body: '',
        actions: [{ id: 'open', text: 'Open' }],
      },
      2,
    )
    log.length = 0
    toasts[0]?.emit('action', 5)
    expect(log).toEqual([])
    toasts[0]?.emit('action', 0)
    expect(log).toEqual(['focus 2', 'action 2 p open'])
  })

  test('a banner that times out keeps its handlers (Windows); a daemon close releases them (Linux)', async () => {
    const windowsHost = harness({ releaseOnClose: false })
    await windowsHost.notifier.show(approval, 1)
    windowsHost.toasts[0]?.emit('close')
    expect(windowsHost.notifier.retained).toBe(1)
    windowsHost.toasts[0]?.emit('click')
    expect(windowsHost.notifier.retained).toBe(0)
    expect(windowsHost.log).toContain('clicked 1 n1 s1')

    const linuxHost = harness({ releaseOnClose: true })
    await linuxHost.notifier.show(approval, 1)
    linuxHost.toasts[0]?.emit('close')
    expect(linuxHost.notifier.retained).toBe(0)
  })

  test('an unanswered notification is taken off the screen before its handlers go', async () => {
    const { notifier, toasts } = harness({ retainMs: 5 })
    await notifier.show(approval, 1)
    await toasts[0]?.closed
    expect(notifier.retained).toBe(0)
  })

  test('nothing is shown where notifications cannot be', async () => {
    const { notifier, toasts, log } = harness({ supported: false })
    expect(await notifier.show(approval, 1)).toBe(false)
    expect(toasts).toHaveLength(0)
    expect(log).toEqual([])
  })

  test('a notification the OS refused answers false', async () => {
    const { notifier } = harness({ shown: false })
    expect(await notifier.show(approval, 1)).toBe(false)
  })
})
