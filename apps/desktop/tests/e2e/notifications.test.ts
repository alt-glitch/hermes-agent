/**
 * OS notifications in the running app on Linux, against a notification service on a private
 * session bus (`fixture/notification-service.ts`): whether one can be shown, an approval's buttons,
 * a click, and a hung service that must never freeze the app.
 *
 * Bug class from `main`'s history (326ce363a3): Electron's Linux notifications call libnotify
 * synchronously, so a service that does not answer froze the main process for 25 s a call.
 */

import { afterEach, beforeEach, expect, test } from 'bun:test'
import type { NotificationAction, NotificationClick } from '@hermes/desktop-ipc'
import { App, Driver, stopStandins, TMP, until } from './harness.ts'
import { startNotificationHost, type NotificationHost } from './fixture/notification-service.ts'

let host: NotificationHost
let app: App | null = null

beforeEach(async () => {
  host = await startNotificationHost(TMP)
})

afterEach(async () => {
  if (app !== null) {
    app.process.kill('SIGKILL')
    await app.exited
    stopStandins(app.dir)
    app = null
  }
  host.stop()
})

const approval = {
  id: 'n-approval',
  kind: 'approval',
  title: 'Approval needed',
  body: 'rm -rf build',
  sessionId: 's1',
  actions: [
    { id: 'approve:r1', text: 'Approve' },
    { id: 'reject:r1', text: 'Reject' },
  ],
}

test('an approval shows with its buttons; a button and a click come back to the window', async () => {
  app = await App.launch({ env: { DBUS_SESSION_BUS_ADDRESS: host.address } })
  const d = new Driver(app, await app.firstPage())
  // No service on the bus yet: this machine cannot show a notification.
  expect(await d.invoke<boolean>('notify.supported')).toBe(false)
  await host.serve()
  expect(await d.invoke<boolean>('notify.supported')).toBe(true)

  expect(await d.invoke<boolean>('notify.show', approval)).toBe(true)
  expect(host.shown).toEqual([
    {
      id: 1,
      title: 'Approval needed',
      body: 'rm -rf build',
      actions: ['default', 'View', '0', 'Approve', '1', 'Reject'],
    },
  ])
  host.press(1, '0')
  const action = await until(async () => (await d.pushes('notify.action'))[0], 5000, 'the button')
  expect(action as NotificationAction).toEqual({ id: 'n-approval', sessionId: 's1', actionId: 'approve:r1' })

  expect(
    await d.invoke<boolean>('notify.show', {
      id: 'n-done',
      kind: 'turnDone',
      title: 'Done',
      body: '',
      sessionId: 's2',
    }),
  ).toBe(true)
  host.press(2, 'default')
  const click = await until(async () => (await d.pushes('notify.clicked'))[0], 5000, 'the click')
  expect(click as NotificationClick).toEqual({ id: 'n-done', sessionId: 's2' })
})

test('a service that never answers costs one notification and never freezes the app', async () => {
  app = await App.launch({ env: { DBUS_SESSION_BUS_ADDRESS: host.address } })
  const d = new Driver(app, await app.firstPage())
  await host.serve({ answer: false })
  const started = performance.now()
  const shown = d.invoke<boolean>('notify.show', { id: 'hung', title: 'Hung', body: '' })
  await until(() => (host.shown.length > 0 ? true : null), 5000, 'the notification reaching the service')
  // While the service sits on it, the app answers at once.
  const asked = performance.now()
  await d.invoke('settings.get')
  expect(performance.now() - asked).toBeLessThan(1000)
  expect(await shown).toBe(false)
  expect(performance.now() - started).toBeLessThan(10_000)
})
